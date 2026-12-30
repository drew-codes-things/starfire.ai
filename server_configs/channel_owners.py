from __future__ import annotations

import logging

from fastapi import HTTPException

import access
import permissions
import user_data
from channel_store import Channel, ChannelStore
from channel_talk import shown_name

logger = logging.getLogger(__name__)

DELETE_IT = "delete"
NOT_A_MEMBER = "only a member can become the owner"
CANNOT_ACT = "that member is disabled or has no right to channels, so the channel cannot be given to them"
LEFT_ON_DISK = ("the channel is closed for everyone, but some of its files could not be removed; starfire tries again "
                "with the next deletion and when it starts")


def is_closed(user_id: str) -> bool:
    registry = user_data.registry
    return registry is not None and registry.belongs_to_a_closed_account(registry.dir_for(user_id))


def can_act(channel: Channel, account) -> bool:
    return (channel.holds(account) and permissions.USE_CHANNELS in access.permissions_of(account)
            and not is_closed(account.id))


def has_active_owner(channel: Channel, accounts: list) -> bool:
    return any(account.id == channel.owner and can_act(channel, account) for account in accounts)


def without_active_owner(store: ChannelStore, accounts: list) -> list[Channel]:
    return [channel for channel in store.readable() if not has_active_owner(channel, accounts)]


def require_heir(channel: Channel, heir_id: str, accounts: list) -> None:
    heir = next((account for account in accounts if account.id == heir_id), None)
    if not channel.holds(heir):
        raise HTTPException(400, NOT_A_MEMBER)
    if not can_act(channel, heir):
        raise HTTPException(400, CANNOT_ACT)


def give(channel: Channel, heir_id: str, accounts: list) -> None:
    require_heir(channel, heir_id, accounts)
    channel.make_owner(heir_id)


def finish_deletion(store: ChannelStore, closed: str) -> None:
    try:
        store.remove_closed(closed)
    except OSError as error:
        logger.warning("what is left of the deleted channel %s could not be removed: %s", closed, error)
        raise HTTPException(503, LEFT_ON_DISK) from error


def view(channel: Channel, accounts: list) -> dict:
    owner = next((account for account in accounts if account.id == channel.owner), None)
    return {"id": channel.id, "name": channel.name, "owner": shown_name(owner),
            "members": sorted((shown_name(account) for account in accounts if channel.holds(account)), key=str.casefold),
            "last_used": channel.last_used or channel.created,
            "heirs": [{"id": account.id, "name": shown_name(account), "email": account.email} for account in accounts
                      if account.id != channel.owner and can_act(channel, account)]}
