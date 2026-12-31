import contextlib
import logging
import os
from collections.abc import Iterator

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field, model_validator

from auth import (ACCOUNT_LOCKOUT_SECONDS, ACCOUNT_MAX_FAILED_LOGINS, LOGIN_ATTEMPT_WINDOW_SECONDS,
                  LOGIN_ATTEMPTS_PER_ADDRESS, MAX_FIELD_CHARS, SESSION_COOKIE, WRONG_CURRENT_PASSWORD,
                  AccountError, KnownAddresses, LoginLimiter, SessionStore, SetupCode, User, UserStore, accepted_session_token,
                  client_address,
                  current_user, forget_legacy_cookie, normalise_email, parse_networks, request_host,
                  all_session_tokens, set_session_cookie)
import access
import account_work
import account_creation
import channel_live
import channel_owners
import permissions
import server_events
from app_keys import AppKeyStore
from atomic_io import StoreBusy
from channel_store import Channel, ChannelIsShared, ChannelStore, NoSuchChannel, OpenChannel
from config import config
from passkeys import PasskeyStore, end_every_sign_in
from writable_text import WRONG_FORM, FormCheckedBody, WritableBody

router = APIRouter(prefix="/api/auth")
users = UserStore(config.data_dir)
sessions = SessionStore(config.data_dir, identity_check_hosts=config.identity_check_hosts())
app_keys = AppKeyStore(config.data_dir)
limiter = LoginLimiter()
account_limiter = LoginLimiter(max_failures=ACCOUNT_MAX_FAILED_LOGINS, lockout_seconds=ACCOUNT_LOCKOUT_SECONDS)
address_attempts = LoginLimiter(max_failures=LOGIN_ATTEMPTS_PER_ADDRESS, lockout_seconds=LOGIN_ATTEMPT_WINDOW_SECONDS)
password_change_limiter = LoginLimiter()
known_addresses = KnownAddresses(config.data_dir)
setup_code_limiter = LoginLimiter()
logger = logging.getLogger(__name__)
TRUSTED_PROXIES = parse_networks(config.trusted_proxies)


def needs_first_account() -> bool:
    return not users.has_users() and not users.was_set_up()


setup_code = SetupCode(needs_first_account)

MAX_FIELD_LENGTH = MAX_FIELD_CHARS
PASSWORD_CHANGED_LOG_IN_AGAIN = "your password was changed - log in again with the new one"


class LoginRequest(WritableBody):
    email: str
    password: str


class SetupRequest(WritableBody):
    email: str
    name: str = ""
    password: str
    confirm: str
    code: str = ""


class PasswordRequest(WritableBody):
    current: str
    password: str
    confirm: str


class NewUserRequest(FormCheckedBody):
    email: str
    name: str = ""
    password: str
    role: str = "user"


class UpdateUserRequest(FormCheckedBody):
    name: str | None = None
    role: str | None = None
    disabled: bool | None = None

    @model_validator(mode="after")
    def _changes_something(self):
        if self.name is None and self.role is None and self.disabled is None:
            raise HTTPException(400, WRONG_FORM)
        return self


class ResetPasswordRequest(FormCheckedBody):
    password: str


class DeleteUserRequest(FormCheckedBody):
    channels: dict[str, str] = Field(default_factory=dict)


class NewOwnerRequest(FormCheckedBody):
    account: str


class SignInEnded(AccountError):
    pass


def managing(request: Request):
    return access.acting(users, request, permissions.MANAGE_ACCOUNTS)


HOLDS_MORE = "that account holds"
GIVES_MORE = "that would give"
ONLY_AN_ADMIN_SETTLES = "only an admin can give channels to a new owner or delete them for their owner"


def _quoted_for_log(name: str) -> str:
    return repr(name) if len(name) <= MAX_FIELD_LENGTH else f"{name[:MAX_FIELD_LENGTH]!r} (cut)"


def reachable(actor: access.Actor, user_id: str) -> User | None:
    target = users.find_by_id(user_id)
    if target:
        actor.require_role(target.role, HOLDS_MORE)
    return target


def _account_view(user: User) -> dict:
    return {**user.public(), "role_name": access.role_name(user.role)}


def _registry():
    import user_data

    return user_data.registry


