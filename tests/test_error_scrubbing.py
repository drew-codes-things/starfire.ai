import pytest

import error_scrubbing
from api_key_manager import APIKeyManager
from atomic_io import UnreadableStoreKept
from error_scrubbing import without_credentials, without_saved_credentials

KEY = "Zq8vLm2nR4tY6uW0"
ODD_KEY = 'pass"word/+1'
REMOVED = "__secret_removed__"


@pytest.mark.parametrize("text, scrubbed", [
    (f"key {KEY} is wrong", f"key {REMOVED} is wrong"),
    (f"wrapped{KEY}inside", f"wrapped{REMOVED}inside"),
    ("in an address pass%22word%2F%2B1 or in JSON pass\\\"word/+1", f"in an address {REMOVED} or in JSON {REMOVED}"),
    ("pass%22word%2f%2b1 and pass%22word/%2B1 and pass%22word%2F%2b1", f"{REMOVED} and {REMOVED} and {REMOVED}"),
    ("this text was cut off in pass%22word%2f%2", f"this text was cut off in {REMOVED}"),
    ("this text was cut off in pass%22word/%2", f"this text was cut off in {REMOVED}"),
    (f"this text was cut off in {KEY[:7]}", f"this text was cut off in {REMOVED}"),
    ("a short key abc stands alone in abcdef", f"a short key {REMOVED} stands alone in abcdef"),
    ("Authorization: Bearer other-key-1 refused", f"Authorization: {REMOVED} refused"),
    ('{"Authorization": "Token other-key-1"}', f'{{"Authorization": {REMOVED}}}'),
    ("sent bearer other.key-1, refused", f"sent bearer {REMOVED}, refused"),
    ("(b'authorization', b'Bearer other-key-1')", f"(b'authorization', b'Bearer {REMOVED}')"),
    ("proxy said Basic bWU6cHc=", f"proxy said Basic {REMOVED}"),
    ("x-api-key: other-key-1", f"x-api-key: {REMOVED}"),
    ("api_key=other-key-1&model=m", f"api_key={REMOVED}&model=m"),
    ('password="my long pass" was refused', f"password={REMOVED} was refused"),
    ("Incorrect API key provided: other****key1", f"Incorrect API key provided: {REMOVED}"),
    ("no account for sk-proj-abcd1234", f"no account for {REMOVED}"),
    ("no account for eyJhbGciOi.eyJzdWIi.c2ln", f"no account for {REMOVED}"),
    ("could not reach https://me:pw@models.example.com/v1?key=1", "could not reach https://models.example.com/v1"),
    ("could not reach https://token@models.example.com/v1", "could not reach https://models.example.com/v1"),
    ("no route to me:pw@models.example.com", f"no route to {REMOVED}@models.example.com"),
])
def test_a_credential_in_an_error_text_is_removed(text, scrubbed):
    assert without_credentials(text, [KEY, ODD_KEY, "abc"]) == scrubbed


@pytest.mark.parametrize("text", [
    'Ollama 404: model "general:14b" not found, try pulling it first', "the context length is 4096, max_tokens: 5000 is over it",
    "Unexpected token < in JSON at position 0", "500: the model server gave no details", ""])
def test_an_error_text_without_credentials_stays_as_it_is(text):
    assert without_credentials(text, [KEY, ""]) == text


def test_an_endless_error_text_is_cut():
    assert len(without_credentials("word " * 100_000, [KEY])) == error_scrubbing.MAX_SCRUBBED_CHARS


def test_every_saved_key_is_removed(tmp_path):
    keys = APIKeyManager(str(tmp_path))
    keys.save("first", KEY)
    keys.save("second", "another-made-up-key")
    assert without_saved_credentials(f"{KEY} another-made-up-key", str(tmp_path)) == f"{REMOVED} {REMOVED}"


def test_the_text_is_left_out_when_the_saved_keys_cannot_be_read(tmp_path, monkeypatch):
    def unreadable(keys):
        raise UnreadableStoreKept("api_keys.json", "locked")

    monkeypatch.setattr(APIKeyManager, "load", unreadable)
    assert without_saved_credentials(f"key {KEY}", str(tmp_path)) == error_scrubbing.KEYS_UNREADABLE
