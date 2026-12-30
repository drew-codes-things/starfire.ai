import hashlib
import logging
import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

import account_work
import auth_routes
from auth import (MAX_FIELD_CHARS, LoginLimiter, User, accepted_session_token, client_address,
                  new_session_token, request_host)
from config import config
from passkey_codec import ALGORITHMS, PasskeyError, to_base64url
from passkeys import (CHALLENGE_SECONDS, OFF_BECAUSE_OF_ADDRESS, REGISTER_TYPE, SIGN_IN_TYPE, ChallengeStore,
                      ExpiringEntries, PasskeySite, PasskeyStore, check_room_for_one_more, cleaned_name, digest,
                      end_every_sign_in, passkey_site, read_client_data, read_sign_in_answer,
                      verify_registration, verify_sign_in)
from writable_text import WritableBody

router = APIRouter(prefix="/api/auth")
logger = logging.getLogger(__name__)

SITE_NAME = "starfire.ai"
CONFIRMED_SECONDS = 10 * 60
CEREMONIES_PER_ADDRESS = 30
CEREMONY_WINDOW_SECONDS = 60
BROWSER_COOKIE = ("__Host-" if config.cookie_secure else "") + "starfire_passkey_"
BROWSER_COOKIE_ID_CHARS = 16
SIGN_IN_REFUSED = "that passkey didn't work - try again, or log in with your password"
CONFIRM_FIRST = "confirm your password first"

challenges = ChallengeStore()
confirmations = ExpiringEntries(CONFIRMED_SECONDS)
ceremony_attempts = LoginLimiter(max_failures=CEREMONIES_PER_ADDRESS, lockout_seconds=CEREMONY_WINDOW_SECONDS)


class ConfirmRequest(WritableBody):
    password: str


class NewPasskeyRequest(WritableBody):
    name: str
    client_data: str
    attestation: str


class NameRequest(WritableBody):
    name: str


class SignInRequest(BaseModel):
    credential_id: str
    client_data: str
    authenticator_data: str
    signature: str
    user_handle: str


def _store() -> PasskeyStore:
    return PasskeyStore(config.data_dir)


def _site() -> PasskeySite | None:
    return passkey_site(config.public_base_url, config.port)


def _site_or_refuse() -> PasskeySite:
    site = _site()
    if site is None:
        raise HTTPException(status_code=409, detail=OFF_BECAUSE_OF_ADDRESS)
    return site


def _address(request: Request) -> str:
    return client_address(request, auth_routes.TRUSTED_PROXIES, config.client_ip_header)


def _take_ceremony(address: str) -> None:
    busy = ceremony_attempts.take_attempt(address)
    if busy:
        raise HTTPException(status_code=429, headers={"Retry-After": str(busy)},
                            detail=f"too many passkey requests from this address - try again in {busy} s")


def _signed_in_user(request: Request) -> User:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="not logged in")
    return user


def _session_token(request: Request) -> str:
    return accepted_session_token(request, auth_routes.sessions)


def _confirmed_user(request: Request) -> User:
    user = _signed_in_user(request)
    if confirmations.get(digest(_session_token(request))) != user.id:
        raise HTTPException(status_code=403, detail=CONFIRM_FIRST)
    return user


def _browser_cookie_name(challenge: str) -> str:
    return BROWSER_COOKIE + hashlib.sha256(challenge.encode()).hexdigest()[:BROWSER_COOKIE_ID_CHARS]


@router.get("/passkey-login")
def passkey_login_status():
    site, address_is_set = _site(), bool(config.public_base_url.strip())
    if site is None:
        return {"available": False, "origin": "", "detail": OFF_BECAUSE_OF_ADDRESS, "address_is_set": address_is_set}
    return {"available": True, "origin": site.origin, "detail": "", "address_is_set": address_is_set}


@router.post("/passkey-login/options")
def passkey_login_options(request: Request, response: Response):
    site = _site_or_refuse()
    _take_ceremony(_address(request))
    browser = secrets.token_urlsafe(32)
    challenge = challenges.issue(SIGN_IN_TYPE, browser)
    response.set_cookie(_browser_cookie_name(challenge), browser, max_age=CHALLENGE_SECONDS, httponly=True,
                        secure=config.cookie_secure, samesite="strict", path="/")
    return {"challenge": challenge, "rpId": site.host, "timeout": CHALLENGE_SECONDS * 1000,
            "userVerification": "required", "allowCredentials": []}


def _refuse_sign_in(reason: Exception, address: str, user: User | None = None) -> HTTPException:
    if user:
        auth_routes.record_failed_sign_in(user.email, address)
    logger.warning("failed passkey sign-in for %s from %s: %s", user.email if user else "an unknown account", address,
                   reason)
    return HTTPException(status_code=401, detail=SIGN_IN_REFUSED)