def _start_session(request: Request, response: Response, user_id: str, is_still_allowed=lambda: True,
                   token: str = "") -> str:
    token = sessions.create(user_id, request_host(request), token)
    if not is_still_allowed():
        sessions.revoke(token)
        raise SignInEnded("the account changed during the sign-in")
    set_session_cookie(response, token)
    return token


def _already_signed_in_as(request: Request, email: str) -> bool:
    user = current_user(request, users, sessions)
    return user is not None and user.email == email


def _account_wait(request: Request, email: str, address: str) -> int:
    if known_addresses.is_known(email, address) or _already_signed_in_as(request, email):
        return 0
    return account_limiter.seconds_locked(email)


def take_sign_in_attempt(address: str) -> None:
    busy = address_attempts.take_attempt(address)
    if busy:
        raise HTTPException(status_code=429, headers={"Retry-After": str(busy)},
                            detail=f"too many sign-in attempts from this address - try again in {busy} s")


def refuse_locked_account(request: Request, email: str, address: str) -> None:
    wait = limiter.seconds_locked(_limit_key(address, email)) or _account_wait(request, email, address)
    if wait:
        raise HTTPException(status_code=429, detail=f"too many attempts - try again in {wait // 60 + 1} min")


def record_failed_sign_in(email: str, address: str) -> None:
    limiter.record_failure(_limit_key(address, email))
    account_limiter.record_failure(email)


def complete_sign_in(user: User, address: str, request: Request, response: Response, is_still_allowed,
                     token: str = "") -> dict:
    _start_session(request, response, user.id, is_still_allowed, token)
    limiter.reset(_limit_key(address, user.email))
    address_attempts.reset(address)
    known_addresses.remember(user.email, address)
    return user.public()


def _limit_key(address: str, email: str) -> str:
    return f"{address}|{email}"


def _refuse_password_sign_in(email: str, address: str) -> HTTPException:
    record_failed_sign_in(email, address)
    logger.warning("failed sign-in for %s from %s", email, address)
    return HTTPException(status_code=401, detail="wrong email or password")


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response):
    if len(body.email) > MAX_FIELD_LENGTH or len(body.password) > MAX_FIELD_LENGTH:
        raise HTTPException(status_code=400, detail="email or password is too long")
    address = client_address(request, TRUSTED_PROXIES, config.client_ip_header)
    take_sign_in_attempt(address)
    email = normalise_email(body.email)
    refuse_locked_account(request, email, address)
    user = users.verify(body.email, body.password)
    if not user:
        raise _refuse_password_sign_in(email, address)
    try:
        return complete_sign_in(user, address, request, response, lambda: users.is_unchanged(user))
    except SignInEnded:
        raise _refuse_password_sign_in(email, address)


@router.get("/status")
def status():
    return {"has_users": users.has_users()}


def _check_setup_code(code: str, request: Request) -> None:
    if len(code) > MAX_FIELD_LENGTH:
        raise HTTPException(status_code=400, detail="that setup code is too long")
    address = client_address(request, TRUSTED_PROXIES, config.client_ip_header)
    busy = address_attempts.take_attempt(address)
    if busy:
        raise HTTPException(status_code=429, headers={"Retry-After": str(busy)},
                            detail=f"too many attempts from this address - try again in {busy} s")
    wait = setup_code_limiter.take_attempt(address)
    if wait:
        raise HTTPException(status_code=429, headers={"Retry-After": str(wait)},
                            detail=f"too many wrong setup codes - try again in {wait // 60 + 1} min")
    if not setup_code.matches(code):
        logger.warning("wrong setup code from %s", address)
        raise HTTPException(status_code=401, detail="that setup code is wrong - starfire prints it in its log when it starts")
    setup_code_limiter.reset(address)


@router.post("/setup")
def setup(body: SetupRequest, request: Request, response: Response):
    _check_setup_code(body.code, request)
    try:
        user = users.create_first(body.email, body.name, body.password, body.confirm)
    except AccountError as error:
        raise HTTPException(status_code=400, detail=str(error))
    setup_code.spend()
    registry = _registry()
    if registry is not None:
        registry.migrate_legacy(user.id)
    _start_session(request, response, user.id)
    return user.public()


