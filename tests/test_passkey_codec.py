import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import passkey_codec
from passkey_codec import PasskeyError, check_signature, decode_cbor, from_base64url, read_public_key
from passkeys import (MAX_PENDING_CHALLENGES, REGISTER_TYPE, SIGN_IN_TYPE, ChallengeStore, ExpiringEntries,
                      passkey_site)
from software_passkey import SoftwareKey, cbor


@pytest.mark.parametrize("value", [
    {}, {"fmt": "none", "attStmt": {}, "authData": b"\x00" * 300}, {1: 2, -3: b"x"}, [1, 23, 24, 255, 256, 65536, 1 << 32],
    [True, False, None, "é"], -257,
])
def test_plain_values_are_read_back(value):
    assert decode_cbor(cbor(value)) == value


@pytest.mark.parametrize("data", [
    pytest.param(b"", id="nothing"),
    pytest.param(b"\x00\x00", id="extra bytes"),
    pytest.param(b"\x58\x20abc", id="cut short"),
    pytest.param(b"\x5b" + b"\xff" * 8, id="a huge declared length"),
    pytest.param(b"\x9b" + b"\xff" * 8, id="a huge declared list"),
    pytest.param(b"\xbb" + b"\xff" * 8, id="a huge declared map"),
    pytest.param(b"\x18\x01", id="a number written the long way"),
    pytest.param(b"\x5f\x41a\xff", id="open-ended bytes"),
    pytest.param(b"\xbf\xff", id="an open-ended map"),
    pytest.param(b"\xa2\x01\x01\x01\x02", id="a repeated key"),
    pytest.param(b"\xa1\xf5\x01", id="a true key"),
    pytest.param(b"\xa1\x41a\x01", id="a bytes key"),
    pytest.param(b"\xa1\x80\x01", id="a list key"),
    pytest.param(b"\xc0\x01", id="a tag"),
    pytest.param(b"\xf9\x00\x00", id="a float"),
    pytest.param(b"\xf7", id="undefined"),
    pytest.param(b"\x61\xff", id="broken text"),
    pytest.param(b"\x81" * 200 + b"\x00", id="very deep nesting"),
    pytest.param(b"\x81" * (passkey_codec.MAX_CBOR_DEPTH + 1) + b"\x00", id="one level too deep"),
    pytest.param(cbor([[0] * (passkey_codec.MAX_CBOR_ITEMS - 2), 0]), id="one part too many"),
    pytest.param(b"\x98\x40" + b"\x00" * 64, id="too many parts"),
    pytest.param(cbor(b"x" * passkey_codec.MAX_CBOR_BYTES), id="too long"),
])
def test_anything_but_small_plain_cbor_is_refused(data):
    with pytest.raises(PasskeyError):
        decode_cbor(data)


@pytest.mark.parametrize("text", ["", "YQ==", "Y Q", "YR", "a", "+/", "é", "YWJj" * 100, None, 5])
def test_only_plain_short_base64url_is_read(text):
    with pytest.raises(PasskeyError):
        from_base64url(text, 30)


def test_base64url_up_to_the_limit_is_read():
    assert from_base64url("YWJj", 3) == b"abc"
    assert from_base64url("YQ", 1) == b"a"


def changed(key: dict, **fields) -> dict:
    names = {"kind": 1, "algorithm": 3, "first": -1, "second": -2, "third": -3, "extra": 4}
    return {**key, **{names[name]: value for name, value in fields.items()}}


EC, ED, RSA = SoftwareKey(-7).cose(), SoftwareKey(-8).cose(), SoftwareKey(-257).cose()


@pytest.mark.parametrize("key", [
    pytest.param(changed(EC, third=b"\x01" * 32), id="a point off the curve"),
    pytest.param(changed(EC, second=b"\x01" * 31), id="a short coordinate"),
    pytest.param(changed(EC, second=5), id="a number for a coordinate"),
    pytest.param(changed(EC, first=2), id="another curve"),
    pytest.param(changed(EC, kind=1), id="another key type"),
    pytest.param(changed(EC, extra=[1]), id="an extra field"),
    pytest.param({k: v for k, v in EC.items() if k != -3}, id="a missing field"),
    pytest.param(changed(EC, algorithm=-8), id="an algorithm of another key"),
    pytest.param(changed(EC, algorithm=-65535), id="SHA-1 signatures"),
    pytest.param(changed(EC, algorithm=[1]), id="a list for the algorithm"),
    pytest.param(changed(ED, second=b"\x01" * 33), id="a long Ed25519 key"),
    pytest.param(changed(ED, first=7), id="another curve for an Ed25519 key"),
    pytest.param(changed(RSA, first=RSA[-1][:-1] + bytes([RSA[-1][-1] ^ 1])), id="an even RSA modulus"),
    pytest.param(changed(RSA, first=RSA[-1][:128]), id="a 1024 bit RSA key"),
    pytest.param(changed(RSA, first=b"\xff" * 1024), id="an 8192 bit RSA key"),
    pytest.param(changed(RSA, second=b"\x03"), id="an RSA exponent of 3"),
    pytest.param([1, 2], id="not a map"),
])
def test_odd_public_keys_are_refused(key):
    with pytest.raises(PasskeyError):
        read_public_key(key)


