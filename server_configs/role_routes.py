from __future__ import annotations

import logging
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Request

import access
import account_work
import auth_routes
import permissions
from role_store import NoSuchRole, Role, RoleError
from writable_text import WritableBody

router = APIRouter(prefix="/api/roles")
HOLDS_MORE = "that role holds"
GIVES_MORE = "that would give"
NOT_SET_ASIDE = "the roles file could not be set aside, so nothing was changed; check the server log"
logger = logging.getLogger(__name__)


class NewRoleBody(WritableBody):
    name: str
    permissions: list[str]


class RoleChangeBody(WritableBody):
    name: str | None = None
    permissions: list[str] | None = None


def _acting(request: Request):
    return access.acting(auth_routes.users, request, permissions.MANAGE_ROLES)


@contextmanager
def _changing(request: Request):
    with _acting(request) as actor:
        problem = access.roles_file_problem()
        if problem:
            raise HTTPException(503, problem)
        yield actor


def _built_in(role_id: str) -> dict:
    return {"id": role_id, "name": role_id, "permissions": sorted(access.permissions_of_role(role_id)), "built_in": True}


def _view(role: Role) -> dict:
    return {"id": role.id, "name": role.name, "permissions": sorted(role.held()), "built_in": False}


def _refuse_built_in(role_id: str) -> None:
    if role_id in permissions.BUILT_IN_ROLES:
        raise HTTPException(400, "the built-in roles cannot be changed or deleted")


def _problem(error: RoleError) -> HTTPException:
    return HTTPException(404 if isinstance(error, NoSuchRole) else 400, str(error))


@router.get("")
def list_roles(request: Request):
    with _acting(request) as actor:
        accounts = [user.role for user in auth_routes.users.list()]
        listed = [_built_in(role_id) for role_id in permissions.BUILT_IN_ROLES]
        problem = access.roles_file_problem()
        listed += [] if problem else [_view(role) for role in access.custom_roles().list()]
        roles = [{**role, "accounts": accounts.count(role["id"]),
                  "may_change": not role["built_in"] and access.reach_of_role(role["id"]) <= actor.held} for role in listed]
        offered = [{**permission.public(), "held": name in actor.held}
                   for name, permission in permissions.PERMISSIONS.items() if permission.for_roles]
    return {"roles": roles, "permissions": offered, "problem": problem}


@router.post("/repair")
def start_over(request: Request):
    with _acting(request) as actor:
        if not access.is_full_admin(actor.user):
            raise HTTPException(403, "only an admin can do that")
        try:
            kept_as = access.custom_roles().start_over()
        except RoleError as error:
            raise HTTPException(409, str(error)) from error
        except OSError as error:
            logger.error("the unreadable roles file could not be set aside: %s", error)
            raise HTTPException(503, NOT_SET_ASIDE) from error
        actor.record("set the unreadable roles file aside as %s and started again with the built-in roles", kept_as)
    return {"ok": True, "kept_as": kept_as}


@router.post("")
def create_role(body: NewRoleBody, request: Request):
    with _changing(request) as actor:
        actor.require(frozenset(body.permissions) & permissions.FOR_ROLES, GIVES_MORE)
        try:
            role = access.custom_roles().add(body.name, body.permissions)
        except RoleError as error:
            raise _problem(error) from error
        actor.record("made role %s %r with %s", role.id, role.name, role.permissions)
    return _view(role)


@router.patch("/{role_id}")
def change_role(role_id: str, body: RoleChangeBody, request: Request):
    _refuse_built_in(role_id)
    with _changing(request) as actor:
        actor.require_role(role_id, HOLDS_MORE)
        actor.require(frozenset(body.permissions or ()) & permissions.FOR_ROLES, GIVES_MORE)
        try:
            role = access.custom_roles().change(role_id, body.name, body.permissions)
        except RoleError as error:
            raise _problem(error) from error
        actor.record("changed role %s to %r with %s", role.id, role.name, role.permissions)
        account_work.end_what_lost_its_rights()
    return _view(role)


@router.delete("/{role_id}")
def delete_role(role_id: str, request: Request):
    _refuse_built_in(role_id)
    with _changing(request) as actor:
        actor.require_role(role_id, HOLDS_MORE)
        if any(user.role == role_id for user in auth_routes.users.list()):
            raise HTTPException(409, "accounts still have that role; give them another one first")
        try:
            access.custom_roles().remove(role_id)
        except RoleError as error:
            raise _problem(error) from error
        actor.record("deleted role %s", role_id)
    return {"ok": True}
