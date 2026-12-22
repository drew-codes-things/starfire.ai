from __future__ import annotations

import contextvars
import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass

from fastapi import HTTPException, Request

import permissions
from config import config
from role_store import RoleStore

logger = logging.getLogger(__name__)
NO_SUCH_ROLE = f"role must be one of {', '.join(permissions.BUILT_IN_ROLES)} or a role made under Settings, Roles"
ROLES_FILE_UNREADABLE = ("The roles file (data/roles.json) cannot be read, so accounts with a made role can do nothing. "
                         "An admin can set the file aside and start again with the built-in roles under Settings, Roles.")

authority_lock = threading.RLock()
acting_key: contextvars.ContextVar = contextvars.ContextVar("starfire_acting_key", default=None)


def custom_roles() -> RoleStore:
    return RoleStore(config.data_dir)


def permissions_of_role(role_id: str) -> frozenset[str]:
    if role_id == permissions.ADMIN_ROLE:
        return permissions.EVERYTHING
    if role_id == permissions.USER_ROLE:
        return permissions.EVERYONE
    try:
        role = custom_roles().get(role_id)
    except OSError as error:
        logger.error("the role %s holds nothing until the roles file can be read: %s", role_id, error)
        return frozenset()
    return role.held() if role else frozenset()


def reach_of_role(role_id: str) -> frozenset[str]:
    if role_id in permissions.BUILT_IN_ROLES:
        return permissions_of_role(role_id)
    try:
        role = custom_roles().get(role_id)
    except OSError:
        return permissions.EVERYTHING
    return role.held() if role and role.is_understood() else permissions.EVERYTHING


def roles_file_problem() -> str:
    try:
        custom_roles().list()
    except OSError:
        return ROLES_FILE_UNREADABLE
    return ""


def role_problem(role_id: str) -> str:
    if role_id in permissions.BUILT_IN_ROLES:
        return ""
    try:
        return "" if custom_roles().get(role_id) else NO_SUCH_ROLE
    except OSError:
        return ROLES_FILE_UNREADABLE


def role_name(role_id: str) -> str:
    if role_id in permissions.BUILT_IN_ROLES:
        return role_id
    try:
        role = custom_roles().get(role_id)
    except OSError:
        return "unreadable role"
    return role.name if role else "removed or unreadable role"


def permissions_of(user) -> frozenset[str]:
    if user is None or getattr(user, "disabled", False):
        return frozenset()
    return permissions_of_role(user.role)


def areas_of_key(key) -> frozenset[str]:
    if key.scopes is None:
        return frozenset({permissions.MODELS_API})
    if not isinstance(key.scopes, list):
        return frozenset()
    return frozenset(name for name in key.scopes if isinstance(name, str)) & permissions.FOR_KEYS


def permissions_of_key(key, owner) -> frozenset[str]:
    return areas_of_key(key) & permissions_of(owner)


def held_by(user) -> frozenset[str]:
    key = acting_key.get()
    return permissions_of(user) if key is None else permissions_of_key(key, user)


def is_full_admin(user) -> bool:
    return (user is not None and not getattr(user, "disabled", False) and user.role == permissions.ADMIN_ROLE
            and acting_key.get() is None)


@dataclass(frozen=True)
class Actor:
    user: object
    held: frozenset[str]

    def require(self, wanted: frozenset[str], what: str) -> None:
        missing = wanted - self.held
        if missing:
            raise HTTPException(403, f"{what} more than you hold: {permissions.labels(missing)}")

    def require_role(self, role_id: str, what: str) -> None:
        self.require(reach_of_role(role_id), what)

    def record(self, text: str, *details) -> None:
        logger.info("audit: %s " + text, self.user.id, *details)


@contextmanager
def acting(users, request: Request, need: str):
    signed_in = getattr(request.state, "user", None)
    if signed_in is None:
        raise HTTPException(401, "not logged in")
    with authority_lock:
        user = users.find_by_id(signed_in.id)
        actor = Actor(user, held_by(user))
        if need not in actor.held:
            raise HTTPException(403, f"your role does not allow this: {permissions.labels({need})}")
        yield actor
