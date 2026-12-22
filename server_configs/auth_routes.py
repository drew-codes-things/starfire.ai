import logging

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from auth import (ACCOUNT_LOCKOUT_SECONDS, ACCOUNT_MAX_FAILED_LOGINS, LOGIN_ATTEMPT_WINDOW_SECONDS,
                  LOGIN_ATTEMPTS_PER_ADDRESS, MAX_FIELD_CHARS, SESSION_COOKIE, WRONG_CURRENT_PASSWORD,
                  AccountError, KnownAddresses, LoginLimiter, SessionStore, SetupCode, User, UserStore, client_address,
                  current_user, forget_legacy_cookie, normalise_email, parse_networks, request_host,
                  require_admin, all_session_tokens, set_session_cookie)
import account_creation
from app_keys import AppKeyStore
from config import config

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


class LoginRequest(BaseModel):
    email: str
    password: str


class SetupRequest(BaseModel):
    email: str
    name: str = ""
    password: str
    confirm: str
    code: str = ""


class PasswordRequest(BaseModel):
    current: str
    password: str
    confirm: str


class NewUserRequest(BaseModel):
    email: str
    name: str = ""
    password: str
    role: str = "user"


class UpdateUserRequest(BaseModel):
    name: str | None = None
    role: str | None = None
    disabled: bool | None = None


class ResetPasswordRequest(BaseModel):
    password: str


def _admin(request: Request):
    try:
        return require_admin(request)
    except AccountError as error:
        raise HTTPException(status_code=403 if "admin" in str(error) else 401, detail=str(error))


def _registry():
    import user_data

    return user_data.registry


def _start_session(request: Request, response: Response, user_id: str) -> None:
    token = sessions.create(user_id, request_host(request))
    set_session_cookie(response, token)


def _already_signed_in_as(request: Request, email: str) -> bool:
    user = current_user(request, users, sessions)
    return user is not None and user.email == email


def _account_wait(request: Request, email: str, address: str) -> int:
    if known_addresses.is_known(email, address) or _already_signed_in_as(request, email):
        return 0
    return account_limiter.seconds_locked(email)


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response):
    if len(body.email) > MAX_FIELD_LENGTH or len(body.password) > MAX_FIELD_LENGTH:
        raise HTTPException(status_code=400, detail="email or password is too long")
    address = client_address(request, TRUSTED_PROXIES, config.client_ip_header)
    busy = address_attempts.take_attempt(address)
    if busy:
        raise HTTPException(status_code=429, headers={"Retry-After": str(busy)},
                            detail=f"too many sign-in attempts from this address - try again in {busy} s")
    email = normalise_email(body.email)
    limit_key = f"{address}|{email}"
    wait = limiter.seconds_locked(limit_key) or _account_wait(request, email, address)
    if wait:
        raise HTTPException(status_code=429, detail=f"too many attempts - try again in {wait // 60 + 1} min")
    user = users.verify(body.email, body.password)
    if not user:
        limiter.record_failure(limit_key)
        account_limiter.record_failure(email)
        logger.warning("failed sign-in for %s from %s", email, address)
        raise HTTPException(status_code=401, detail="wrong email or password")
    limiter.reset(limit_key)
    address_attempts.reset(address)
    known_addresses.remember(email, address)
    _start_session(request, response, user.id)
    return user.public()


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
    _admin(request)
    return {"users": [u.public() for u in users.list()]}


@router.post("/users")
def create_user(body: NewUserRequest, request: Request):
    _admin(request)
    if len(body.email) > MAX_FIELD_LENGTH or len(body.password) > MAX_FIELD_LENGTH:
        raise HTTPException(status_code=400, detail="email or password is too long")
    try:
        user = account_creation.create_account(users, config.data_dir, body.email, body.name, body.password, body.role)
    except AccountError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except OSError as error:
        logger.error("a new account could not be given its default models, so it was not made: %s", error)
        raise HTTPException(status_code=500, detail="the account could not be given its default models, so it was "
                                                    "not made; check the server log")
    return user.public()


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UpdateUserRequest, request: Request):
    admin = _admin(request)
    if user_id == admin.id and (body.role not in (None, "admin") or body.disabled):
        raise HTTPException(status_code=400, detail="you can't demote or disable your own account")
    try:
        user = users.update(user_id, name=body.name, role=body.role, disabled=body.disabled)
    except AccountError as error:
        raise HTTPException(status_code=404 if "no such" in str(error) else 400, detail=str(error))
    if user.disabled:
        sessions.revoke_all_for(user.id)
        app_keys.revoke_all_for(user.id)
    return user.public()


@router.post("/users/{user_id}/password")
def reset_user_password(user_id: str, body: ResetPasswordRequest, request: Request):
    _admin(request)
    if len(body.password) > MAX_FIELD_LENGTH:
        raise HTTPException(status_code=400, detail="that password is too long")
    try:
        users.set_password(user_id, body.password, body.password)
    except AccountError as error:
        raise HTTPException(status_code=404 if "no such" in str(error) else 400, detail=str(error))
    sessions.revoke_all_for(user_id)
    app_keys.revoke_all_for(user_id)
    return {"ok": True}


@router.delete("/users/{user_id}")
def delete_user(user_id: str, request: Request):
    admin = _admin(request)
    if user_id == admin.id:
        raise HTTPException(status_code=400, detail="you can't delete your own account")
    try:
        target = users.deletable(user_id)
    except AccountError as error:
        raise HTTPException(status_code=400, detail=str(error))
    if target is None:
        raise HTTPException(status_code=404, detail="no such account")
    try:
        _remove_everything_but_the_login(target)
        users.delete(user_id)
    except AccountError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except OSError as error:
        logger.warning("deleting account %s stopped part way: %s", user_id, error)
        raise HTTPException(status_code=503, detail="the account could not be fully deleted because a data file "
                                                    "could not be read or written; it still exists, try again")
    return {"ok": True}


def _remove_everything_but_the_login(target: User) -> None:
    sessions.revoke_all_for(target.id)
    app_keys.revoke_all_for(target.id)
    registry = _registry()
    user_dir = registry.dir_for(target.id) if registry is not None else None
    account_creation.remove_account_leftovers(config.data_dir, target.id, target.email, user_dir)
    if registry is not None:
        registry.delete_user_data(target.id)


@router.post("/password")
def change_password(body: PasswordRequest, request: Request, response: Response):
    user = current_user(request, users, sessions)
    if not user:
        raise HTTPException(status_code=401, detail="not logged in")
    wait = password_change_limiter.seconds_locked(user.id)
    if wait:
        raise HTTPException(status_code=429, detail=f"too many wrong passwords - try again in {wait // 60 + 1} min",
                            headers={"Retry-After": str(wait)})
    try:
        users.change_password(user.id, body.current, body.password, body.confirm)
    except AccountError as error:
        if str(error) == WRONG_CURRENT_PASSWORD:
            password_change_limiter.record_failure(user.id)
        raise HTTPException(status_code=400, detail=str(error))
    password_change_limiter.reset(user.id)
    sessions.revoke_all_for(user.id)
    _start_session(request, response, user.id)
    return {"ok": True}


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
    return user.public()
