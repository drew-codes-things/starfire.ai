from __future__ import annotations

import base64
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from cryptography.hazmat.primitives.hashes import SHA256

BASE64URL = re.compile(r"[A-Za-z0-9_-]+")
MAX_CBOR_BYTES = 16 * 1024
MAX_CBOR_DEPTH = 4
MAX_CBOR_ITEMS = 64
SMALLEST_FOR_WIDTH = {1: 24, 2: 1 << 8, 4: 1 << 16, 8: 1 << 32}
CBOR_CONSTANTS = {0xF4: False, 0xF5: True, 0xF6: None}
UNSIGNED, NEGATIVE, BYTES, TEXT, ARRAY, MAP = range(6)

KEY_TYPE, ALGORITHM, CURVE_OR_MODULUS, X_OR_EXPONENT, Y = 1, 3, -1, -2, -3
ES256, EDDSA, RS256 = -7, -8, -257
ALGORITHMS = (EDDSA, ES256, RS256)
OKP_KEY, EC_KEY, RSA_KEY = 1, 2, 3
P256_CURVE, ED25519_CURVE = 1, 6
COORDINATE_BYTES = 32
ED25519_PRIME = 2**255 - 19
ED25519_D_TOP, ED25519_D_BOTTOM = -121665, 121666
ED25519_Y_MASK = 2**255 - 1
RSA_MODULUS_BITS = range(2048, 4097)
RSA_EXPONENT = b"\x01\x00\x01"


class PasskeyError(ValueError):
    pass


def to_base64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def from_base64url(text: str, max_bytes: int) -> bytes:
    if not isinstance(text, str) or len(text) > max_bytes * 4 // 3 + 2:
        raise PasskeyError("a passkey field is too long")
    if not BASE64URL.fullmatch(text) or len(text) % 4 == 1:
        raise PasskeyError("a passkey field is not base64url")
    data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if len(data) > max_bytes or to_base64url(data) != text:
        raise PasskeyError("a passkey field is not plain base64url")
    return data


class _CborReader:

    def __init__(self, data: bytes):
        self.data = data
        self.position = 0
        self.items_left = MAX_CBOR_ITEMS

    def take(self, count: int) -> bytes:
        end = self.position + count
        if end > len(self.data):
            raise PasskeyError("the passkey data is cut short")
        taken = self.data[self.position:end]
        self.position = end
        return taken

    def argument(self, info: int) -> int:
        if info < 24:
            return info
        if info > 27:
            raise PasskeyError("the passkey data uses an open-ended length")
        width = 1 << (info - 24)
        number = int.from_bytes(self.take(width), "big")
        if number < SMALLEST_FOR_WIDTH[width]:
            raise PasskeyError("the passkey data writes a number the long way")
        return number

    def value(self, depth: int = 0):
        self.items_left -= 1
        if depth > MAX_CBOR_DEPTH or self.items_left < 0:
            raise PasskeyError("the passkey data is nested too deeply or has too many parts")
        first = self.take(1)[0]
        if first in CBOR_CONSTANTS:
            return CBOR_CONSTANTS[first]
        kind = first >> 5
        if kind > MAP:
            raise PasskeyError("the passkey data holds an unexpected type")
        argument = self.argument(first & 0x1F)
        if kind == UNSIGNED:
            return argument
        if kind == NEGATIVE:
            return -1 - argument
        if kind == BYTES:
            return self.take(argument)
        if kind == TEXT:
            return self.text(argument)
        if argument > self.items_left:
            raise PasskeyError("the passkey data has too many parts")
        if kind == ARRAY:
            return [self.value(depth + 1) for _ in range(argument)]
        return self.map(argument, depth)

    def text(self, length: int) -> str:
        try:
            return self.take(length).decode("utf-8")
        except UnicodeDecodeError as error:
            raise PasskeyError("the passkey data holds broken text") from error

    def map(self, count: int, depth: int) -> dict:
        entries: dict = {}
        for _ in range(count):
            key = self.value(depth + 1)
            if isinstance(key, bool) or not isinstance(key, (int, str)):
                raise PasskeyError("the passkey data has an unexpected key type")
            if key in entries:
                raise PasskeyError("the passkey data names a key twice")
            entries[key] = self.value(depth + 1)
        return entries


