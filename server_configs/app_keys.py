from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone

import permissions
from atomic_io import atomic_write_json, holds_file_lock, json_from_store, lock_for, set_aside_unreadable
from writable_text import holds_lone_surrogate, with_whole_name

logger = logging.getLogger(__name__)

KEYS_FILE = "app_keys.json"
KEY_PREFIX = "sf_"
KEY_RANDOM_BYTES = 32
KEY_SHAPE = re.compile(r"^sf_[A-Za-z0-9_-]{43,64}$")
MAX_KEY_NAME_CHARS = 80
MAX_KEY_GRANTS = 100
EVERY_MODEL = "*"
MAX_ENDPOINT_ID_CHARS = 64
MAX_MODEL_NAME_CHARS = 200
MAX_DAILY_REPLIES = 1_000_000
MAX_EXPIRY_DAYS = 3650
DAY_SECONDS = 24 * 3600
PRIVATE_FILE_MODE = 0o600
MARK_USED_EVERY_SECONDS = 60
NARROWED_MARK = "areas:"
AREA_SEPARATOR = ","
DIGEST_SEPARATOR = ":"


class AppKeyError(ValueError):
    pass


@dataclass
class AppKey:
    id: str
    name: str
    user_id: str
    digest: str
    grants: list[dict] = field(default_factory=list)
    allow_own_tools: bool = False
    daily_limit: int | None = None
    expires: float | None = None
    created: float = 0.0
    last_used: float | None = None
    used_day: str = ""
    used_today: int = 0
    shown_start: str = ""
    scopes: list[str] | None = None

    def is_expired(self, now: float) -> bool:
        return self.expires is not None and now >= self.expires

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "user_id": self.user_id, "grants": self.grants,
                "allow_own_tools": self.allow_own_tools,
                "daily_limit": self.daily_limit, "expires": self.expires, "created": self.created,
                "last_used": self.last_used, "shown_start": self.shown_start}


@dataclass(frozen=True)
class DailyLimitReached:
    limit: int
    retry_after_seconds: int


def key_digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def make_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(KEY_RANDOM_BYTES)


def looks_like_key(text: str) -> bool:
    return isinstance(text, str) and bool(KEY_SHAPE.fullmatch(text))


def utc_day(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).date().isoformat()


def seconds_to_next_utc_day(moment: float) -> int:
    day_start = datetime.fromisoformat(utc_day(moment)).replace(tzinfo=timezone.utc).timestamp()
    return max(1, int(day_start + DAY_SECONDS - moment))


def cleaned_name(name: str) -> str:
    kept = (name or "").strip()
    if not kept or len(kept) > MAX_KEY_NAME_CHARS:
        raise AppKeyError(f"give the key a name of 1 to {MAX_KEY_NAME_CHARS} characters")
    return kept


def _is_grant_name(name, limit: int) -> bool:
    return isinstance(name, str) and 0 < len(name) <= limit and name == name.strip()


def _is_grant(grant) -> bool:
    return (isinstance(grant, dict) and set(grant) == {"endpoint_id", "model"}
            and _is_grant_name(grant["endpoint_id"], MAX_ENDPOINT_ID_CHARS)
            and _is_grant_name(grant["model"], MAX_MODEL_NAME_CHARS))


def cleaned_grants(grants) -> list[dict]:
    if not isinstance(grants, list) or not all(_is_grant(grant) for grant in grants):
        raise AppKeyError("grants must be a list of {endpoint_id, model} pairs without spaces around the names, "
                          "model \"*\" for every model of that connection")
    kept = list({(g["endpoint_id"], g["model"]): None for g in grants})
    if not kept:
        raise AppKeyError("pick at least one model or connection")
    if len(kept) > MAX_KEY_GRANTS:
        raise AppKeyError(f"at most {MAX_KEY_GRANTS} models and connections per key")
    return [{"endpoint_id": endpoint_id, "model": model} for endpoint_id, model in kept]


