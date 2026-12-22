from __future__ import annotations

import glob
import logging
import os
import re

from api_key_manager import APIKeyManager
from auth import KnownAddresses, User, UserStore
from model_access import ModelAccessStore, ModelAccessUnreadable
from passkeys import PasskeyStore

logger = logging.getLogger(__name__)

MAIL_ACCOUNTS_FILE = "email_accounts.json"
MAIL_ACCOUNT_ID = re.compile(rb'"id"\s*:\s*"([0-9a-f]{12})"')


def with_default_models(users: UserStore, data_dir: str, user: User) -> User:
    try:
        ModelAccessStore(data_dir).apply_default_to(user.id)
    except Exception:
        users.discard(user.id)
        raise
    return user


def create_account(users: UserStore, data_dir: str, email: str, name: str, password: str, role: str) -> User:
    return with_default_models(users, data_dir, users.create(email, name, password, role))


def import_account(users: UserStore, data_dir: str, email: str, name: str, role: str,
                   password_hash: str) -> User | None:
    if users.find_by_email(email) is not None:
        return None
    user = users.upsert(email=email, name=name, role=role, password_hash=password_hash)
    return with_default_models(users, data_dir, user)


def _mail_account_ids(user_dir: str | None) -> set[str]:
    if not user_dir:
        return set()
    listed = os.path.join(user_dir, MAIL_ACCOUNTS_FILE)
    ids = set()
    for path in [listed, *glob.glob(glob.escape(listed) + ".unreadable-*")]:
        if os.path.exists(path):
            with open(path, "rb") as handle:
                ids.update(found.decode() for found in MAIL_ACCOUNT_ID.findall(handle.read()))
    return ids


def remove_account_leftovers(data_dir: str, user_id: str, email: str, user_dir: str | None) -> None:
    keys = APIKeyManager(data_dir)
    stored = keys.load()
    for account_id in _mail_account_ids(user_dir) & set(stored):
        keys.delete(account_id)
    KnownAddresses(data_dir).forget(email)
    removed_passkeys = PasskeyStore(data_dir).remove_all_for(user_id)
    if removed_passkeys:
        logger.info("deleting account %s removed its %d passkey(s)", user_id, removed_passkeys)
    try:
        ModelAccessStore(data_dir).set_allowed(user_id, None)
    except ModelAccessUnreadable as error:
        logger.warning("account %s was deleted but its entry in the model access list was left there: %s",
                       user_id, error)