@router.get("/users")
def list_users(request: Request):
    with managing(request) as actor:
        problem = access.roles_file_problem()
        made = [] if problem else [role.id for role in access.custom_roles().list()]
        offered = [*permissions.BUILT_IN_ROLES, *made]
        roles = [{"id": role_id, "name": access.role_name(role_id)} for role_id in offered
                 if access.reach_of_role(role_id) <= actor.held]
        listed = [{**_account_view(u), "may_change": access.reach_of_role(u.role) <= actor.held} for u in users.list()]
    return {"users": listed, "roles": roles, "roles_problem": problem}


@router.post("/users")
def create_user(body: NewUserRequest, request: Request):
    if len(body.email) > MAX_FIELD_LENGTH or len(body.password) > MAX_FIELD_LENGTH:
        raise HTTPException(status_code=400, detail="email or password is too long")
    try:
        with managing(request) as actor:
            actor.require_role(body.role, GIVES_MORE)
            user = account_creation.create_account(users, config.data_dir, body.email, body.name, body.password, body.role)
            actor.record("made account %s with role %s", user.id, user.role)
    except AccountError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except StoreBusy:
        raise
    except OSError as error:
        logger.error("a new account could not be given its default models, so it was not made: %s", error)
        raise HTTPException(status_code=500, detail="the account could not be given its default models, so it was "
                                                    "not made; check the server log")
    server_events.publish(server_events.USER_CREATED, {"account_id": user.id, "role": user.role},
                          lambda: {"name": user.name, "email": user.email})
    return user.public()


def _end_everything_open(user_id: str) -> None:
    with account_work.ending_everything_of(user_id, account_work.ACCOUNT_CLOSED):
        sessions.revoke_all_for(user_id)
        app_keys.revoke_all_for(user_id)


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UpdateUserRequest, request: Request):
    with managing(request) as actor:
        if user_id == actor.user.id and (body.role not in (None, actor.user.role) or body.disabled):
            raise HTTPException(status_code=400, detail="you can't demote or disable your own account")
        before = reachable(actor, user_id)
        if body.role is not None:
            actor.require_role(body.role, GIVES_MORE)
        try:
            user = users.update(user_id, name=body.name, role=body.role, disabled=body.disabled)
        except AccountError as error:
            raise HTTPException(status_code=404 if "no such" in str(error) else 400, detail=str(error))
        if user.disabled:
            _end_everything_open(user.id)
        if user.name != before.name:
            actor.record("renamed account %s from %s to %s", user.id, _quoted_for_log(before.name),
                         _quoted_for_log(user.name))
        if user.role != before.role:
            actor.record("changed account %s from role %s to %s", user.id, before.role, user.role)
            account_work.end_what_lost_its_rights()
            channel_live.recheck_everyone()
    return user.public()


@router.post("/users/{user_id}/password")
def reset_user_password(user_id: str, body: ResetPasswordRequest, request: Request):
    if len(body.password) > MAX_FIELD_LENGTH:
        raise HTTPException(status_code=400, detail="that password is too long")
    with managing(request) as actor:
        reachable(actor, user_id)
        try:
            users.set_password(user_id, body.password, body.password)
        except AccountError as error:
            raise HTTPException(status_code=404 if "no such" in str(error) else 400, detail=str(error))
        with account_work.ending_everything_of(user_id, account_work.PASSWORD_CHANGED):
            try:
                removed = end_every_sign_in(sessions, PasskeyStore(config.data_dir), user_id)
            finally:
                app_keys.revoke_all_for(user_id)
        if removed:
            logger.info("password reset by %s removed %d passkey(s) of account %s", actor.user.email, removed, user_id)
    return {"ok": True}


@router.delete("/users/{user_id}")
def delete_user(user_id: str, request: Request, body: DeleteUserRequest | None = None):
    with managing(request) as actor:
        if user_id == actor.user.id:
            raise HTTPException(status_code=400, detail="you can't delete your own account")
        reachable(actor, user_id)
        return _delete_account(user_id, actor, body.channels if body else {})


def _nothing_new_for(user_id: str):
    registry = _registry()
    return contextlib.nullcontext() if registry is None else registry.deleting(user_id)