def cleaned_scopes(scopes) -> list[str] | None:
    if scopes is None:
        return None
    if not isinstance(scopes, list) or not all(isinstance(name, str) for name in scopes) or not scopes:
        raise AppKeyError("pick at least one area for the key")
    unknown = sorted(set(scopes) - permissions.EVERYTHING)
    if unknown:
        raise AppKeyError(f"there is no area called {', '.join(unknown)}")
    reserved = set(scopes) - permissions.FOR_KEYS
    if reserved:
        raise AppKeyError(f"a key can never hold: {permissions.labels(reserved)}")
    return sorted(set(scopes))


def grants_for_scopes(grants, scopes: list[str] | None) -> list[dict]:
    if scopes is None or permissions.MODELS_API in scopes:
        return cleaned_grants(grants)
    if grants:
        raise AppKeyError("models can only be picked for a key that may use models")
    return []


def cleaned_daily_limit(limit) -> int | None:
    if limit is None:
        return None
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_DAILY_REPLIES:
        raise AppKeyError(f"the daily reply limit must be a whole number from 1 to {MAX_DAILY_REPLIES}, or empty")
    return limit


def expiry_after(days, now: float) -> float | None:
    if days is None:
        return None
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_EXPIRY_DAYS:
        raise AppKeyError(f"expiry must be a whole number of days from 1 to {MAX_EXPIRY_DAYS}, or empty")
    return now + days * DAY_SECONDS


KNOWN_FIELDS = frozenset(stored.name for stored in fields(AppKey))


def _key_for_file(key: AppKey) -> dict:
    stored = asdict(key)
    scopes = stored.pop("scopes")
    if scopes is not None:
        listed = scopes if isinstance(scopes, list) else []
        names = [name for name in listed if isinstance(name, str) and AREA_SEPARATOR not in name]
        stored["digest"] = f"{NARROWED_MARK}{AREA_SEPARATOR.join(names)}{DIGEST_SEPARATOR}{key.digest}"
    return stored


def _with_areas_from_digest(key: AppKey) -> AppKey:
    if isinstance(key.digest, str) and key.digest.startswith(NARROWED_MARK):
        names, _, key.digest = key.digest.removeprefix(NARROWED_MARK).rpartition(DIGEST_SEPARATOR)
        key.scopes = [name for name in names.split(AREA_SEPARATOR) if name]
    return key


def _stored_key(item) -> AppKey | None:
    if not isinstance(item, dict):
        return None
    try:
        known = {name: value for name, value in item.items() if name in KNOWN_FIELDS}
        if holds_lone_surrogate(with_whole_name(known)):
            return None
        return _with_areas_from_digest(AppKey(**with_whole_name(known)))
    except TypeError:
        return None


def key_grants(key: AppKey, endpoint_id: str, model: str) -> bool:
    return any(grant["endpoint_id"] == endpoint_id and grant["model"] in (EVERY_MODEL, model) for grant in key.grants)


