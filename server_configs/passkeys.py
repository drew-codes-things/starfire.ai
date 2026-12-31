from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from atomic_io import ProcessLock, atomic_write_json, holds_file_lock, json_kept_in_place
from auth import SESSION_LIFETIME_SECONDS
from passkey_codec import (COORDINATE_BYTES, PasskeyError, check_signature, decode_cbor, decode_cbor_prefix,
                           from_base64url, read_public_key, to_base64url)
from writable_text import holds_lone_surrogate, with_whole_name

logger = logging.getLogger(__name__)

PASSKEYS_FILE = "passkeys.json"
PRIVATE_FILE_MODE = 0o600
MAX_PASSKEYS_PER_ACCOUNT = 20
MAX_PASSKEY_NAME_CHARS = 80
CHALLENGE_BYTES = 32
CHALLENGE_SECONDS = 5 * 60
MAX_PENDING_CHALLENGES = 10_000

MAX_CLIENT_DATA_BYTES = 4 * 1024
MAX_ATTESTATION_BYTES = 8 * 1024
MAX_AUTHENTICATOR_DATA_BYTES = 4 * 1024
MAX_SIGNATURE_BYTES = 1024
MAX_CREDENTIAL_ID_BYTES = 1023
MAX_USER_HANDLE_BYTES = 64

REGISTER_TYPE = "webauthn.create"
SIGN_IN_TYPE = "webauthn.get"
USER_PRESENT, USER_VERIFIED, BACKUP_ELIGIBLE, BACKED_UP = 0x01, 0x04, 0x08, 0x10
HAS_CREDENTIAL, HAS_EXTENSIONS = 0x40, 0x80
ADDRESS_HASH_BYTES = 32
FIXED_AUTHENTICATOR_BYTES = 37
MODEL_ID_BYTES = 16
CREDENTIAL_LENGTH_BYTES = 2

LOCAL_HOST = "localhost"
DEFAULT_PORTS = {"https": 443, "http": 80}
HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOST_NAME = re.compile(rf"{HOST_LABEL}(?:\.{HOST_LABEL})*")
OFF_BECAUSE_OF_ADDRESS = ("passkeys are off: they need PUBLIC_BASE_URL to be an https address with a host name "
                          "(or http://localhost)")
EMOJI_JOINER = "\u200d"
ALREADY_KNOWN = "that passkey can't be added; it may already be on your list"


@dataclass(frozen=True)
class PasskeySite:
    origin: str
    host: str


def passkey_site(public_base_url: str, port: int) -> PasskeySite | None:
    try:
        parts = urlsplit(public_base_url.strip() or f"http://{LOCAL_HOST}:{port}")
        host, site_port = parts.hostname or "", parts.port
    except ValueError:
        return None
    is_plain = not (parts.query or parts.fragment or "@" in parts.netloc)
    is_name = bool(HOST_NAME.fullmatch(host)) and not host.rsplit(".", 1)[-1].isdigit()
    is_safe = parts.scheme == "https" or (parts.scheme == "http" and host == LOCAL_HOST)
    if not (is_plain and is_name and is_safe):
        return None
    shown_port = "" if site_port in (None, DEFAULT_PORTS[parts.scheme]) else f":{site_port}"
    return PasskeySite(origin=f"{parts.scheme}://{host}{shown_port}", host=host)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class ExpiringEntries:

    def __init__(self, lifetime_seconds: int, max_entries: int = MAX_PENDING_CHALLENGES, clock=time.monotonic):
        self.lifetime_seconds = lifetime_seconds
        self.max_entries = max_entries
        self.clock = clock
        self._entries: OrderedDict[str, tuple[float, object]] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, key: str, value) -> None:
        now = self.clock()
        with self._lock:
            self._entries.pop(key, None)
            while self._entries and (len(self._entries) >= self.max_entries or self._oldest_expiry() <= now):
                self._entries.popitem(last=False)
            self._entries[key] = (now + self.lifetime_seconds, value)

    def _oldest_expiry(self) -> float:
        return next(iter(self._entries.values()))[0]

    def _live_value(self, found):
        return found[1] if found and found[0] > self.clock() else None

    def get(self, key: str):
        with self._lock:
            return self._live_value(self._entries.get(key))

    def take(self, key: str):
        with self._lock:
            return self._live_value(self._entries.pop(key, None))