def _shared_channels_of(user_id: str) -> list[Channel]:
    accounts = users.list()
    return [channel for channel in ChannelStore(config.data_dir).owned_by(user_id)
            if channel.others_than(user_id, accounts)]


def _refuse_while_channels_are_shared(user_id: str, actor: access.Actor) -> JSONResponse:
    accounts, shared = users.list(), _shared_channels_of(user_id)
    names = ", ".join(f'"{channel.name}"' for channel in shared)
    detail = f"this account owns channels with other members: {names}; "
    detail += "give each to one of its members or delete it" if access.is_full_admin(actor.user) else ONLY_AN_ADMIN_SETTLES
    views = [channel_owners.view(channel, accounts) for channel in shared] if access.is_full_admin(actor.user) else []
    return JSONResponse({"detail": detail, "channels": views}, status_code=409)


def _settle(channel_id: str, user_id: str, choice: str, actor: access.Actor) -> None:
    store = ChannelStore(config.data_dir)
    try:
        with store.changing(channel_id) as opened:
            if opened.channel.owner != user_id:
                return
            if choice == channel_owners.DELETE_IT:
                closed = store.close(channel_id)
            else:
                channel_owners.give(opened.channel, choice, users.list())
    except NoSuchChannel:
        return
    if choice == channel_owners.DELETE_IT:
        actor.record("deleted channel %s with its owner %s", channel_id, user_id)
    else:
        actor.record("gave channel %s of account %s to account %s", channel_id, user_id, choice)
    channel_live.announce(channel_id)
    if choice == channel_owners.DELETE_IT:
        store.remove_closed(closed)


def _settle_channels(user_id: str, actor: access.Actor, choices: dict[str, str]) -> None:
    shared = _shared_channels_of(user_id)
    if any(channel.id not in choices for channel in shared):
        raise ChannelIsShared(user_id)
    if shared:
        _require_admin(actor)
    for channel in shared:
        if choices[channel.id] != channel_owners.DELETE_IT:
            channel_owners.require_heir(channel, choices[channel.id], users.list())
    for channel in shared:
        _settle(channel.id, user_id, choices[channel.id], actor)


def _why_the_account_stays(error: OSError, actor: access.Actor) -> str:
    path = getattr(error, "path", None) or error.filename
    data_dir = os.path.realpath(config.data_dir)
    if not path or not access.is_full_admin(actor.user) or not os.path.realpath(path).startswith(data_dir + os.sep):
        return ("the account could not be fully deleted because a data file could not be read or written; it still "
                "exists, try again")
    return (f"the account could not be fully deleted, because {os.path.relpath(os.path.realpath(path), data_dir)} could "
            f"not be read or written; it still exists. To go on, make sure starfire can read and change it, then "
            "try again")


def _delete_account(user_id: str, actor: access.Actor, choices: dict[str, str]):
    try:
        target = users.deletable(user_id)
    except AccountError as error:
        raise HTTPException(status_code=400, detail=str(error))
    if target is None:
        raise HTTPException(status_code=404, detail="no such account")
    try:
        with _nothing_new_for(user_id):
            _settle_channels(user_id, actor, choices)
            _remove_everything_but_the_login(target)
            users.delete(user_id)
    except ChannelIsShared:
        return _refuse_while_channels_are_shared(user_id, actor)
    except AccountError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except OSError as error:
        logger.warning("deleting account %s stopped part way: %s", user_id, error)
        raise HTTPException(status_code=503, detail=_why_the_account_stays(error, actor)) from error
    return {"ok": True}


def _require_admin(actor: access.Actor) -> None:
    if not access.is_full_admin(actor.user):
        raise HTTPException(status_code=403, detail=ONLY_AN_ADMIN_SETTLES)


@router.get("/ownerless-channels")
def list_ownerless_channels(request: Request):
    with managing(request) as actor:
        _require_admin(actor)
        accounts = users.list()
        listed = channel_owners.without_active_owner(ChannelStore(config.data_dir), accounts)
    return {"channels": [channel_owners.view(channel, accounts) for channel in listed]}


