from __future__ import annotations

import logging
import os
import re
import time
import uuid
from collections import Counter
from dataclasses import dataclass

import permissions
from atomic_io import atomic_write_json, holds_file_lock, json_kept_in_place, set_aside_unreadable
from writable_text import with_whole_texts

logger = logging.getLogger(__name__)

ROLES_FILE = "roles.json"
ROLE_ID_PREFIX = "role-"
MAX_ROLE_NAME_CHARS = 80
MAX_ROLES = 100
PRIVATE_FILE_MODE = 0o600
UNSHOWABLE = re.compile(r"[\x00-\x1f\x7f]")


class RoleError(ValueError):
    pass


class NoSuchRole(RoleError):
    pass


@dataclass
class Role:
    id: str
    name: str
    permissions: list[str]
    created: float = 0.0

    def held(self) -> frozenset[str]:
        return frozenset(self.permissions) & permissions.FOR_ROLES

    def is_understood(self) -> bool:
        return set(self.permissions) <= permissions.FOR_ROLES

    def for_file(self) -> dict:
        return {"id": self.id, "name": self.name, "permissions": self.permissions, "created": self.created}


def cleaned_permissions(wanted) -> list[str]:
    if not isinstance(wanted, list) or not all(isinstance(name, str) for name in wanted):
        raise RoleError("permissions must be a list of permission names")
    unknown = sorted(set(wanted) - permissions.EVERYTHING)
    if unknown:
        raise RoleError(f"there is no permission called {', '.join(unknown)}")
    reserved = set(wanted) - permissions.FOR_ROLES
    if reserved:
        raise RoleError(f"only the built-in admin role can hold: {permissions.labels(reserved)}")
    if not wanted:
        raise RoleError("pick at least one permission")
    return sorted(set(wanted))


def _stored_role(item) -> Role | None:
    if not isinstance(item, dict) or not all(isinstance(item.get(name), str) for name in ("id", "name")):
        return None
    held = item.get("permissions")
    if not item["id"].startswith(ROLE_ID_PREFIX) or not isinstance(held, list):
        return None
    if not all(isinstance(name, str) for name in held):
        return None
    return Role(**with_whole_texts({"id": item["id"], "name": item["name"]}), permissions=held, created=item.get("created", 0.0))


def _id_of(entry) -> str | None:
    return entry.get("id") if isinstance(entry, dict) and isinstance(entry.get("id"), str) else None


class RoleStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, ROLES_FILE)

    def _entries(self) -> list:
        return json_kept_in_place(self.path, list) if os.path.exists(self.path) else []

    def _roles_in(self, entries: list) -> list[Role]:
        times_listed = Counter(_id_of(entry) for entry in entries)
        roles = [role for role in map(_stored_role, entries) if role is not None and times_listed[role.id] == 1]
        if len(roles) != len(entries):
            logger.warning("roles file %s: skipped %d unreadable entries", self.path, len(entries) - len(roles))
        return roles

    def list(self) -> list[Role]:
        return self._roles_in(self._entries())

    def get(self, role_id: str) -> Role | None:
        return next((role for role in self.list() if role.id == role_id), None)

    def _save(self, entries: list) -> None:
        atomic_write_json(self.path, entries)
        os.chmod(self.path, PRIVATE_FILE_MODE)

    @holds_file_lock()
    def start_over(self) -> str:
        try:
            self._entries()
        except OSError:
            aside = set_aside_unreadable(self.path)
        else:
            raise RoleError("the roles file can be read, so there is nothing to repair")
        self._save([])
        self._entries()
        return os.path.basename(aside)

    def _free_name(self, name: str, roles: list[Role], own_id: str = "") -> str:
        kept = (name or "").strip()
        if not kept or len(kept) > MAX_ROLE_NAME_CHARS or UNSHOWABLE.search(kept):
            raise RoleError(f"give the role a name of 1 to {MAX_ROLE_NAME_CHARS} characters on one line")
        taken = {role.name.casefold() for role in roles if role.id != own_id} | set(permissions.BUILT_IN_ROLES)
        if kept.casefold() in taken:
            raise RoleError(f"there is already a role called {kept}")
        return kept

    @holds_file_lock()
    def add(self, name: str, wanted) -> Role:
        entries = self._entries()
        roles = self._roles_in(entries)
        if len(entries) >= MAX_ROLES:
            raise RoleError(f"at most {MAX_ROLES} roles")
        role = Role(id=ROLE_ID_PREFIX + uuid.uuid4().hex[:12], name=self._free_name(name, roles),
                    permissions=cleaned_permissions(wanted), created=time.time())
        self._save([*entries, role.for_file()])
        return role

    @holds_file_lock()
    def change(self, role_id: str, name: str | None, wanted) -> Role:
        entries = self._entries()
        roles = self._roles_in(entries)
        role = next((role for role in roles if role.id == role_id), None)
        if role is None:
            raise NoSuchRole("no such role")
        changes = {}
        if name is not None:
            changes["name"] = role.name = self._free_name(name, roles, role_id)
        if wanted is not None:
            changes["permissions"] = role.permissions = cleaned_permissions(wanted)
        self._save([{**entry, **changes} if _id_of(entry) == role_id else entry for entry in entries])
        return role

    @holds_file_lock()
    def remove(self, role_id: str) -> None:
        entries = self._entries()
        if not any(role.id == role_id for role in self._roles_in(entries)):
            raise NoSuchRole("no such role")
        self._save([entry for entry in entries if _id_of(entry) != role_id])