def decode_cbor_prefix(data: bytes) -> tuple[object, int]:
    if len(data) > MAX_CBOR_BYTES:
        raise PasskeyError("the passkey data is too long")
    reader = _CborReader(data)
    value = reader.value()
    return value, reader.position


def decode_cbor(data: bytes):
    value, used = decode_cbor_prefix(data)
    if used != len(data):
        raise PasskeyError("the passkey data has extra bytes at the end")
    return value


def _require_fields(key: dict, names: set[int]) -> None:
    if set(key) != names:
        raise PasskeyError("the passkey's public key has missing or extra fields")


def _require_bytes(value, length: int) -> bytes:
    if not isinstance(value, bytes) or len(value) != length:
        raise PasskeyError("the passkey's public key has a field of the wrong size")
    return value


def _p256_key(key: dict):
    _require_fields(key, {KEY_TYPE, ALGORITHM, CURVE_OR_MODULUS, X_OR_EXPONENT, Y})
    if key[KEY_TYPE] != EC_KEY or key[CURVE_OR_MODULUS] != P256_CURVE:
        raise PasskeyError("the passkey's public key does not match its algorithm")
    x, y = _require_bytes(key[X_OR_EXPONENT], COORDINATE_BYTES), _require_bytes(key[Y], COORDINATE_BYTES)
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b"\x04" + x + y)
    except ValueError as error:
        raise PasskeyError("the passkey's public key is not a point on its curve") from error


def _has_small_order(encoded_point: bytes) -> bool:
    y = (int.from_bytes(encoded_point, "little") & ED25519_Y_MASK) % ED25519_PRIME
    square = y * y % ED25519_PRIME
    doubles_to_order_four = (ED25519_D_TOP * square * square
                             + ED25519_D_BOTTOM * (2 * square - 1)) % ED25519_PRIME == 0
    return square in (0, 1) or doubles_to_order_four


def _ed25519_key(key: dict):
    _require_fields(key, {KEY_TYPE, ALGORITHM, CURVE_OR_MODULUS, X_OR_EXPONENT})
    if key[KEY_TYPE] != OKP_KEY or key[CURVE_OR_MODULUS] != ED25519_CURVE:
        raise PasskeyError("the passkey's public key does not match its algorithm")
    point = _require_bytes(key[X_OR_EXPONENT], COORDINATE_BYTES)
    if _has_small_order(point):
        raise PasskeyError("the passkey's public key is one anyone could sign for")
    return ed25519.Ed25519PublicKey.from_public_bytes(point)


def _rsa_key(key: dict):
    _require_fields(key, {KEY_TYPE, ALGORITHM, CURVE_OR_MODULUS, X_OR_EXPONENT})
    modulus = key[CURVE_OR_MODULUS]
    if key[KEY_TYPE] != RSA_KEY or key[X_OR_EXPONENT] != RSA_EXPONENT or not isinstance(modulus, bytes):
        raise PasskeyError("the passkey's public key does not match its algorithm")
    number = int.from_bytes(modulus, "big")
    if number.bit_length() not in RSA_MODULUS_BITS or number % 2 == 0:
        raise PasskeyError("the passkey's public key has a size starfire does not accept")
    return rsa.RSAPublicNumbers(int.from_bytes(RSA_EXPONENT, "big"), number).public_key()


KEY_READERS = {ES256: _p256_key, EDDSA: _ed25519_key, RS256: _rsa_key}


def read_public_key(key) -> tuple[int, object]:
    algorithm = key.get(ALGORITHM) if isinstance(key, dict) else None
    if not isinstance(algorithm, int) or algorithm not in KEY_READERS:
        raise PasskeyError("the passkey uses an algorithm starfire does not accept")
    return algorithm, KEY_READERS[algorithm](key)


def check_signature(key_bytes: bytes, signature: bytes, message: bytes) -> None:
    algorithm, public_key = read_public_key(decode_cbor(key_bytes))
    try:
        if algorithm == ES256:
            public_key.verify(signature, message, ec.ECDSA(SHA256()))
        elif algorithm == RS256:
            public_key.verify(signature, message, padding.PKCS1v15(), SHA256())
        else:
            public_key.verify(signature, message)
    except InvalidSignature as error:
        raise PasskeyError("the passkey's signature is wrong") from error