@dataclass(frozen=True)
class PendingChallenge:
    ceremony: str
    bound_to: str
    user_id: str = ""


class ChallengeStore:

    def __init__(self, clock=time.monotonic):
        self._pending = ExpiringEntries(CHALLENGE_SECONDS, clock=clock)

    def issue(self, ceremony: str, bound_to: str, user_id: str = "") -> str:
        challenge = to_base64url(secrets.token_bytes(CHALLENGE_BYTES))
        self._pending.put(digest(challenge), PendingChallenge(ceremony, digest(bound_to), user_id))
        return challenge

    def spend(self, challenge: str, ceremony: str, bound_to: str, user_id: str = "") -> None:
        pending = self._pending.take(digest(challenge))
        if pending is None:
            raise PasskeyError("the challenge was already used, has expired or was never made")
        if pending.ceremony != ceremony or pending.user_id != user_id:
            raise PasskeyError("the challenge was made for something else")
        if not hmac.compare_digest(pending.bound_to, digest(bound_to)):
            raise PasskeyError("the challenge was made for another browser")


@dataclass(frozen=True)
class ClientData:
    raw: bytes
    type: str
    challenge: str
    origin: str
    is_framed: bool


def read_client_data(encoded: str) -> ClientData:
    raw = from_base64url(encoded, MAX_CLIENT_DATA_BYTES)
    try:
        fields = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as error:
        raise PasskeyError("the browser's part of the answer is not JSON") from error
    if not isinstance(fields, dict):
        raise PasskeyError("the browser's part of the answer is not an object")
    named = [fields.get(name) for name in ("type", "challenge", "origin")]
    if not all(isinstance(value, str) for value in named):
        raise PasskeyError("the browser's part of the answer misses a field")
    from_base64url(named[1], CHALLENGE_BYTES)
    is_framed = fields.get("crossOrigin", False) is not False or "topOrigin" in fields
    return ClientData(raw, *named, is_framed)


def check_client_data(client: ClientData, ceremony: str, site: PasskeySite) -> None:
    if client.type != ceremony:
        raise PasskeyError("the answer is for another kind of request")
    if client.origin != site.origin or client.is_framed:
        raise PasskeyError("the answer was made on another site")


@dataclass(frozen=True)
class NewCredential:
    credential_id: bytes
    public_key: bytes


@dataclass(frozen=True)
class AuthenticatorData:
    raw: bytes
    address_hash: bytes
    flags: int
    sign_count: int
    credential: NewCredential | None


def _read_new_credential(rest: bytes) -> tuple[NewCredential, bytes]:
    length_end = MODEL_ID_BYTES + CREDENTIAL_LENGTH_BYTES
    length = int.from_bytes(rest[MODEL_ID_BYTES:length_end], "big")
    credential_id, rest = rest[length_end:length_end + length], rest[length_end + length:]
    if not 0 < length <= MAX_CREDENTIAL_ID_BYTES or len(credential_id) != length:
        raise PasskeyError("the passkey's id has a wrong length")
    key, used = decode_cbor_prefix(rest)
    read_public_key(key)
    return NewCredential(credential_id, rest[:used]), rest[used:]


def read_authenticator_data(raw: bytes) -> AuthenticatorData:
    if len(raw) < FIXED_AUTHENTICATOR_BYTES:
        raise PasskeyError("the device's part of the answer is too short")
    flags, rest, credential = raw[ADDRESS_HASH_BYTES], raw[FIXED_AUTHENTICATOR_BYTES:], None
    if flags & HAS_CREDENTIAL:
        credential, rest = _read_new_credential(rest)
    if flags & HAS_EXTENSIONS:
        extensions, used = decode_cbor_prefix(rest)
        rest = rest[used:]
        if not isinstance(extensions, dict):
            raise PasskeyError("the device's extensions are not a map")
    if rest:
        raise PasskeyError("the device's part of the answer has extra bytes")
    sign_count = int.from_bytes(raw[ADDRESS_HASH_BYTES + 1:FIXED_AUTHENTICATOR_BYTES], "big")
    return AuthenticatorData(raw, raw[:ADDRESS_HASH_BYTES], flags, sign_count, credential)


