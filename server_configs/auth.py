from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from urllib.parse import quote
from datetime import datetime, timezone

import bcrypt
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.routing import Match, Mount
from starlette.websockets import WebSocketClose

import access
import permissions
import user_data
from atomic_io import ProcessLock, StoreBusy, atomic_write_json, json_kept_in_place
from config import config
from withheld_store import MarksUnreadable
from writable_text import holds_only_emoji_joins, holds_unseen, require_writable, with_whole_texts, without_unseen

logger = logging.getLogger(__name__)

LEGACY_SESSION_COOKIE = "starfire_session"
SECURE_SESSION_COOKIE = "__Host-" + LEGACY_SESSION_COOKIE
SESSION_COOKIE = SECURE_SESSION_COOKIE if config.cookie_secure else LEGACY_SESSION_COOKIE
SESSION_LIFETIME_SECONDS = 30 * 24 * 3600
LEGACY_COOKIE_ISSUED_UNTIL = datetime(2026, 11, 18, 13, 30, tzinfo=timezone.utc).timestamp()
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 15 * 60
ACCOUNT_MAX_FAILED_LOGINS = 20
ACCOUNT_LOCKOUT_SECONDS = 60 * 60
KNOWN_ADDRESS_SECONDS = 90 * 24 * 3600
MAX_KNOWN_ADDRESSES = 20
MAX_LIMITER_KEYS = 10_000
LOGIN_ATTEMPTS_PER_ADDRESS = 10
LOGIN_ATTEMPT_WINDOW_SECONDS = 60
WRONG_CURRENT_PASSWORD = "your current password is wrong"
LOGIN_PAGE = "/login.html"
SETUP_PAGE = "/setup.html"
UNSEEN_IN_NAME = ("that name or email address holds a character nobody sees or one that turns the text round; type it "
                  "without it")
JOINED_EMOJI_IN_NAME = "joined emoji cannot be used in names; use single emoji instead"
PUBLIC_PATHS = frozenset({LOGIN_PAGE, "/login.js", "/loginNext.js", "/style.css", "/vendor/fonts.css", "/manifest.webmanifest",
                          "/sw.js", "/offline.html", "/homeScreenLogic.js", "/homeScreen.js", "/api/auth/login",
                          "/api/auth/status", "/api/health",
                          "/passkeyLogic.js", "/passkeyLogin.js", "/api/auth/passkey-login",
                          "/api/auth/passkey-login/options"})
HOME_PATHS = frozenset({"/", "/index.html"})
SETUP_PATHS = frozenset({SETUP_PAGE, "/setup.js", "/api/auth/setup"})
MIN_PASSWORD_CHARS = 10
MAX_FIELD_CHARS = 256
MAX_PASSWORD_BYTES = 72
SETUP_CODE_BYTES = 12
PUBLIC_PREFIXES = ("/assets/", "/vendor/fonts/")
APP_KEY_PREFIX = "/v1/"
HOOK_PREFIX = "/hooks/"
HOOK_NEEDS = frozenset({permissions.ANYONE})
APP_KEY_PATHS = frozenset({"/v1/models", "/v1/chat/completions"})
ROLES = permissions.BUILT_IN_ROLES
SIGNS_IN_MARK = "+active"
ROLE_REFUSAL = "your account's role does not allow that"
RETIRED_USER_FIELD = "password_changed"
RETIRED_SESSION_FIELD = "passkey_id"
LOGIN_FILES_BUSY = "starfire is busy with its login files - try again in a minute"
UNUSED_HASH = bcrypt.hashpw(b"starfire-timing-equaliser", bcrypt.gensalt()).decode()


class AccountError(ValueError):
    pass


class SetupCode:

    def __init__(self, needs_setup):
        self._needs_setup = needs_setup
        self._code: str | None = None
        self._lock = threading.Lock()

    def current(self) -> str | None:
        with self._lock:
            if self._code is None and self._needs_setup():
                self._code = secrets.token_urlsafe(SETUP_CODE_BYTES)
                logger.warning("no account yet: open %s and enter the setup code %s to make the admin account "
                               "(everything else stays locked until then; a restart makes a new code)",
                               SETUP_PAGE, self._code)
            return self._code

    def matches(self, given: str) -> bool:
        expected = self.current()
        if expected is None or not isinstance(given, str):
            return False
        return hmac.compare_digest(given.strip().encode(), expected.encode())

    def spend(self) -> None:
        with self._lock:
            self._code = None


