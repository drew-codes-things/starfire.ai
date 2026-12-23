from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx

from config import config
from mcp_oauth import is_public_address, resolve_addresses
from public_fetch import AddressNotFound, NonPublicAddress, public_only_client
from server_events import Event, now_text
from version import VERSION
from webhook_store import DELIVERED, FAILED, Delivery, DeliveryLog, Webhook, WebhookStore

logger = logging.getLogger(__name__)

SEND_SECONDS = 10
RETRY_PAUSES_SECONDS = (10, 60, 300, 1800)
MAX_SENDING_AT_ONCE = 8
MAX_SENDING_PER_WEBHOOK = 2
MAX_WAITING_PER_WEBHOOK = 100
TEST_EVENT = "webhook.test"
TEST_FACTS = {"message": "This is a test from starfire."}
WORTH_RETRYING = frozenset({408, 425, 429})
SERVER_FAULT_STATUS = 500
EVENT_HEADER = "X-Starfire-Event"
DELIVERY_HEADER = "X-Starfire-Delivery"
TIMESTAMP_HEADER = "X-Starfire-Timestamp"
SIGNATURE_HEADER = "X-Starfire-Signature"
PRIVATE_ADDRESS = ("this address is on a private or local network; tick \"allow a private or local address\" "
                   "if you mean it")
IPV4_COMPATIBLE, NAT64, SITE_LOCAL = "::/96", "64:ff9b::/96", "fec0::/10"
DISGUISED_NETWORKS = tuple(map(ipaddress.IPv6Network, (IPV4_COMPATIBLE, NAT64, SITE_LOCAL)))
ADDRESS_NOT_FOUND = "no address was found for that name"
NOT_REACHED = "the address could not be reached"
TOO_SLOW = f"no answer within {SEND_SECONDS} seconds"
UNREADABLE = "the saved address or secret cannot be read; enter the address again and make a new secret"
TURNED_OFF = "the webhook was turned off, changed or deleted before this was delivered"
TOO_MANY_WAITING = "too many deliveries were already waiting for this webhook"


@dataclass(frozen=True)
class Outcome:
    delivered: bool
    status: int = 0
    problem: str = ""
    may_retry: bool = False


def may_hide_a_private_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(address in network for network in DISGUISED_NETWORKS)


async def address_problem(url: str, allow_private_address: bool) -> str:
    if allow_private_address:
        return ""
    addresses = await resolve_addresses(httpx.URL(url).raw_host.decode("ascii").strip("[]"))
    is_allowed = all(is_public_address(address) and not may_hide_a_private_address(address) for address in addresses)
    return "" if is_allowed else PRIVATE_ADDRESS