def check_authenticator_data(data: AuthenticatorData, site: PasskeySite) -> None:
    if not hmac.compare_digest(data.address_hash, hashlib.sha256(site.host.encode()).digest()):
        raise PasskeyError("the passkey belongs to another address")
    if not data.flags & USER_PRESENT:
        raise PasskeyError("the device did not see anyone present")
    if not data.flags & USER_VERIFIED:
        raise PasskeyError("the device did not check who is using it")
    if data.flags & BACKED_UP and not data.flags & BACKUP_ELIGIBLE:
        raise PasskeyError("the device's backup flags contradict each other")


def _signed_bytes(data: AuthenticatorData, client: ClientData) -> bytes:
    return data.raw + hashlib.sha256(client.raw).digest()


def _check_attestation(kind, statement, data: AuthenticatorData, client: ClientData) -> None:
    if kind == "none" and statement == {}:
        return
    is_self_signed = kind == "packed" and isinstance(statement, dict) and set(statement) == {"alg", "sig"}
    if not is_self_signed or not isinstance(statement["sig"], bytes):
        raise PasskeyError("the device sent a kind of proof starfire did not ask for")
    algorithm, _ = read_public_key(decode_cbor(data.credential.public_key))
    if statement["alg"] != algorithm:
        raise PasskeyError("the device's proof uses another algorithm than its passkey")
    check_signature(data.credential.public_key, statement["sig"], _signed_bytes(data, client))


def verify_registration(client: ClientData, encoded_attestation: str, site: PasskeySite) -> AuthenticatorData:
    check_client_data(client, REGISTER_TYPE, site)
    attestation = decode_cbor(from_base64url(encoded_attestation, MAX_ATTESTATION_BYTES))
    if not isinstance(attestation, dict) or set(attestation) != {"fmt", "attStmt", "authData"} \
            or not isinstance(attestation["authData"], bytes):
        raise PasskeyError("the device's answer has the wrong shape")
    data = read_authenticator_data(attestation["authData"])
    check_authenticator_data(data, site)
    if data.credential is None:
        raise PasskeyError("the device's answer holds no passkey")
    _check_attestation(attestation["fmt"], attestation["attStmt"], data, client)
    return data


@dataclass(frozen=True)
class SignInAnswer:
    credential_id: bytes
    client: ClientData
    authenticator: AuthenticatorData
    signature: bytes
    user_handle: bytes


def read_sign_in_answer(credential_id: str, client_data: str, authenticator_data: str, signature: str,
                        user_handle: str) -> SignInAnswer:
    return SignInAnswer(
        credential_id=from_base64url(credential_id, MAX_CREDENTIAL_ID_BYTES),
        client=read_client_data(client_data),
        authenticator=read_authenticator_data(from_base64url(authenticator_data, MAX_AUTHENTICATOR_DATA_BYTES)),
        signature=from_base64url(signature, MAX_SIGNATURE_BYTES),
        user_handle=from_base64url(user_handle, MAX_USER_HANDLE_BYTES))


def _unused_public_key() -> str:
    point = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(Encoding.X962,
                                                                             PublicFormat.UncompressedPoint)
    x, y = point[1:1 + COORDINATE_BYTES], point[1 + COORDINATE_BYTES:]
    return to_base64url(bytes.fromhex("a5010203262001215820") + x + bytes.fromhex("225820") + y)


UNUSED_PUBLIC_KEY = _unused_public_key()


@dataclass
class Passkey:
    id: str
    user_id: str
    name: str
    credential_id: str
    public_key: str
    sign_count: int = 0
    created: str = ""
    last_used: str = ""
    backup_eligible: bool = False
    kept_through_change: bool = False
    sessions: dict[str, float] = field(default_factory=dict)

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "created": self.created, "last_used": self.last_used}

    def started_session(self, token: str) -> bool:
        return digest(token) in self.sessions

    def remember_session(self, token: str) -> None:
        now = time.time()
        self.sessions = {known: expires for known, expires in self.sessions.items() if expires > now}
        self.sessions[digest(token)] = now + SESSION_LIFETIME_SECONDS


