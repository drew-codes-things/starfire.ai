import base64
import hashlib
import json
import os
import struct

from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from cryptography.hazmat.primitives.hashes import SHA256

PRESENT, VERIFIED, ELIGIBLE, BACKED_UP, NEW_CREDENTIAL, EXTENSIONS = 0x01, 0x04, 0x08, 0x10, 0x40, 0x80


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _head(kind: int, number: int) -> bytes:
    if number < 24:
        return bytes([kind << 5 | number])
    for info, width in ((24, 1), (25, 2), (26, 4), (27, 8)):
        if number < 1 << (8 * width):
            return bytes([kind << 5 | info]) + number.to_bytes(width, "big")
    raise ValueError(number)


def cbor(value) -> bytes:
    if value is None or isinstance(value, bool):
        return {False: b"\xf4", True: b"\xf5", None: b"\xf6"}[value]
    if isinstance(value, int):
        return _head(0, value) if value >= 0 else _head(1, -1 - value)
    if isinstance(value, bytes):
        return _head(2, len(value)) + value
    if isinstance(value, str):
        return _head(3, len(value.encode())) + value.encode()
    if isinstance(value, list):
        return _head(4, len(value)) + b"".join(map(cbor, value))
    return _head(5, len(value)) + b"".join(cbor(key) + cbor(item) for key, item in value.items())


class SoftwareKey:

    def __init__(self, algorithm: int = -7, counts: bool = True):
        self.algorithm = algorithm
        self.credential_id = os.urandom(32)
        self.sign_count = 0
        self.counts = counts
        self.user_handle = b""
        self.private = {-7: lambda: ec.generate_private_key(ec.SECP256R1()),
                        -8: ed25519.Ed25519PrivateKey.generate,
                        -257: lambda: rsa.generate_private_key(65537, 2048)}[algorithm]()

    def cose(self) -> dict:
        public = self.private.public_key()
        if self.algorithm == -7:
            numbers = public.public_numbers()
            return {1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")}
        if self.algorithm == -8:
            return {1: 1, 3: -8, -1: 6, -2: public.public_bytes_raw()}
        return {1: 3, 3: -257, -1: public.public_numbers().n.to_bytes(256, "big"), -2: b"\x01\x00\x01"}

    def sign(self, message: bytes) -> bytes:
        if self.algorithm == -7:
            return self.private.sign(message, ec.ECDSA(SHA256()))
        if self.algorithm == -8:
            return self.private.sign(message)
        return self.private.sign(message, padding.PKCS1v15(), SHA256())

    def client_data(self, kind: str, challenge: str, origin: str, **extra) -> bytes:
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin, "crossOrigin": False, **extra}).encode()

    def authenticator_data(self, host: str, flags: int, tail: bytes = b"") -> bytes:
        return hashlib.sha256(host.encode()).digest() + bytes([flags]) + struct.pack(">I", self.sign_count) + tail

    def new_credential(self) -> bytes:
        return bytes(16) + struct.pack(">H", len(self.credential_id)) + self.credential_id + cbor(self.cose())

    def register(self, options: dict, origin: str, name: str = "My phone", host: str | None = None,
                 kind: str = "webauthn.create", flags: int = PRESENT | VERIFIED | NEW_CREDENTIAL, tail: bytes = b"",
                 attestation: dict | None = None, self_signed: bool = False, **client_extra) -> dict:
        self.user_handle = unb64(options["user"]["id"])
        client = self.client_data(kind, options["challenge"], origin, **client_extra)
        data = self.authenticator_data(host or options["rp"]["id"], flags, self.new_credential() + tail)
        proof = {"fmt": "none", "attStmt": {}, "authData": data}
        if self_signed:
            signature = self.sign(data + hashlib.sha256(client).digest())
            proof = {"fmt": "packed", "attStmt": {"alg": self.algorithm, "sig": signature}, "authData": data}
        return {"name": name, "client_data": b64(client), "attestation": b64(cbor({**proof, **(attestation or {})}))}

    def sign_in(self, options: dict, origin: str, host: str | None = None, kind: str = "webauthn.get",
                flags: int = PRESENT | VERIFIED, tail: bytes = b"", user_handle: bytes | None = None,
                **client_extra) -> dict:
        if self.counts:
            self.sign_count += 1
        client = self.client_data(kind, options["challenge"], origin, **client_extra)
        data = self.authenticator_data(host or options["rpId"], flags, tail)
        return {"credential_id": b64(self.credential_id), "client_data": b64(client), "authenticator_data": b64(data),
                "signature": b64(self.sign(data + hashlib.sha256(client).digest())),
                "user_handle": b64(self.user_handle if user_handle is None else user_handle)}