def check_new_password(password: str, confirm: str) -> None:
    if len(password) < MIN_PASSWORD_CHARS:
        raise AccountError(f"use at least {MIN_PASSWORD_CHARS} characters")
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        raise AccountError(f"that password is too long: use at most {MAX_PASSWORD_BYTES} bytes "
                           "(fewer characters if it has accents or emoji)")
    if password != confirm:
        raise AccountError("the two passwords don't match")


def bcrypt_input(password: str) -> bytes:
    return password.encode()[:MAX_PASSWORD_BYTES]


def hash_password(password: str) -> str:
    return bcrypt.hashpw(bcrypt_input(password), bcrypt.gensalt()).decode()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
admin_only_addon_prefixes = permissions.full_admin_prefixes


def is_admin_only(method: str, path: str) -> bool:
    return not permissions.allows(permissions.EVERYONE, method, path)


@dataclass
class User:
    id: str
    email: str
    name: str
    role: str
    password_hash: str
    disabled: bool = False
    created: str = ""

    def public(self) -> dict:
        return {"id": self.id, "email": self.email, "name": self.name, "role": self.role,
                "disabled": self.disabled, "created": self.created}


def _read_json(path: str, expected_type: type):
    if not os.path.exists(path):
        return expected_type()
    return json_kept_in_place(path, expected_type)


def _account_for_file(user: User) -> dict:
    stored = asdict(user)
    if user.role not in ROLES and not user.disabled:
        stored["role"] = f"{user.role}{SIGNS_IN_MARK}"
    if user.role not in ROLES:
        stored["disabled"] = True
    return stored


def _account_from_file(item: dict) -> User:
    user = User(**with_whole_texts(item))
    if isinstance(user.role, str) and user.role.endswith(SIGNS_IN_MARK):
        user.role = user.role.removesuffix(SIGNS_IN_MARK)
        user.disabled = False
    return user


def _without_field(row: dict, field: str) -> dict:
    return {name: value for name, value in row.items() if name != field}


def _deletable_among(users: list[User], user_id: str) -> User | None:
    target = next((u for u in users if u.id == user_id), None)
    if target and not any(u.role == "admin" and not u.disabled for u in users if u.id != user_id):
        raise AccountError("there must always be at least one active admin")
    return target


def _require_readable_address(email: str) -> None:
    require_writable(email)
    if holds_unseen(email):
        raise AccountError(UNSEEN_IN_NAME)


def _require_readable_name(name: str) -> None:
    require_writable(name)
    if holds_unseen(name):
        raise AccountError(JOINED_EMOJI_IN_NAME if holds_only_emoji_joins(name) else UNSEEN_IN_NAME)


def normalise_email(email: str) -> str:
    return email.strip().lower()


class UserStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "users.json")
        self.setup_marker = os.path.join(data_dir, ".setup-done")
        self._lock = ProcessLock(self.path)

    def mark_set_up(self) -> None:
        if not os.path.exists(self.setup_marker):
            with open(self.setup_marker, "w", encoding="utf-8") as marker:
                marker.write(_now_iso())
            os.chmod(self.setup_marker, 0o600)

    def was_set_up(self) -> bool:
        return os.path.exists(self.setup_marker)

    def list(self) -> list[User]:
        return [_account_from_file(_without_field(item, RETIRED_USER_FIELD)) for item in _read_json(self.path, list)]

    def drop_retired_field(self) -> None:
        if any(RETIRED_USER_FIELD in item for item in _read_json(self.path, list)):
            with self._lock:
                self._write(self.list())

    def has_users(self) -> bool:
        return bool(self.list())

    def find_by_email(self, email: str) -> User | None:
        wanted = normalise_email(email)
        return next((u for u in self.list() if u.email == wanted), None)

    def find_by_id(self, user_id: str) -> User | None:
        return next((u for u in self.list() if u.id == user_id), None)

    def verify(self, email: str, password: str) -> User | None:
        user = self.find_by_email(email)
        stored_hash = user.password_hash if user else UNUSED_HASH
        matches = bcrypt.checkpw(bcrypt_input(password), stored_hash.encode())
        return user if user and matches and not user.disabled else None

    def is_unchanged(self, user: User) -> bool:
        stored = self.find_by_id(user.id)
        return stored is not None and not stored.disabled and stored.password_hash == user.password_hash

    def first_admin(self) -> User | None:
        admins = [u for u in self.list() if u.role == "admin"]
        return admins[0] if admins else None

    def admin_count(self) -> int:
        return sum(1 for u in self.list() if u.role == "admin" and not u.disabled)

    def _write(self, users: list[User]) -> None:
        stored = [_account_for_file(u) for u in users]
        require_writable(stored)
        atomic_write_json(self.path, stored)
        os.chmod(self.path, 0o600)

    def _require_known_role(self, role: str) -> None:
        problem = access.role_problem(role)
        if problem:
            raise AccountError(problem)

    def create(self, email: str, name: str, password: str, role: str = "user") -> User:
        email = normalise_email(email)
        if "@" not in email or "." not in email.split("@")[-1] or len(email) > MAX_FIELD_CHARS:
            raise AccountError("enter a valid email address")
        if len(name) > MAX_FIELD_CHARS:
            raise AccountError("that name is too long")
        self._require_known_role(role)
        check_new_password(password, password)
        _require_readable_address(email)
        _require_readable_name(name.strip())
        with self._lock:
            users = self.list()
            if any(u.email == email for u in users):
                raise AccountError("an account with that email already exists")
            user = User(id=uuid.uuid4().hex, email=email, name=name.strip() or email, role=role,
                        password_hash=hash_password(password), created=_now_iso())
            users.append(user)
            self._write(users)
        return user

    def update(self, user_id: str, name: str | None = None, role: str | None = None,
               disabled: bool | None = None) -> User:
        if role is not None:
            self._require_known_role(role)
        if name is not None and len(name) > MAX_FIELD_CHARS:
            raise AccountError("that name is too long")
        if name is not None:
            _require_readable_name(name.strip())
        with self._lock:
            users = self.list()
            target = next((u for u in users if u.id == user_id), None)
            if not target:
                raise AccountError("no such account")
            if name is not None:
                if not name.strip():
                    _require_readable_address(target.email)
                target.name = name.strip() or target.email
            if role is not None:
                target.role = role
            if disabled is not None:
                target.disabled = disabled
            others_admin = any(u.role == "admin" and not u.disabled for u in users if u.id != user_id)
            if (target.role != "admin" or target.disabled) and not others_admin:
                raise AccountError("there must always be at least one active admin")
            self._write(users)
        return target

    def deletable(self, user_id: str) -> User | None:
        with self._lock:
            return _deletable_among(self.list(), user_id)

    def delete(self, user_id: str) -> bool:
        with self._lock:
            users = self.list()
            if _deletable_among(users, user_id) is None:
                return False
            self._write([u for u in users if u.id != user_id])
        return True

    def discard(self, user_id: str) -> None:
        with self._lock:
            users = self.list()
            self._write([u for u in users if u.id != user_id])

    def create_first(self, email: str, name: str, password: str, confirm: str) -> User:
        email = normalise_email(email)
        if "@" not in email or "." not in email.split("@")[-1] or len(email) > MAX_FIELD_CHARS:
            raise AccountError("enter a valid email address")
        if len(name) > MAX_FIELD_CHARS:
            raise AccountError("that name is too long")
        check_new_password(password, confirm)
        _require_readable_address(email)
        _require_readable_name(name.strip())
        with self._lock:
            if self.list():
                raise AccountError("an account already exists - log in instead")
            user = User(id=uuid.uuid4().hex, email=email, name=name.strip() or email, role="admin",
                        password_hash=hash_password(password), created=_now_iso())
            self._write([user])
            self.mark_set_up()
        return user

    def check_password_change(self, user_id: str, current: str, password: str, confirm: str) -> User:
        user = self.find_by_id(user_id)
        verified = self.verify(user.email, current[:MAX_FIELD_CHARS]) if user else None
        if not verified:
            raise AccountError(WRONG_CURRENT_PASSWORD)
        check_new_password(password, confirm)
        return verified

    def replace_password(self, verified: User, password: str) -> User:
        with self._lock:
            users = self.list()
            stored = next((u for u in users if u.id == verified.id), None)
            if stored is None or stored.password_hash != verified.password_hash:
                raise AccountError(WRONG_CURRENT_PASSWORD)
            stored.password_hash = hash_password(password)
            self._write(users)
        return stored

    def set_password(self, user_id: str, password: str, confirm: str) -> None:
        check_new_password(password, confirm)
        with self._lock:
            users = self.list()
            if not any(u.id == user_id for u in users):
                raise AccountError("no such account")
            for stored in users:
                if stored.id == user_id:
                    stored.password_hash = hash_password(password)
            self._write(users)

    def upsert(self, email: str, name: str, role: str, password_hash: str) -> User:
        if role not in ROLES:
            raise ValueError(f"role must be one of {', '.join(ROLES)}, not {role!r}")
        if not password_hash.startswith(("$2a$", "$2b$", "$2y$")):
            raise ValueError("password hash is not a bcrypt hash")
        email = normalise_email(email)
        if "@" not in email:
            raise ValueError(f"{email!r} is not an email address")
        with self._lock:
            users = self.list()
            existing = next((u for u in users if u.email == email), None)
            if existing is None:
                _require_readable_address(email)
            require_writable(name)
            user = User(id=existing.id if existing else uuid.uuid4().hex, email=email,
                        name=without_unseen(name).strip() or email, role=role, password_hash=password_hash,
                        disabled=bool(existing and existing.disabled))
            users = [u for u in users if u.email != email] + [user]
            self._write(users)
        return user


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