SMALL_ORDER_POINTS = [
    "0000000000000000000000000000000000000000000000000000000000000000",
    "0100000000000000000000000000000000000000000000000000000000000000",
    "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05",
    "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a",
    "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
]


@pytest.mark.parametrize("sign_bit", [0x00, 0x80])
@pytest.mark.parametrize("point", SMALL_ORDER_POINTS)
def test_an_ed25519_key_anyone_could_sign_for_is_refused(point, sign_bit):
    encoded = bytearray.fromhex(point)
    encoded[-1] |= sign_bit
    with pytest.raises(PasskeyError, match="anyone could sign"):
        read_public_key(changed(ED, second=bytes(encoded)))


@pytest.mark.parametrize("algorithm", [-7, -8, -257])
def test_a_signature_counts_only_for_its_own_message_and_key(algorithm):
    key = SoftwareKey(algorithm)
    signature = key.sign(b"message")
    check_signature(cbor(key.cose()), signature, b"message")
    for wrong_key, wrong_signature, message in [(key, signature, b"other"), (key, b"\x00" * len(signature), b"message"),
                                                (SoftwareKey(algorithm), signature, b"message")]:
        with pytest.raises(PasskeyError):
            check_signature(cbor(wrong_key.cose()), wrong_signature, message)


@pytest.mark.parametrize("address, origin, host", [
    ("https://starfire.example.com", "https://starfire.example.com", "starfire.example.com"),
    ("https://Starfire.Example.com:443/app/", "https://starfire.example.com", "starfire.example.com"),
    ("https://starfire.example.com:8443", "https://starfire.example.com:8443", "starfire.example.com"),
    ("http://localhost:9000", "http://localhost:9000", "localhost"),
    ("", "http://localhost:8080", "localhost"),
])
def test_the_site_comes_from_the_public_address(address, origin, host):
    site = passkey_site(address, 8080)
    assert (site.origin, site.host) == (origin, host)


@pytest.mark.parametrize("address", [
    "http://starfire.example.com", "https://192.0.2.4", "https://[::1]:8080", "http://127.0.0.1:8080", "starfire.example.com",
    "https://user@starfire.example.com", "https://starfire.example.com?x=1", "https://bücher.example", "https://a.example:99999",
    "https://", "ftp://localhost", "https://a_b.example",
])
def test_an_address_passkeys_cannot_use_turns_them_off(address):
    assert passkey_site(address, 8080) is None


@pytest.mark.parametrize("ceremony, user_id", [(SIGN_IN_TYPE, "sam"), (REGISTER_TYPE, "kim"), (REGISTER_TYPE, "")])
def test_a_challenge_is_only_good_for_its_own_purpose_and_account(ceremony, user_id):
    challenges = ChallengeStore()
    challenge = challenges.issue(REGISTER_TYPE, "same browser", "sam")
    with pytest.raises(PasskeyError, match="something else"):
        challenges.spend(challenge, ceremony, "same browser", user_id)
    challenges.spend(challenges.issue(REGISTER_TYPE, "same browser", "sam"), REGISTER_TYPE, "same browser", "sam")


def test_waiting_entries_expire_are_single_use_and_never_pile_up():
    now = [0.0]
    entries = ExpiringEntries(10, max_entries=3, clock=lambda: now[0])
    for name in "abcd":
        entries.put(name, name)
    assert entries.get("a") is None and entries.get("b") == "b"
    assert entries.take("b") == "b" and entries.take("b") is None
    now[0] = 10.0
    assert entries.get("c") is None and entries.take("d") is None
    entries.put("e", "e")
    assert len(entries._entries) == 1
    assert MAX_PENDING_CHALLENGES <= 10_000