@contextlib.contextmanager
def _changing_ownerless(channel_id: str) -> Iterator[OpenChannel]:
    try:
        with ChannelStore(config.data_dir).changing(channel_id) as opened:
            if channel_owners.has_active_owner(opened.channel, users.list()):
                raise HTTPException(status_code=409, detail="this channel has an active owner, so it stays with them")
            yield opened
    except NoSuchChannel as error:
        raise HTTPException(status_code=404, detail="there is no such channel") from error


@router.put("/ownerless-channels/{channel_id}/owner")
def appoint_channel_owner(channel_id: str, body: NewOwnerRequest, request: Request):
    with managing(request) as actor:
        _require_admin(actor)
        with _changing_ownerless(channel_id) as opened:
            former = opened.channel.owner
            channel_owners.give(opened.channel, body.account, users.list())
        actor.record("made account %s the owner of channel %s in place of account %s", body.account, channel_id, former)
    channel_live.announce(channel_id)
    return {"ok": True}


@router.delete("/ownerless-channels/{channel_id}")
def delete_ownerless_channel(channel_id: str, request: Request):
    with managing(request) as actor:
        _require_admin(actor)
        store = ChannelStore(config.data_dir)
        store.clear_deleted()
        with _changing_ownerless(channel_id) as opened:
            closed = store.close(channel_id)
            actor.record("deleted channel %s, whose owner %s was not active", channel_id, opened.channel.owner)
        channel_live.announce(channel_id)
        channel_owners.finish_deletion(store, closed)
    return {"ok": True}


def _tell_channels(channel_ids: list[str]) -> None:
    for channel_id in channel_ids:
        channel_live.announce(channel_id)


def _remove_everything_but_the_login(target: User) -> None:
    _end_everything_open(target.id)
    registry = _registry()
    user_dir = registry.dir_for(target.id) if registry is not None else None
    account_creation.remove_account_leftovers(config.data_dir, target.id, target.email, user_dir)
    _tell_channels(ChannelStore(config.data_dir).forget_account(target.id, users.list()))
    if registry is not None:
        registry.delete_user_data(target.id)


def _passkeys_that_still_work(user: User, old_token: str, new_token: str) -> list[dict] | None:
    try:
        return PasskeyStore(config.data_dir).keep_through_password_change(user.id, old_token, new_token)
    except OSError as error:
        logger.error("%s changed their password but their passkeys could not be listed: %s", user.email, error)
        return None


@router.post("/password")
def change_password(body: PasswordRequest, request: Request, response: Response):
    user = current_user(request, users, sessions)
    if not user:
        raise HTTPException(status_code=401, detail="not logged in")
    wait = password_change_limiter.take_attempt(user.id)
    if wait:
        raise HTTPException(status_code=429, detail=f"too many wrong passwords - try again in {wait // 60 + 1} min",
                            headers={"Retry-After": str(wait)})
    try:
        old_token = accepted_session_token(request, sessions)
        verified = users.check_password_change(user.id, body.current, body.password, body.confirm)
        changed = sessions.revoke_all_after(user.id, lambda: users.replace_password(verified, body.password))
    except AccountError as error:
        if str(error) != WRONG_CURRENT_PASSWORD:
            password_change_limiter.reset(user.id)
        raise HTTPException(status_code=400, detail=str(error))
    except OSError:
        account_work.end_everything_of(user.id, account_work.PASSWORD_CHANGED)
        raise
    account_work.end_everything_of(user.id, account_work.PASSWORD_CHANGED)
    password_change_limiter.reset(user.id)
    try:
        new_token = _start_session(request, response, user.id, lambda: users.is_unchanged(changed))
    except SignInEnded:
        raise HTTPException(status_code=409, detail="your password was changed again meanwhile - log in with the newest one")
    except StoreBusy:
        raise HTTPException(status_code=503, detail=PASSWORD_CHANGED_LOG_IN_AGAIN)
    return {"ok": True, "passkeys": _passkeys_that_still_work(user, old_token, new_token)}


@router.post("/logout")
def logout(request: Request, response: Response):
    for token in all_session_tokens(request):
        sessions.revoke(token)
    response.delete_cookie(SESSION_COOKIE, path="/", secure=config.cookie_secure)
    forget_legacy_cookie(response)
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    user = current_user(request, users, sessions)
    if not user:
        raise HTTPException(status_code=401, detail="not logged in")
    return {**_account_view(user), "permissions": sorted(access.held_by(user))}