@dataclass
class AppKeyStore:
    data_dir: str
    clock: object = field(default=time.time)

    @property
    def path(self) -> str:
        return os.path.join(self.data_dir, KEYS_FILE)

    def _set_aside(self, reason: str) -> None:
        with lock_for(self.path):
            if not os.path.exists(self.path):
                return
            aside = set_aside_unreadable(self.path)
        logger.error("app keys file %s could not be read because %s; moved it to %s and starting with no keys",
                     self.path, reason, aside)

    def _load(self) -> list[AppKey]:
        if not os.path.exists(self.path):
            return []
        try:
            raw = json_from_store(self.path)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            self._set_aside(f"it is not valid JSON ({error})")
            return []
        if not isinstance(raw, list):
            self._set_aside(f"it holds a {type(raw).__name__}, not a list")
            return []
        keys = [key for key in (_stored_key(item) for item in raw) if key is not None]
        if len(keys) != len(raw):
            logger.warning("app keys file %s: skipped %d unreadable entries", self.path, len(raw) - len(keys))
        return keys

    def _save(self, keys: list[AppKey]) -> None:
        atomic_write_json(self.path, [_key_for_file(key) for key in keys])
        os.chmod(self.path, PRIVATE_FILE_MODE)

    def list(self) -> list[AppKey]:
        return self._load()

    @holds_file_lock()
    def create(self, name: str, user_id: str, grants, daily_limit=None, expires_in_days=None,
               allow_own_tools: bool = False, scopes=None) -> tuple[AppKey, str]:
        now = self.clock()
        scopes = cleaned_scopes(scopes)
        secret = make_key()
        key = AppKey(id=uuid.uuid4().hex[:12], name=cleaned_name(name), user_id=user_id, digest=key_digest(secret),
                     grants=grants_for_scopes(grants, scopes), allow_own_tools=allow_own_tools is True,
                     daily_limit=cleaned_daily_limit(daily_limit),
                     expires=expiry_after(expires_in_days, now), created=now,
                     shown_start=secret[:len(KEY_PREFIX) + 4], scopes=scopes)
        keys = self._load()
        keys.append(key)
        self._save(keys)
        return key, secret

    @holds_file_lock()
    def change(self, key_id: str, name: str | None, scopes) -> AppKey | None:
        keys = self._load()
        key = next((key for key in keys if key.id == key_id), None)
        if key is None:
            return None
        if name is not None:
            key.name = cleaned_name(name)
        if scopes is not None:
            key.scopes = cleaned_scopes(scopes)
            if permissions.MODELS_API in key.scopes and not key.grants:
                raise AppKeyError("this key was made without any models; make a new key to use models")
        self._save(keys)
        return key

    @holds_file_lock()
    def revoke(self, key_id: str) -> AppKey | None:
        keys = self._load()
        gone = next((key for key in keys if key.id == key_id), None)
        if gone is None:
            return None
        self._save([key for key in keys if key.id != key_id])
        return gone

    @holds_file_lock()
    def revoke_all_for(self, user_id: str) -> int:
        keys = self._load()
        kept = [key for key in keys if key.user_id != user_id]
        if len(kept) != len(keys):
            self._save(kept)
        return len(keys) - len(kept)

    def find(self, secret: str) -> AppKey | None:
        if not looks_like_key(secret):
            return None
        wanted = key_digest(secret)
        now = self.clock()
        found = next((key for key in self._load() if secrets.compare_digest(key.digest, wanted)), None)
        if found is None or found.is_expired(now):
            return None
        return found

    def get_live(self, key_id: str) -> AppKey | None:
        now = self.clock()
        return next((key for key in self._load() if key.id == key_id and not key.is_expired(now)), None)

    @holds_file_lock()
    def mark_used(self, key_id: str) -> None:
        now = self.clock()
        keys = self._load()
        key = next((key for key in keys if key.id == key_id), None)
        if key is None or now - (key.last_used or 0) < MARK_USED_EVERY_SECONDS:
            return
        key.last_used = now
        self._save(keys)

    @holds_file_lock()
    def take_reply(self, key_id: str) -> DailyLimitReached | None:
        now = self.clock()
        keys = self._load()
        key = next((key for key in keys if key.id == key_id), None)
        if key is None or key.is_expired(now):
            raise AppKeyError("that app key was revoked or has expired")
        today = utc_day(now)
        used = key.used_today if key.used_day == today else 0
        if key.daily_limit is not None and used >= key.daily_limit:
            return DailyLimitReached(key.daily_limit, seconds_to_next_utc_day(now))
        key.used_day, key.used_today, key.last_used = today, used + 1, now
        self._save(keys)
        return None

    @holds_file_lock()
    def give_back_reply(self, key_id: str) -> None:
        keys = self._load()
        key = next((key for key in keys if key.id == key_id), None)
        if key is None or key.used_today <= 0:
            return
        key.used_today -= 1
        self._save(keys)