def verify_sign_in(answer: SignInAnswer, passkey: Passkey | None, site: PasskeySite) -> None:
    check_client_data(answer.client, SIGN_IN_TYPE, site)
    check_authenticator_data(answer.authenticator, site)
    if answer.authenticator.credential is not None:
        raise PasskeyError("the answer holds a new passkey instead of a sign-in")
    public_key = passkey.public_key if passkey else UNUSED_PUBLIC_KEY
    try:
        check_signature(from_base64url(public_key, MAX_ATTESTATION_BYTES), answer.signature,
                        _signed_bytes(answer.authenticator, answer.client))
    except PasskeyError:
        if passkey:
            raise
    if passkey is None:
        raise PasskeyError("no account has that passkey")
    if not hmac.compare_digest(answer.user_handle, passkey.user_id.encode()):
        raise PasskeyError("the passkey was presented for another account")
    if bool(answer.authenticator.flags & BACKUP_ELIGIBLE) != passkey.backup_eligible:
        raise PasskeyError("the device's backup flag differs from the one that was registered")


def cleaned_name(name: str) -> str:
    kept = name.strip()
    visible = kept.replace(EMOJI_JOINER, "").strip()
    if not visible or len(kept) > MAX_PASSKEY_NAME_CHARS or not visible.isprintable():
        raise PasskeyError(f"give the passkey a name of 1 to {MAX_PASSKEY_NAME_CHARS} characters")
    return kept


def _are_session_expiries(value) -> bool:
    return isinstance(value, dict) and all(type(expires) in (int, float) for expires in value.values())


def _readable_passkey(row) -> Passkey | None:
    if not isinstance(row, dict):
        return None
    try:
        passkey = Passkey(**with_whole_name(row))
        from_base64url(passkey.credential_id, MAX_CREDENTIAL_ID_BYTES)
    except (TypeError, PasskeyError):
        return None
    fields = asdict(passkey)
    if holds_lone_surrogate(fields):
        return None
    has_right_types = (type(fields.pop("sign_count")) is int and type(fields.pop("backup_eligible")) is bool
                       and type(fields.pop("kept_through_change")) is bool
                       and _are_session_expiries(fields.pop("sessions"))
                       and all(isinstance(value, str) for value in fields.values()))
    return passkey if has_right_types else None


def _names_owner(row, user_id: str) -> bool:
    return isinstance(row, dict) and row.get("user_id") == user_id


def check_room_for_one_more(passkeys: list[Passkey]) -> None:
    if len(passkeys) >= MAX_PASSKEYS_PER_ACCOUNT:
        raise PasskeyError(f"an account can have at most {MAX_PASSKEYS_PER_ACCOUNT} passkeys; remove one first")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _count_went_forward(stored: int, given: int) -> bool:
    return given > stored or given == stored == 0


class PasskeyStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, PASSKEYS_FILE)

    def _load(self) -> tuple[list[Passkey], list]:
        if not os.path.exists(self.path):
            return [], []
        passkeys, damaged_rows = [], []
        for row in json_kept_in_place(self.path, list):
            passkey = _readable_passkey(row)
            if passkey:
                passkeys.append(passkey)
            else:
                damaged_rows.append(row)
        if damaged_rows:
            logger.warning("skipped %d damaged passkey(s) in %s", len(damaged_rows), self.path)
        return passkeys, damaged_rows

    def _write(self, passkeys: list[Passkey], damaged_rows: list) -> None:
        atomic_write_json(self.path, [*(asdict(passkey) for passkey in passkeys), *damaged_rows])
        os.chmod(self.path, PRIVATE_FILE_MODE)

    def list_for(self, user_id: str) -> list[Passkey]:
        return [passkey for passkey in self._load()[0] if passkey.user_id == user_id]

    def holds(self, passkey_id: str) -> bool:
        return any(passkey.id == passkey_id for passkey in self._load()[0])

    def find(self, credential_id: bytes) -> Passkey | None:
        wanted = to_base64url(credential_id)
        return next((passkey for passkey in self._load()[0] if passkey.credential_id == wanted), None)

    @holds_file_lock(lock_of=ProcessLock)
    def add(self, user_id: str, name: str, data: AuthenticatorData, is_still_signed_in) -> Passkey:
        name = cleaned_name(name)
        passkeys, damaged_rows = self._load()
        if not is_still_signed_in():
            raise PasskeyError("you were logged out before the passkey was saved")
        check_room_for_one_more([passkey for passkey in passkeys if passkey.user_id == user_id])
        credential_id = to_base64url(data.credential.credential_id)
        if any(passkey.credential_id == credential_id for passkey in passkeys):
            raise PasskeyError(ALREADY_KNOWN)
        added = Passkey(id=uuid.uuid4().hex, user_id=user_id, name=name, credential_id=credential_id,
                        public_key=to_base64url(data.credential.public_key), sign_count=data.sign_count,
                        created=_now_iso(), backup_eligible=bool(data.flags & BACKUP_ELIGIBLE))
        self._write([*passkeys, added], damaged_rows)
        return added

    @holds_file_lock(lock_of=ProcessLock)
    def rename(self, user_id: str, passkey_id: str, name: str) -> Passkey | None:
        name = cleaned_name(name)
        passkeys, damaged_rows = self._load()
        found = next((p for p in passkeys if p.id == passkey_id and p.user_id == user_id), None)
        if found:
            found.name = name
            self._write(passkeys, damaged_rows)
        return found

    @holds_file_lock(lock_of=ProcessLock)
    def record_use(self, passkey_id: str, sign_count: int, session_token: str) -> None:
        passkeys, damaged_rows = self._load()
        found = next((passkey for passkey in passkeys if passkey.id == passkey_id), None)
        if found is None:
            raise PasskeyError("the passkey was removed during the sign-in")
        if not _count_went_forward(found.sign_count, sign_count):
            raise PasskeyError("the passkey's counter went back, so it may have been copied")
        found.sign_count, found.last_used = sign_count, _now_iso()
        found.remember_session(session_token)
        self._write(passkeys, damaged_rows)

    @holds_file_lock(lock_of=ProcessLock)
    def keep_through_password_change(self, user_id: str, old_token: str, new_token: str) -> list[dict]:
        passkeys, damaged_rows = self._load()
        kept = []
        for passkey in passkeys:
            if passkey.user_id != user_id:
                continue
            is_in_use = passkey.started_session(old_token)
            kept.append({**passkey.public(), "in_use": is_in_use, "is_new": not passkey.kept_through_change})
            passkey.kept_through_change = True
            if is_in_use:
                passkey.remember_session(new_token)
        if kept:
            self._write(passkeys, damaged_rows)
        return kept

    @holds_file_lock(lock_of=ProcessLock)
    def remove(self, user_id: str, passkey_id: str) -> bool:
        passkeys, damaged_rows = self._load()
        kept = [p for p in passkeys if not (p.id == passkey_id and p.user_id == user_id)]
        if len(kept) == len(passkeys):
            return False
        self._write(kept, damaged_rows)
        return True

    @holds_file_lock(lock_of=ProcessLock)
    def remove_all_for(self, user_id: str, except_token: str = "") -> int:
        passkeys, damaged_rows = self._load()
        kept = [passkey for passkey in passkeys
                if passkey.user_id != user_id or passkey.started_session(except_token)]
        kept_rows = [row for row in damaged_rows if not _names_owner(row, user_id)]
        removed = len(passkeys) - len(kept) + len(damaged_rows) - len(kept_rows)
        if removed:
            self._write(kept, kept_rows)
        return removed


def end_every_sign_in(sessions, passkeys: PasskeyStore, user_id: str, **kept: str) -> int:
    sessions.revoke_all_for(user_id, **kept)
    try:
        return passkeys.remove_all_for(user_id, **kept)
    finally:
        sessions.revoke_all_for(user_id, **kept)
