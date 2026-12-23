from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from urllib.parse import quote

from api_key_manager import APIKeyManager
from logging_setup import with_logged_addresses
from mcp_servers_store import SECRET_REMOVED

logger = logging.getLogger(__name__)

MAX_SCRUBBED_CHARS = 2000
SHORTEST_KEY_REMOVED_INSIDE_WORDS = 8
SHORTEST_CUT_KEY = 4
KEYS_UNREADABLE = "the error text was left out, because the saved keys could not be read to remove them from it"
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


def _spellings(key: str) -> set[str]:
    return {key, quote(key, safe=""), json.dumps(key)[1:-1]}


def _key_pattern(spelling: str) -> str:
    if len(spelling) >= SHORTEST_KEY_REMOVED_INSIDE_WORDS:
        return re.escape(spelling)
    return rf"(?<!\w){re.escape(spelling)}(?!\w)"


def _without_known_keys(text: str, keys: Iterable[str]) -> str:
    spellings = sorted({spelling for key in keys if key for spelling in _spellings(key)}, key=len, reverse=True)
    if not spellings:
        return text
    return _without_a_cut_key(re.sub("|".join(map(_key_pattern, spellings)), SECRET_REMOVED, text), spellings)


def _without_a_cut_key(text: str, spellings: list[str]) -> str:
    longest_cut = max((length for spelling in spellings for length in range(SHORTEST_CUT_KEY, len(spelling))
                       if text.endswith(spelling[:length])), default=0)
    return text[:-longest_cut] + SECRET_REMOVED if longest_cut else text


def without_credentials(text: str, keys: Iterable[str]) -> str:
    scrubbed = with_logged_addresses(_without_known_keys(text[:MAX_SCRUBBED_CHARS], keys))
    for pattern in CREDENTIAL_AFTER_ITS_NAME:
        scrubbed = pattern.sub(rf"\g<1>{SECRET_REMOVED}", scrubbed)
    for pattern in CREDENTIAL_ON_ITS_OWN:
        scrubbed = pattern.sub(SECRET_REMOVED, scrubbed)
    return scrubbed


def without_saved_credentials(text: str, data_dir: str) -> str:
    try:
        keys = APIKeyManager(data_dir).load().values()
    except OSError as error:
        logger.warning("an error text was left out of an event, the saved keys could not be read: %s", error)
        return KEYS_UNREADABLE
    return without_credentials(text, keys)
