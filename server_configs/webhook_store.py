from __future__ import annotations

import logging
import os
import re
import secrets
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field, fields

import httpx
from cryptography.fernet import InvalidToken

from api_key_manager import PRIVATE_FILE_MODE, APIKeyManager, safe_chmod
from atomic_io import atomic_write_json, holds_file_lock, read_json_store
from server_events import EVENT_LABELS, now_text

logger = logging.getLogger(__name__)

WEBHOOKS_FILE = "outgoing_webhooks.json"
DELIVERIES_FILE = "webhook_deliveries.json"
MAX_WEBHOOKS = 20
MAX_NAME_CHARS = 80
MAX_URL_CHARS = 2000
MAX_DELIVERIES_PER_WEBHOOK = 50
SECRET_PREFIX = "whsec_"
SECRET_BYTES = 32
WEB_SCHEMES = ("http", "https")
UNSHOWABLE = re.compile(r"[\x00-\x1f\x7f]")
WAITING = "waiting"
DELIVERED = "delivered"
FAILED = "failed"
LOST_IN_A_RESTART = "starfire stopped before this was delivered"


class WebhookError(ValueError):
    pass


class NoSuchWebhook(WebhookError):
    pass


@dataclass
class Webhook:
    id: str
    name: str
    encrypted_url: str
    encrypted_secret: str
    events: list[str]
    enabled: bool = True
    include_private_text: bool = False
    allow_private_address: bool = False
    created: str = field(default_factory=now_text)


@dataclass
class Delivery:
    id: str
    webhook_id: str
    event: str
    state: str = WAITING
    attempts: int = 0
    status: int = 0
    problem: str = ""
    next_try: str = ""
    created: str = field(default_factory=now_text)
    updated: str = field(default_factory=now_text)


def _records(kind, raw: list | None) -> list:
    known = {spec.name for spec in fields(kind)}
    records = []
    for item in raw or []:
        try:
            records.append(kind(**{name: value for name, value in item.items() if name in known}))
        except (AttributeError, TypeError) as error:
            logger.warning("skipped a damaged %s entry: %s", kind.__name__, error)
    return records


def checked_name(name: str) -> str:
    kept = name.strip()
    if not kept or len(kept) > MAX_NAME_CHARS or UNSHOWABLE.search(kept):
        raise WebhookError(f"give the webhook a name of 1 to {MAX_NAME_CHARS} characters on one line")
    return kept


def checked_events(events: list[str]) -> list[str]:
    unknown = sorted(set(events) - EVENT_LABELS.keys())
    if unknown:
        raise WebhookError(f"there is no event called {', '.join(unknown)}")
    if not events:
        raise WebhookError("pick at least one event")
    return [name for name in EVENT_LABELS if name in events]


def checked_url(url: str) -> str:
    kept = url.strip()
    if len(kept) > MAX_URL_CHARS:
        raise WebhookError(f"the address is longer than {MAX_URL_CHARS} characters")
    try:
        parsed = httpx.URL(kept)
    except httpx.InvalidURL as error:
        raise WebhookError("that is not a web address") from error
    if parsed.scheme not in WEB_SCHEMES or not parsed.host:
        raise WebhookError("the address must start with http:// or https://")
    if parsed.userinfo:
        raise WebhookError("the address may not hold a user name or password")
    return kept


class WebhookStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, WEBHOOKS_FILE)
        self._cipher = APIKeyManager(data_dir)

    def list(self) -> list[Webhook]:
        return _records(Webhook, read_json_store(self.path, list))

    def get(self, webhook_id: str) -> Webhook | None:
        return next((webhook for webhook in self.list() if webhook.id == webhook_id), None)

    def _save(self, webhooks: list[Webhook]) -> None:
        atomic_write_json(self.path, [asdict(webhook) for webhook in webhooks])
        safe_chmod(self.path, PRIVATE_FILE_MODE)

    def _decrypted(self, value: str) -> str:
        try:
            return self._cipher.decrypt_api_key(value)
        except (InvalidToken, ValueError) as error:
            logger.warning("a webhook value could not be decrypted: %s", type(error).__name__)
            return ""

    def url_of(self, webhook: Webhook) -> str:
        return self._decrypted(webhook.encrypted_url)

    def secret_of(self, webhook: Webhook) -> str:
        return self._decrypted(webhook.encrypted_secret)

    def _new_secret(self) -> tuple[str, str]:
        secret = SECRET_PREFIX + secrets.token_urlsafe(SECRET_BYTES)
        return secret, self._cipher.encrypt_api_key(secret)

    @holds_file_lock()
    def add(self, name: str, url: str, events: list[str], **switches: bool) -> tuple[Webhook, str]:
        webhooks = self.list()
        if len(webhooks) >= MAX_WEBHOOKS:
            raise WebhookError(f"at most {MAX_WEBHOOKS} webhooks")
        secret, encrypted_secret = self._new_secret()
        webhook = Webhook(id=uuid.uuid4().hex[:12], name=checked_name(name),
                          encrypted_url=self._cipher.encrypt_api_key(checked_url(url)),
                          encrypted_secret=encrypted_secret, events=checked_events(events), **switches)
        self._save([*webhooks, webhook])
        return webhook, secret

    @holds_file_lock()
    def _changed(self, webhook_id: str, changes: dict) -> Webhook:
        webhooks = self.list()
        webhook = next((webhook for webhook in webhooks if webhook.id == webhook_id), None)
        if webhook is None:
            raise NoSuchWebhook("no such webhook")
        for name, value in changes.items():
            setattr(webhook, name, value)
        self._save(webhooks)
        return webhook

    def change(self, webhook_id: str, name: str | None = None, url: str | None = None,
               events: list[str] | None = None, **switches: bool | None) -> Webhook:
        changes = {switch: value for switch, value in switches.items() if value is not None}
        if name is not None:
            changes["name"] = checked_name(name)
        if url is not None:
            changes["encrypted_url"] = self._cipher.encrypt_api_key(checked_url(url))
        if events is not None:
            changes["events"] = checked_events(events)
        return self._changed(webhook_id, changes)

    def replace_secret(self, webhook_id: str) -> str:
        secret, encrypted_secret = self._new_secret()
        self._changed(webhook_id, {"encrypted_secret": encrypted_secret})
        return secret

    @holds_file_lock()
    def remove(self, webhook_id: str) -> None:
        webhooks = self.list()
        kept = [webhook for webhook in webhooks if webhook.id != webhook_id]
        if len(kept) == len(webhooks):
            raise NoSuchWebhook("no such webhook")
        self._save(kept)


class DeliveryLog:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, DELIVERIES_FILE)

    def _load(self) -> list[Delivery]:
        return _records(Delivery, read_json_store(self.path, list))

    def _save(self, deliveries: list[Delivery]) -> None:
        atomic_write_json(self.path, [asdict(delivery) for delivery in deliveries])

    def of(self, webhook_id: str) -> list[Delivery]:
        return [delivery for delivery in reversed(self._load()) if delivery.webhook_id == webhook_id]

    @holds_file_lock()
    def add(self, webhook_id: str, event: str) -> Delivery:
        added = Delivery(id=uuid.uuid4().hex, webhook_id=webhook_id, event=event)
        kept, counts = [], Counter()
        for delivery in reversed([*self._load(), added]):
            counts[delivery.webhook_id] += 1
            if counts[delivery.webhook_id] <= MAX_DELIVERIES_PER_WEBHOOK:
                kept.append(delivery)
        self._save(kept[::-1])
        return added

    @holds_file_lock()
    def update(self, delivery_id: str, **changes) -> Delivery | None:
        deliveries = self._load()
        delivery = next((delivery for delivery in deliveries if delivery.id == delivery_id), None)
        if delivery is None:
            return None
        for name, value in {**changes, "updated": now_text()}.items():
            setattr(delivery, name, value)
        self._save(deliveries)
        return delivery

    @holds_file_lock()
    def settle_lost(self) -> None:
        deliveries = self._load()
        lost = [delivery for delivery in deliveries if delivery.state == WAITING]
        for delivery in lost:
            delivery.state, delivery.problem, delivery.next_try = FAILED, LOST_IN_A_RESTART, ""
        if lost:
            self._save(deliveries)

    @holds_file_lock()
    def forget(self, webhook_id: str) -> None:
        deliveries = self._load()
        kept = [delivery for delivery in deliveries if delivery.webhook_id != webhook_id]
        if len(kept) != len(deliveries):
            self._save(kept)