DEFAULT_PORT_SUFFIXES = (":80", ":443")


def normalise_host(host: str) -> str:
    host = host.strip().lower()
    for suffix in DEFAULT_PORT_SUFFIXES:
        if host.endswith(suffix):
            return host[: -len(suffix)]
    return host


def request_host(request: Request) -> str:
    return normalise_host(request.headers.get("host", ""))


class SessionStore:

    def __init__(self, data_dir: str, identity_check_hosts=()):
        self.path = os.path.join(data_dir, "sessions.json")
        self.identity_check_hosts = frozenset(normalise_host(host) for host in identity_check_hosts)
        self._lock = ProcessLock(self.path)

    def _stored(self) -> dict:
        return {digest: _without_field(s, RETIRED_SESSION_FIELD) for digest, s in _read_json(self.path, dict).items()}

    def _live(self, sessions: dict, now: float) -> dict:
        return {digest: s for digest, s in sessions.items() if s.get("expires", 0) > now}

    def create(self, user_id: str, host: str = "", token: str = "") -> str:
        token = token or new_session_token()
        now = time.time()
        hosts = [normalise_host(host)] if host.strip() else []
        with self._lock:
            sessions = self._live(self._stored(), now)
            sessions[_token_digest(token)] = {"user_id": user_id, "expires": now + SESSION_LIFETIME_SECONDS,
                                              "hosts": hosts, "created": now}
            atomic_write_json(self.path, sessions)
            os.chmod(self.path, 0o600)
        return token

    def user_id_for(self, token: str, host: str | None = None) -> str | None:
        if not token:
            return None
        session = _read_json(self.path, dict).get(_token_digest(token))
        if not session or session.get("expires", 0) <= time.time():
            return None
        if host is not None and normalise_host(host) not in session.get("hosts", []):
            return None
        return session.get("user_id")

    def issued_before(self, token: str, moment: float) -> bool:
        session = _read_json(self.path, dict).get(_token_digest(token)) if token else None
        if not session:
            return False
        created = session.get("created", session.get("expires", 0) - SESSION_LIFETIME_SECONDS)
        return created < moment

    def revoke(self, token: str) -> None:
        with self._lock:
            sessions = self._stored()
            if sessions.pop(_token_digest(token), None) is not None:
                atomic_write_json(self.path, sessions)
                os.chmod(self.path, 0o600)

    def revoke_all_for(self, user_id: str, except_token: str = "") -> None:
        kept = _token_digest(except_token)
        with self._lock:
            sessions = self._stored()
            atomic_write_json(self.path, {d: s for d, s in sessions.items() if s.get("user_id") != user_id or d == kept})
            os.chmod(self.path, 0o600)

    def revoke_all_after(self, user_id: str, change):
        with self._lock:
            result = change()
            sessions = self._stored()
            atomic_write_json(self.path, {d: s for d, s in sessions.items() if s.get("user_id") != user_id})
            os.chmod(self.path, 0o600)
        return result


