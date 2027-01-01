from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from urllib.parse import quote

from api_key_manager import APIKeyManager
from config import config
from logging_setup import with_logged_addresses
from mcp_servers_store import SECRET_REMOVED

logger = logging.getLogger(__name__)

MAX_SCRUBBED_CHARS = 2000
SHORTEST_KEY_REMOVED_INSIDE_WORDS = 8
SHORTEST_CUT_KEY = 4
KEYS_UNREADABLE = "the error text was left out, because the saved keys could not be read to remove them from it"
ESCAPED_BYTE = re.compile(r"%[0-9A-F]{2}")
QUOTE = r"\\*[\"']?"
KEY_CHARS = r"[\w.~+/=*%-]"
SECRET_NAME = r"(?:api[-_ ]?key|token|secret|password|passwd|pwd|passphrase|cookie|credentials?)"
QUOTED_VALUE = r"(?:\\*\"[^\"]*\"?|\\*'[^']*'?)"
BARE_VALUE = r"[^\s\"'\\,;&}]+"
CREDENTIAL_AFTER_ITS_NAME = (
    re.compile(rf"(authorization{QUOTE}\s*[:=]\s*)(?:{QUOTED_VALUE}|(?:[a-z-]+\s+)?{BARE_VALUE})", re.I),
    re.compile(rf"(\b(?:bearer|basic)(?:\s|%20|[+:=]|\\*[\"'])+){KEY_CHARS}+", re.I),
    re.compile(rf"({SECRET_NAME}{QUOTE}(?:\s+(?:provided|given|used))?\s*[:=]\s*)(?:{QUOTED_VALUE}|{BARE_VALUE})", re.I),
)
CREDENTIAL_ON_ITS_OWN = (
    re.compile(r"(?<![A-Za-z0-9])(?:sk|pk|rk|xai|gsk|hf|sf|r8|whsec|gh[pousr]|github_pat|glpat|xox[a-z]|nvapi|pplx)"
               rf"[-_]{KEY_CHARS}{{6,}}"),
    re.compile(r"(?<![A-Za-z0-9])(?:AIza[\w-]{10,}|AKIA[A-Z0-9]{8,}|eyJ[\w-]+\.[\w.-]+)"),
    re.compile(r"(?<![^\s/\"'(])[^\s/:@\"']+:[^\s/@\"']+(?=@)"),
)


def _with_small_escapes(quoted: str) -> str:
    return ESCAPED_BYTE.sub(lambda escape: escape.group().lower(), quoted)


def _spellings(key: str) -> set[str]:
    quoted = {quote(key, safe=safe) for safe in ("", "/")}
    return {key, json.dumps(key)[1:-1], *quoted, *map(_with_small_escapes, quoted)}


def _letter_pattern(letter: str) -> str:
    quoted = quote(letter, safe="")
    return re.escape(letter) if quoted == letter else f"(?:{re.escape(letter)}|(?i:{quoted}))"


def _key_pattern(key: str) -> str:
    pattern = f"(?:{''.join(map(_letter_pattern, key))}|{re.escape(json.dumps(key)[1:-1])})"
    return pattern if len(key) >= SHORTEST_KEY_REMOVED_INSIDE_WORDS else rf"(?<!\w){pattern}(?!\w)"


def _without_a_cut_key(text: str, spellings: list[str]) -> str:
    longest_cut = max((length for spelling in spellings for length in range(SHORTEST_CUT_KEY, len(spelling))
                       if text.endswith(spelling[:length])), default=0)
    return text[:-longest_cut] + SECRET_REMOVED if longest_cut else text


class KnownKeys:

    def __init__(self, keys: Iterable[str]):
        known = sorted({key for key in keys if key}, key=len, reverse=True)
        self.spellings = [spelling for key in known for spelling in _spellings(key)]
        self.pattern = re.compile("|".join(map(_key_pattern, known)))

    def without_keys(self, text: str) -> str:
        may_hold_a_key = bool(self.spellings) and ("%" in text or any(spelling in text for spelling in self.spellings))
        return self.pattern.sub(SECRET_REMOVED, text) if may_hold_a_key else text

    def without_credentials(self, text: str) -> str:
        without_keys = _without_a_cut_key(self.without_keys(text[:MAX_SCRUBBED_CHARS]), self.spellings)
        scrubbed = with_logged_addresses(without_keys)
        for pattern in CREDENTIAL_AFTER_ITS_NAME:
            scrubbed = pattern.sub(rf"\g<1>{SECRET_REMOVED}", scrubbed)
        for pattern in CREDENTIAL_ON_ITS_OWN:
            scrubbed = pattern.sub(SECRET_REMOVED, scrubbed)
        return scrubbed


class UnreadableKeys:

    def without_keys(self, text: str) -> str:
        return KEYS_UNREADABLE

    def without_credentials(self, text: str) -> str:
        return KEYS_UNREADABLE


def saved_keys(data_dir: str) -> KnownKeys | UnreadableKeys:
    try:
        return KnownKeys(APIKeyManager(data_dir).load().values())
    except OSError as error:
        logger.warning("an error text was left out of an event, the saved keys could not be read: %s", error)
        return UnreadableKeys()


def without_credentials(text: str, keys: Iterable[str]) -> str:
    return KnownKeys(keys).without_credentials(text)


def without_saved_credentials(text: str, data_dir: str) -> str:
    return saved_keys(data_dir).without_credentials(text)


def original_to_show(text) -> str:
    return without_saved_credentials(str(text), config.data_dir)