def signature_of(secret: str, timestamp: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def _signed_headers(secret: str, delivery: Delivery, body: bytes) -> dict[str, str]:
    timestamp = str(int(time.time()))
    return {"Content-Type": "application/json", "User-Agent": f"starfire.ai/{VERSION}", EVENT_HEADER: delivery.event,
            DELIVERY_HEADER: delivery.id, TIMESTAMP_HEADER: timestamp,
            SIGNATURE_HEADER: signature_of(secret, timestamp, body)}


def _client_for(webhook: Webhook) -> httpx.AsyncClient:
    if webhook.allow_private_address:
        return httpx.AsyncClient(trust_env=False, timeout=SEND_SECONDS)
    return public_only_client(may_hide_a_private_address, timeout=SEND_SECONDS)


async def _answered_status(webhook: Webhook, url: str, body: bytes, headers: dict[str, str]) -> int:
    async with _client_for(webhook) as client:
        async with client.stream("POST", url, content=body, headers=headers) as answer:
            return answer.status_code


def _outcome_of_status(status: int) -> Outcome:
    if httpx.codes.is_success(status):
        return Outcome(True, status)
    return Outcome(False, status, f"it answered {status}", status in WORTH_RETRYING or status >= SERVER_FAULT_STATUS)


async def _post(webhook: Webhook, url: str, body: bytes, headers: dict[str, str]) -> Outcome:
    try:
        return _outcome_of_status(await asyncio.wait_for(_answered_status(webhook, url, body, headers), SEND_SECONDS))
    except (TimeoutError, httpx.TimeoutException):
        return Outcome(False, problem=TOO_SLOW, may_retry=True)
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        if isinstance(error.__cause__, AddressNotFound):
            return Outcome(False, problem=ADDRESS_NOT_FOUND, may_retry=True)
        if isinstance(error.__cause__, NonPublicAddress):
            return Outcome(False, problem=PRIVATE_ADDRESS)
        return Outcome(False, problem=NOT_REACHED, may_retry=True)


def _time_in(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


@dataclass(frozen=True)
class Notice:
    created: str
    facts: dict
    private_text: dict

    def body_for(self, webhook: Webhook, delivery: Delivery) -> bytes:
        data = {**self.facts, **(self.private_text if webhook.include_private_text else {})}
        return json.dumps({"id": delivery.id, "event": delivery.event, "created": self.created, "data": data}).encode()


async def _send_once(webhook: Webhook, delivery: Delivery, notice: Notice) -> Outcome:
    webhooks = WebhookStore(config.data_dir)
    url, secret = webhooks.url_of(webhook), webhooks.secret_of(webhook)
    if not url or not secret:
        return Outcome(False, problem=UNREADABLE)
    body = notice.body_for(webhook, delivery)
    return await _post(webhook, url, body, _signed_headers(secret, delivery, body))


async def send_test(webhook: Webhook) -> Delivery:
    deliveries = DeliveryLog(config.data_dir)
    delivery = deliveries.add(webhook.id, TEST_EVENT)
    outcome = await _send_once(webhook, delivery, Notice(now_text(), TEST_FACTS, {}))
    settled = {"state": DELIVERED if outcome.delivered else FAILED, "attempts": 1, "status": outcome.status,
               "problem": outcome.problem}
    return deliveries.update(delivery.id, **settled) or delivery


def _settle_lost_deliveries() -> None:
    try:
        DeliveryLog(config.data_dir).settle_lost()
    except OSError as error:
        logger.error("the webhook delivery log could not be tidied: %s", error)


class WebhookSender:

    def __init__(self, sleep=asyncio.sleep):
        self._sleep = sleep
        self._loop: asyncio.AbstractEventLoop | None = None
        self._slots: asyncio.Semaphore | None = None
        self._slots_of: defaultdict[str, asyncio.Semaphore] = defaultdict(self._slots_of_one_webhook)
        self._sending: dict[asyncio.Task, str] = {}

    @staticmethod
    def _slots_of_one_webhook() -> asyncio.Semaphore:
        return asyncio.Semaphore(MAX_SENDING_PER_WEBHOOK)

    def start(self) -> None:
        _settle_lost_deliveries()
        self._slots_of.clear()
        self._slots = asyncio.Semaphore(MAX_SENDING_AT_ONCE)
        self._loop = asyncio.get_running_loop()

    async def stop(self) -> None:
        self._loop = None
        sending = list(self._sending)
        for task in sending:
            task.cancel()
        await asyncio.gather(*sending, return_exceptions=True)
        _settle_lost_deliveries()

    def take(self, event: Event) -> None:
        loop = self._loop
        if loop is None:
            return
        wanted_by = [webhook for webhook in WebhookStore(config.data_dir).list()
                     if webhook.enabled and event.name in webhook.events]
        if not wanted_by:
            return
        private_text = event.private_text() if any(webhook.include_private_text for webhook in wanted_by) else {}
        notice = Notice(event.created, event.facts, private_text)
        for webhook in wanted_by:
            delivery = DeliveryLog(config.data_dir).add(webhook.id, event.name)
            loop.call_soon_threadsafe(self._begin, delivery, notice)

    def _begin(self, delivery: Delivery, notice: Notice) -> None:
        if self._loop is None:
            return
        if Counter(self._sending.values())[delivery.webhook_id] >= MAX_WAITING_PER_WEBHOOK:
            DeliveryLog(config.data_dir).update(delivery.id, state=FAILED, problem=TOO_MANY_WAITING)
            return
        task = self._loop.create_task(self._deliver(delivery, notice))
        self._sending[task] = delivery.webhook_id
        task.add_done_callback(self._ended)

    def _ended(self, task: asyncio.Task) -> None:
        webhook_id = self._sending.pop(task)
        if webhook_id not in self._sending.values():
            self._slots_of.pop(webhook_id, None)
        if not task.cancelled() and task.exception():
            logger.error("a webhook delivery broke off", exc_info=task.exception())

    async def _attempt(self, delivery: Delivery, notice: Notice) -> Outcome:
        async with self._slots_of[delivery.webhook_id], self._slots:
            webhook = WebhookStore(config.data_dir).get(delivery.webhook_id)
            if webhook is None or not webhook.enabled or delivery.event not in webhook.events:
                return Outcome(False, problem=TURNED_OFF)
            return await _send_once(webhook, delivery, notice)

    async def _deliver(self, delivery: Delivery, notice: Notice) -> None:
        deliveries = DeliveryLog(config.data_dir)
        for attempt, pause in enumerate((*RETRY_PAUSES_SECONDS, None), start=1):
            outcome = await self._attempt(delivery, notice)
            seen = {"attempts": attempt, "status": outcome.status, "problem": outcome.problem}
            if outcome.delivered or not outcome.may_retry or pause is None:
                deliveries.update(delivery.id, state=DELIVERED if outcome.delivered else FAILED, next_try="", **seen)
                return
            deliveries.update(delivery.id, next_try=_time_in(pause), **seen)
            await self._sleep(pause)


sender = WebhookSender()