class LoginLimiter:

    def __init__(self, max_failures: int = MAX_FAILED_LOGINS, lockout_seconds: int = LOCKOUT_SECONDS,
                 max_keys: int = MAX_LIMITER_KEYS):
        self.max_failures = max_failures
        self.lockout_seconds = lockout_seconds
        self.max_keys = max_keys
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        return [t for t in self._failures.get(key, []) if now - t < self.lockout_seconds]

    def seconds_locked(self, key: str) -> int:
        now = time.time()
        with self._lock:
            recent = self._recent(key, now)
            if len(recent) < self.max_failures:
                return 0
            return int(self.lockout_seconds - (now - recent[0])) + 1

    def record_failure(self, key: str) -> None:
        now = time.time()
        with self._lock:
            recent = self._recent(key, now) + [now]
            self._forget_expired(now)
            self._make_room_for(key)
            self._failures[key] = recent

    def _forget_expired(self, now: float) -> None:
        self._failures = {key: times for key, times in self._failures.items()
                          if times and now - times[-1] < self.lockout_seconds}

    def _make_room_for(self, key: str) -> None:
        self._failures.pop(key, None)
        while len(self._failures) >= self.max_keys:
            stalest = min(self._failures, key=lambda tracked: self._failures[tracked][-1])
            del self._failures[stalest]

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)

    def take_attempt(self, key: str) -> int:
        now = time.time()
        with self._lock:
            recent = self._recent(key, now)
            if len(recent) >= self.max_failures:
                return int(self.lockout_seconds - (now - recent[0])) + 1
            self._forget_expired(now)
            self._make_room_for(key)
            self._failures[key] = recent + [now]
            return 0


class KnownAddresses:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "login_addresses.json")
        self._lock = threading.Lock()

    def remember(self, email: str, address: str) -> None:
        now = time.time()
        with self._lock:
            known = _read_json(self.path, dict)
            recent = {seen_from: seen_at for seen_from, seen_at in known.get(email, {}).items()
                      if now - seen_at < KNOWN_ADDRESS_SECONDS}
            recent[address] = now
            newest_first = sorted(recent.items(), key=lambda item: item[1], reverse=True)
            known[email] = dict(newest_first[:MAX_KNOWN_ADDRESSES])
            atomic_write_json(self.path, known)
            os.chmod(self.path, 0o600)

    def forget(self, email: str) -> None:
        with self._lock:
            known = _read_json(self.path, dict)
            if known.pop(email, None) is None:
                return
            atomic_write_json(self.path, known)
            os.chmod(self.path, 0o600)

    def is_known(self, email: str, address: str) -> bool:
        seen_at = _read_json(self.path, dict).get(email, {}).get(address)
        return seen_at is not None and time.time() - seen_at < KNOWN_ADDRESS_SECONDS


def parse_networks(text: str) -> tuple:
    networks = []
    for item in text.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError as error:
            raise ValueError(f"TRUSTED_PROXIES must list addresses or networks, not {item!r}") from error
    return tuple(networks)


LOOPBACK_PROXIES = parse_networks("127.0.0.1,::1")
REAL_ADDRESS_HEADER = "cf-connecting-ip"


def _parsed_address(text: str):
    try:
        return ipaddress.ip_address(text.strip())
    except ValueError:
        return None


def _is_trusted(address, trusted: tuple) -> bool:
    return address is not None and any(address in network for network in trusted)


