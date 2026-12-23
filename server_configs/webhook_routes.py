from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import access
import auth_routes
import permissions
import server_events
import webhook_sender
from config import config
from webhook_store import DeliveryLog, NoSuchWebhook, Webhook, WebhookError, WebhookStore, checked_url

router = APIRouter(prefix="/api/webhooks")
server_events.subscribe(webhook_sender.sender.take)


class NewWebhookBody(BaseModel):
    name: str
    url: str
    events: list[str]
    include_private_text: bool = False
    allow_private_address: bool = False


class WebhookChangeBody(BaseModel):
    name: str | None = None
    url: str | None = None
    events: list[str] | None = None
    enabled: bool | None = None
    include_private_text: bool | None = None
    allow_private_address: bool | None = None


def _webhooks() -> WebhookStore:
    return WebhookStore(config.data_dir)


def _acting(request: Request):
    return access.acting(auth_routes.users, request, permissions.MANAGE_WEBHOOKS)


def _problem(error: WebhookError) -> HTTPException:
    return HTTPException(404 if isinstance(error, NoSuchWebhook) else 400, str(error))


def _webhook_or_404(webhook_id: str) -> Webhook:
    webhook = _webhooks().get(webhook_id)
    if webhook is None:
        raise HTTPException(404, "no such webhook")
    return webhook


def _view(webhook: Webhook) -> dict:
    return {"id": webhook.id, "name": webhook.name, "url": _webhooks().url_of(webhook), "events": webhook.events,
            "enabled": webhook.enabled, "include_private_text": webhook.include_private_text,
            "allow_private_address": webhook.allow_private_address, "created": webhook.created}


async def _require_allowed_address(url: str, allow_private_address: bool) -> None:
    try:
        problem = await webhook_sender.address_problem(checked_url(url), allow_private_address)
    except WebhookError as error:
        raise _problem(error) from error
    if problem:
        raise HTTPException(400, problem)


@router.get("")
def list_webhooks():
    offered = [{"name": name, "label": label} for name, label in server_events.EVENT_LABELS.items()]
    return {"webhooks": [_view(webhook) for webhook in _webhooks().list()], "events": offered}


@router.post("")
async def create_webhook(body: NewWebhookBody, request: Request):
    await _require_allowed_address(body.url, body.allow_private_address)
    with _acting(request) as actor:
        try:
            webhook, secret = _webhooks().add(**body.model_dump())
        except WebhookError as error:
            raise _problem(error) from error
        actor.record("made webhook %s %r for %s, private text %s", webhook.id, webhook.name, webhook.events,
                     webhook.include_private_text)
    return {**_view(webhook), "secret": secret}


@router.patch("/{webhook_id}")
async def change_webhook(webhook_id: str, body: WebhookChangeBody, request: Request):
    saved = _webhook_or_404(webhook_id)
    if body.url is not None or body.allow_private_address is not None:
        allowed = saved.allow_private_address if body.allow_private_address is None else body.allow_private_address
        await _require_allowed_address(_webhooks().url_of(saved) if body.url is None else body.url, allowed)
    with _acting(request) as actor:
        try:
            webhook = _webhooks().change(webhook_id, **body.model_dump())
        except WebhookError as error:
            raise _problem(error) from error
        actor.record("changed webhook %s %r: %s, on %s, private text %s", webhook.id, webhook.name, webhook.events,
                     webhook.enabled, webhook.include_private_text)
    return _view(webhook)


@router.delete("/{webhook_id}")
def delete_webhook(webhook_id: str, request: Request):
    with _acting(request) as actor:
        try:
            _webhooks().remove(webhook_id)
        except WebhookError as error:
            raise _problem(error) from error
        DeliveryLog(config.data_dir).forget(webhook_id)
        actor.record("deleted webhook %s", webhook_id)
    return {"ok": True}


@router.post("/{webhook_id}/secret")
def new_webhook_secret(webhook_id: str, request: Request):
    with _acting(request) as actor:
        try:
            secret = _webhooks().replace_secret(webhook_id)
        except WebhookError as error:
            raise _problem(error) from error
        actor.record("made a new secret for webhook %s", webhook_id)
    return {"secret": secret}


@router.post("/{webhook_id}/test")
async def send_test_event(webhook_id: str):
    return asdict(await webhook_sender.send_test(_webhook_or_404(webhook_id)))


@router.get("/{webhook_id}/deliveries")
def list_deliveries(webhook_id: str):
    _webhook_or_404(webhook_id)
    return {"deliveries": [asdict(delivery) for delivery in DeliveryLog(config.data_dir).of(webhook_id)]}