@router.post("/passkey-login")
def passkey_login(body: SignInRequest, request: Request, response: Response):
    site = _site_or_refuse()
    address = _address(request)
    auth_routes.take_sign_in_attempt(address)
    try:
        answer = read_sign_in_answer(**body.model_dump())
        cookie = _browser_cookie_name(answer.client.challenge)
        challenges.spend(answer.client.challenge, SIGN_IN_TYPE, request.cookies.get(cookie, ""))
    except PasskeyError as error:
        raise _refuse_sign_in(error, address)
    store = _store()
    passkey = store.find(answer.credential_id)
    user = auth_routes.users.find_by_id(passkey.user_id) if passkey else None
    token = new_session_token()

    def is_still_allowed() -> bool:
        account = auth_routes.users.find_by_id(user.id)
        return account is not None and not account.disabled and store.holds(passkey.id)

    try:
        verify_sign_in(answer, passkey if user else None, site)
        if user.disabled:
            raise PasskeyError("the account is disabled")
        auth_routes.refuse_locked_account(request, user.email, address)
        store.record_use(passkey.id, answer.authenticator.sign_count, token)
        signed_in = auth_routes.complete_sign_in(user, address, request, response, is_still_allowed, token)
    except (PasskeyError, auth_routes.SignInEnded) as error:
        raise _refuse_sign_in(error, address, user)
    response.delete_cookie(cookie, path="/", secure=config.cookie_secure)
    logger.info("%s signed in with passkey %s from %s", user.email, passkey.id, address)
    return signed_in


@router.post("/passkeys/confirm")
def confirm_password(body: ConfirmRequest, request: Request):
    user = _signed_in_user(request)
    if len(body.password) > MAX_FIELD_CHARS:
        raise HTTPException(status_code=400, detail="that password is too long")
    wait = auth_routes.password_change_limiter.take_attempt(user.id)
    if wait:
        raise HTTPException(status_code=429, detail=f"too many wrong passwords - try again in {wait // 60 + 1} min",
                            headers={"Retry-After": str(wait)})
    if not auth_routes.users.verify(user.email, body.password):
        logger.warning("wrong password from %s when %s opened their passkeys", _address(request), user.email)
        raise HTTPException(status_code=400, detail="that password is wrong")
    auth_routes.password_change_limiter.reset(user.id)
    confirmations.put(digest(_session_token(request)), user.id)
    return {"ok": True}


@router.get("/passkeys")
def list_passkeys(request: Request):
    user = _confirmed_user(request)
    return {"passkeys": [passkey.public() for passkey in _store().list_for(user.id)]}


@router.post("/passkeys/options")
def new_passkey_options(body: NameRequest, request: Request):
    user = _confirmed_user(request)
    site = _site_or_refuse()
    _take_ceremony(_address(request))
    known = _store().list_for(user.id)
    try:
        cleaned_name(body.name)
        check_room_for_one_more(known)
    except PasskeyError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {
        "challenge": challenges.issue(REGISTER_TYPE, _session_token(request), user.id),
        "rp": {"id": site.host, "name": SITE_NAME},
        "user": {"id": to_base64url(user.id.encode()), "name": user.email, "displayName": user.name},
        "pubKeyCredParams": [{"type": "public-key", "alg": algorithm} for algorithm in ALGORITHMS],
        "timeout": CHALLENGE_SECONDS * 1000,
        "excludeCredentials": [{"type": "public-key", "id": passkey.credential_id} for passkey in known],
        "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True,
                                   "userVerification": "required"},
        "attestation": "none",
    }


@router.post("/passkeys")
def add_passkey(body: NewPasskeyRequest, request: Request):
    user = _signed_in_user(request)
    site = _site_or_refuse()
    token = _session_token(request)

    def is_still_signed_in() -> bool:
        return auth_routes.sessions.user_id_for(token, request_host(request)) == user.id

    try:
        client = read_client_data(body.client_data)
        challenges.spend(client.challenge, REGISTER_TYPE, token, user.id)
        data = verify_registration(client, body.attestation, site)
        added = _store().add(user.id, body.name, data, is_still_signed_in)
    except PasskeyError as error:
        logger.warning("%s could not add a passkey from %s: %s", user.email, _address(request), error)
        raise HTTPException(status_code=400, detail=str(error))
    logger.info("%s added passkey %s from %s", user.email, added.id, _address(request))
    return added.public()


@router.patch("/passkeys/{passkey_id}")
def rename_passkey(passkey_id: str, body: NameRequest, request: Request):
    user = _confirmed_user(request)
    try:
        renamed = _store().rename(user.id, passkey_id, body.name)
    except PasskeyError as error:
        raise HTTPException(status_code=400, detail=str(error))
    if renamed is None:
        raise HTTPException(status_code=404, detail="no such passkey")
    logger.info("%s renamed passkey %s from %s", user.email, renamed.id, _address(request))
    return renamed.public()


@router.delete("/passkeys")
def remove_other_passkeys(request: Request):
    user, token = _confirmed_user(request), _session_token(request)
    with account_work.ending_everything_of(user.id, account_work.SIGNED_OUT_EVERYWHERE):
        removed = end_every_sign_in(auth_routes.sessions, _store(), user.id, except_token=token)
    logger.info("%s removed %d other passkey(s) and ended every other session from %s", user.email, removed,
                _address(request))
    return {"removed": removed}


@router.delete("/passkeys/{passkey_id}")
def remove_passkey(passkey_id: str, request: Request):
    user = _confirmed_user(request)
    if not _store().remove(user.id, passkey_id):
        raise HTTPException(status_code=404, detail="no such passkey")
    logger.info("%s removed passkey %s from %s", user.email, passkey_id, _address(request))
    return {"ok": True}


@router.delete("/users/{user_id}/passkeys")
def remove_passkeys_of(user_id: str, request: Request):
    with auth_routes.managing(request) as actor:
        if user_id == actor.user.id:
            raise HTTPException(status_code=400, detail="remove your own passkeys under Settings > Account")
        target = auth_routes.reachable(actor, user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="no such account")
        removed = _store().remove_all_for(user_id)
        logger.info("%s removed %d passkey(s) of %s from %s", actor.user.email, removed, target.email, _address(request))
    return {"removed": removed}