def client_address(request: Request, trusted: tuple = LOOPBACK_PROXIES,
                   real_address_header: str = REAL_ADDRESS_HEADER) -> str:
    peer = request.client.host if request.client else ""
    hop = _parsed_address(peer)
    if not _is_trusted(hop, trusted):
        return peer
    nearest = str(hop)
    forwarded = [entry for entry in request.headers.get("x-forwarded-for", "").split(",") if entry.strip()]
    for entry in reversed(forwarded):
        hop = _parsed_address(entry)
        if hop is None:
            return nearest
        nearest = str(hop)
        if not _is_trusted(hop, trusted):
            return nearest
    real = _parsed_address(request.headers.get(real_address_header, ""))
    return str(real) if real is not None else nearest


DOT_SEGMENTS = frozenset({".", ".."})


def has_dot_segment(path: str) -> bool:
    return any(segment in DOT_SEGMENTS for segment in path.split("/"))


def is_public(path: str) -> bool:
    if has_dot_segment(path):
        return False
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


IDENTITY_CHECK_PATH = "/api/auth/me"


def _is_local_identity_check(request: Request, sessions: SessionStore) -> bool:
    return (request.method in READ_METHODS and request.url.path == IDENTITY_CHECK_PATH
            and request_host(request) in sessions.identity_check_hosts)


def session_token(request: Request) -> str:
    return request.cookies.get(SESSION_COOKIE) or request.cookies.get(LEGACY_SESSION_COOKIE, "")


def holds_only_legacy_cookie(request: Request) -> bool:
    return (SESSION_COOKIE != LEGACY_SESSION_COOKIE and SESSION_COOKIE not in request.cookies
            and LEGACY_SESSION_COOKIE in request.cookies)


def accepted_session_token(request: Request, sessions: SessionStore) -> str:
    if not holds_only_legacy_cookie(request):
        return request.cookies.get(SESSION_COOKIE, "")
    legacy = request.cookies.get(LEGACY_SESSION_COOKIE, "")
    return legacy if sessions.issued_before(legacy, LEGACY_COOKIE_ISSUED_UNTIL) else ""


def all_session_tokens(request: Request) -> list[str]:
    return [token for token in (request.cookies.get(SESSION_COOKIE), request.cookies.get(LEGACY_SESSION_COOKIE))
            if token]


def sets_session_cookie(response) -> bool:
    return any(header.startswith(SESSION_COOKIE + "=") for header in response.headers.getlist("set-cookie"))


def set_session_cookie(response, token: str) -> None:
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_LIFETIME_SECONDS,
                        httponly=True, secure=config.cookie_secure, samesite="lax", path="/")
    forget_legacy_cookie(response)


def forget_legacy_cookie(response) -> None:
    if SESSION_COOKIE != LEGACY_SESSION_COOKIE:
        response.delete_cookie(LEGACY_SESSION_COOKIE, path="/")


def current_user(request: Request, users: UserStore, sessions: SessionStore) -> User | None:
    token = accepted_session_token(request, sessions)
    any_host = None if _is_local_identity_check(request, sessions) else request_host(request)
    user_id = sessions.user_id_for(token, any_host)
    user = users.find_by_id(user_id) if user_id else None
    return user if user and not user.disabled else None


def login_redirect(request: Request) -> str:
    path = request.url.path
    if request.method not in READ_METHODS or path in HOME_PATHS:
        return LOGIN_PAGE
    wanted = path + (f"?{request.url.query}" if request.url.query else "")
    return f"{LOGIN_PAGE}?next={quote(wanted, safe='')}"


MISSING_ACCOUNTS_DETAIL = ("the accounts file data/users.json is missing although setup was done - restore it "
                           "from a backup, or delete data/.setup-done to set up again")


STATIC_MOUNT = "static"
FRAMEWORK_PAGES = frozenset({"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"})
POLICY_VIOLATION = 1008
OPEN_WITHOUT_LOGIN = (None, frozenset({permissions.ANYONE}))


class WebSocketsRefused:

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "websocket":
            await WebSocketClose(POLICY_VIOLATION, "starfire has no websockets")(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _is_a_page(route) -> bool:
    is_static_files = isinstance(route, Mount) and route.path == "" and route.name == STATIC_MOUNT
    return is_static_files or getattr(route, "path", None) in FRAMEWORK_PAGES


def reaches_an_unlisted_route(request: Request) -> bool:
    if permissions.needs_of(request.method, request.url.path) is not None:
        return False
    answering = next((route for route in request.app.routes if route.matches(dict(request.scope))[0] == Match.FULL), None)
    return answering is not None and not _is_a_page(answering)


def refuse_unlisted_routes(app: FastAPI) -> None:
    @app.middleware("http")
    async def require_an_entry(request: Request, call_next):
        if not request.url.path.startswith("/api/") and reaches_an_unlisted_route(request):
            return not_found()
        return await call_next(request)


def not_found() -> JSONResponse:
    return JSONResponse({"detail": "Not Found"}, status_code=404)


def role_refusal(user: User, held: frozenset[str], method: str, path: str) -> JSONResponse:
    if permissions.needs_of(method, path) is None and not permissions.is_under_a_closed_route(held, method, path):
        return not_found()
    detail = "only an admin can do that" if user.role in ROLES else ROLE_REFUSAL
    return JSONResponse({"detail": detail}, status_code=403)


def install(app: FastAPI, users: UserStore, sessions: SessionStore, answer_for_key=None) -> None:
    if users.has_users():
        users.mark_set_up()
        users.drop_retired_field()
    app.add_middleware(WebSocketsRefused)

    @app.exception_handler(StoreBusy)
    async def say_login_files_are_busy(_request: Request, error: StoreBusy):
        logger.error("a request gave up waiting for a login file: %s", error)
        return JSONResponse({"detail": LOGIN_FILES_BUSY}, status_code=503)

    @app.exception_handler(MarksUnreadable)
    async def say_why_nothing_of_the_chat_leaves(_request: Request, error: MarksUnreadable):
        return JSONResponse({"detail": str(error)}, status_code=503)

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        path = request.url.path
        needs = permissions.needs_of(request.method, path)
        opens_without_login = is_public(path) and needs in OPEN_WITHOUT_LOGIN
        if not users.has_users():
            if users.was_set_up():
                return JSONResponse({"detail": MISSING_ACCOUNTS_DETAIL}, status_code=503)
            if path in SETUP_PATHS or (opens_without_login and path != LOGIN_PAGE):
                return await call_next(request)
            if path.startswith("/api/"):
                return JSONResponse({"detail": "set up an account first", "setup": True}, status_code=401)
            return RedirectResponse(SETUP_PAGE, status_code=303)
        if path in SETUP_PATHS:
            if path.startswith("/api/"):
                return JSONResponse({"detail": "an account already exists - log in instead"}, status_code=409)
            return RedirectResponse(LOGIN_PAGE, status_code=303)
        if path.startswith(APP_KEY_PREFIX):
            if path in APP_KEY_PATHS:
                return await call_next(request)
            return JSONResponse({"error": {"message": "starfire offers GET /v1/models and POST /v1/chat/completions",
                                           "type": "not_found", "code": "not_found"}}, status_code=404)
        if opens_without_login:
            return await call_next(request)
        if path.startswith(HOOK_PREFIX) and needs == HOOK_NEEDS and not has_dot_segment(path):
            return await call_next(request)
        if answer_for_key is not None and path.startswith("/api/"):
            answer = await answer_for_key(request, call_next)
            if answer is not None:
                return answer
        user = current_user(request, users, sessions)
        if user:
            held = access.held_by(user)
            has_an_entry = path.startswith("/api/") or needs is not None
            if has_an_entry and not permissions.allows(held, request.method, path):
                return role_refusal(user, held, request.method, path)
            request.state.user = user
            token = user_data.current_user_id.set(user.id)
            try:
                response = await call_next(request)
            finally:
                user_data.current_user_id.reset(token)
            if holds_only_legacy_cookie(request) and not sets_session_cookie(response):
                set_session_cookie(response, accepted_session_token(request, sessions))
            return response
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "not logged in"}, status_code=401)
        return RedirectResponse(login_redirect(request), status_code=303)
