from __future__ import annotations

import ipaddress
import json
import re
import unicodedata
from urllib.parse import parse_qs, unquote, urlsplit

import remote_rules

STEPS_FIELD = "stepList"
MAX_STEPS = 60
MAX_STEPS_CHARS = 12_000
MAX_LABEL_CHARS = 120
MAX_BARE_LABEL_CHARS = 40
MAX_DETAIL_CHARS = 200
MAX_TITLE_CHARS = 120
MAX_SITE_CHARS = 100
MAX_URL_CHARS = 500
MAX_PAGES = 8
MAX_COUNT = 1_000_000
MAX_UNWORKED = 1000
MAX_MILLISECONDS = 7 * 24 * 60 * 60 * 1000
PRIVATE_RUN_WORDS = 4
MAX_HOST_CHARS = 253
MAX_MAIL_NAME_CHARS = 64
EDGE_CHARS = MAX_MAIL_NAME_CHARS + 1 + MAX_HOST_CHARS
MAX_CHECKED_CHARS = MAX_DETAIL_CHARS + EDGE_CHARS
RAW_CHARS_PER_SHOWN = 4
MAX_PRIVATE_CHARS = 100_000
MAX_KNOWN_CHARS = 50_000
MAX_RAW_URL_CHARS = 2000
MAX_STEPS_IN_A_CHAT = 2000
MAX_STEPS_CHARS_IN_A_CHAT = 400_000

RUNNING, WAITING = "running", "waiting"
DONE, FAILED, REFUSED, STOPPED = "done", "failed", "refused", "stopped"
OPEN_STATES = frozenset({RUNNING, WAITING})
UNWORKED_STATES = frozenset({FAILED, REFUSED, STOPPED})
UNWORKED_FIELD = "unworked"
STATES = frozenset({RUNNING, WAITING, DONE, FAILED, REFUSED, STOPPED})
OTHER = "other"
PLAIN_LABELS = {
    "thinking": "Thinking", "search": "Search", "read": "Page", "calendar": "Calendar", "mail": "Mail",
    "memory": "Memory", "file": "File", "computer": "Computer", "code": "Code", "home": "Home", "job": "Job",
    "check": "Check", "writing": "Writing", OTHER: "Step",
}
UNSEEN_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp"})
SEARCH_REDIRECT = ("duckduckgo.com", "/l/", "uddg")

WORD = re.compile(r"[^\W_]+")
SECRET = re.compile(
    r"-----BEGIN |(?<![\w-])(?=[\w-]+\.)[\w-]*?\beyJ[\w-]{8}|\b(?:sk|pk|rk)[-_][\w-]{16}"
    r"|\b(?:sf|hf|arty|github_pat|gh[a-z])_\w{12}|\b(?:glpat|xox[a-z])-[\w-]{10}|\b(?:AKIA|ASIA|AIza)[\w-]{12}"
    r"|\bbearer\s+(?=\S*\d)\S{8}"
    r"|(?:password|passwd|passphrase|passcode|secret|token|api[ _-]?key|access[ _-]?key|private[ _-]?key|pwd)"
    r"\s*(?:[=:]|\bis\b)\s*\S",
    re.IGNORECASE)
PLAIN_RUN = re.compile(r"[A-Za-z0-9]{20,}")
JOINED_RUN = re.compile(r"[A-Za-z0-9+_=-]{20,}")
JOINER = re.compile(r"[+_=-]")
LETTERS_PER_JOINER = 8
MAX_PERCENT_LAYERS = 3
MAIL_ADDRESS = re.compile(r"[^\s@]@[^\s@]+\.[^\s@]")
SIGNED_ADDRESS = re.compile(rf"://(?:[^\s/@]*@|[^\s/@]{{{MAX_HOST_CHARS + 1}}})")
HOST_LIKE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+|\blocalhost\b", re.IGNORECASE)
NUMBERS_AND_DOTS = re.compile(r"[0-9.]+")
PRIVATE_NAME_SUFFIXES = (".internal", ".intranet", ".home", ".corp", ".private", ".ts.net", ".localhost")
IPV6_LIKE = re.compile(r"(?<![\w:])[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}(?![\w:])", re.IGNORECASE)


def on_one_line(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    seen = value[:limit * RAW_CHARS_PER_SHOWN]
    if not seen.isprintable():
        seen = "".join(" " if c.isspace() else c for c in seen
                       if c.isspace() or unicodedata.category(c) not in UNSEEN_CATEGORIES)
    return " ".join(seen.split())[:limit].strip()


def _is_mixed(run: str) -> bool:
    return any(c.isdigit() for c in run) and any(c.isalpha() for c in run)


def _looks_random(run: str) -> bool:
    return _is_mixed(run) and run != run.lower() and len(JOINER.findall(run)) * LETTERS_PER_JOINER <= len(run)


def holds_a_secret(text: str) -> bool:
    return (bool(SECRET.search(text) or SIGNED_ADDRESS.search(text)) or any(map(_is_mixed, PLAIN_RUN.findall(text)))
            or any(map(_looks_random, JOINED_RUN.findall(text))))


def _is_private_ip(text: str) -> bool:
    address = remote_rules.ip_of(text)
    return address is not None and not ipaddress.ip_address(address).is_global


def is_private_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    return remote_rules.is_home_host(host) or _is_private_ip(host) or host.endswith(PRIVATE_NAME_SUFFIXES)


def _is_private_name(text: str) -> bool:
    return _is_private_ip(text) if NUMBERS_AND_DOTS.fullmatch(text) else is_private_host(text)


def holds_a_private_address(text: str) -> bool:
    return (MAIL_ADDRESS.search(text) is not None or any(map(_is_private_name, HOST_LIKE.findall(text)))
            or any(map(_is_private_ip, IPV6_LIKE.findall(text))))


def shown_text(value, limit: int) -> str:
    checked = on_one_line(value, limit + EDGE_CHARS)
    if not checked or holds_a_secret(checked) or holds_a_private_address(checked):
        return ""
    ends_early = len(value) > (limit + EDGE_CHARS) * RAW_CHARS_PER_SHOWN
    return checked[:min(limit, max(0, len(checked) - EDGE_CHARS)) if ends_early else limit].strip()


class PrivateText:

    def __init__(self, private: str = "", known: str = "", secrets: tuple[str, ...] = ()):
        self.is_too_long_to_check = len(private) > MAX_PRIVATE_CHARS
        words = self._words("" if self.is_too_long_to_check else private)
        self.run = min(PRIVATE_RUN_WORDS, len(words))
        self.runs = self._runs(words) - self._runs(self._words(known[-MAX_KNOWN_CHARS:]))
        self.secrets = tuple(secret for secret in secrets if secret)

    @staticmethod
    def _words(text: str) -> list[str]:
        return [word.lower() for word in WORD.findall(text or "")]

    def _runs(self, words: list[str]) -> set[tuple[str, ...]]:
        if not self.run:
            return set()
        return set(zip(*(words[at:] for at in range(self.run))))

    def is_in(self, value) -> bool:
        if not isinstance(value, str):
            return False
        seen = on_one_line(value, MAX_CHECKED_CHARS)
        if self.is_too_long_to_check or any(secret in value or secret in seen for secret in self.secrets):
            return True
        return bool(self.runs) and not self.runs.isdisjoint(self._runs(self._words(seen)))


NOTHING_PRIVATE = PrivateText()


def _unwrapped(url: str) -> str:
    host, path, field = SEARCH_REDIRECT
    parts = urlsplit(url)
    if (parts.hostname or "").removeprefix("www.").removeprefix("html.") != host or parts.path != path:
        return url
    return (parse_qs(parts.query).get(field) or [""])[0]


def _decoded_forms(path: str) -> list[str]:
    forms = [path]
    while len(forms) <= MAX_PERCENT_LAYERS and (decoded := unquote(forms[-1])) != forms[-1]:
        forms.append(decoded)
    return forms


def _path_is_private(path: str) -> bool:
    forms = _decoded_forms(path)
    seen = [*forms, *(on_one_line(form, MAX_RAW_URL_CHARS) for form in forms)]
    return any(holds_a_secret(form) or holds_a_private_address(form) for form in seen)


def web_page(url, title="") -> dict | None:
    if not isinstance(url, str) or len(url) > MAX_RAW_URL_CHARS or " " in url or not url.isprintable():
        return None
    try:
        parts = urlsplit(_unwrapped("https:" + url if url.startswith("//") else url))
        host, port = (parts.hostname or "").rstrip(".").lower(), parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host or "\\" in parts.netloc:
        return None
    if is_private_host(host) or len(host) > MAX_SITE_CHARS:
        return None
    shown_host = f"[{host}]" if ":" in host else host
    site = f"{shown_host}:{port}" if port else shown_host
    root = f"{parts.scheme.lower()}://{site}"
    whole = root + parts.path
    path_is_fine = len(whole) <= MAX_URL_CHARS and not _path_is_private(parts.path)
    return {"site": site, "title": shown_text(title, MAX_TITLE_CHARS), "url": whole if path_is_fine else root + "/"}


def site_of(url) -> str:
    page = web_page(url)
    return page["site"] if page else ""


def _whole(value, most: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= most:
        return None
    return int(value)


def _believed_failures(value) -> int | None:
    return _whole(value, MAX_UNWORKED) if isinstance(value, int) else None


def _clean_pages(value, private: PrivateText) -> list[dict]:
    if not isinstance(value, list):
        return []
    pages = (web_page(page.get("url"), page.get("title")) for page in value[:MAX_PAGES]
             if isinstance(page, dict) and not private.is_in(page.get("title")))
    return [page for page in pages if page]


def clean_step(raw, private: PrivateText = NOTHING_PRIVATE) -> dict | None:
    if not isinstance(raw, dict):
        return None
    kind = raw["kind"] if isinstance(raw.get("kind"), str) and raw["kind"] in PLAIN_LABELS else OTHER
    state = raw["state"] if isinstance(raw.get("state"), str) and raw["state"] in STATES else DONE
    label = "" if private.is_in(raw.get("label")) else shown_text(raw.get("label"), MAX_LABEL_CHARS)
    detail = "" if private.is_in(raw.get("detail")) else shown_text(raw.get("detail"), MAX_DETAIL_CHARS)
    pages = _clean_pages(raw.get("pages"), private)
    counts = {**{name: _whole(raw.get(name), MAX_COUNT) for name in ("count", "results")},
              UNWORKED_FIELD: _believed_failures(raw.get(UNWORKED_FIELD))}
    return {
        "kind": kind, "label": label or PLAIN_LABELS[kind], "state": state,
        "start_ms": _whole(raw.get("start_ms"), MAX_MILLISECONDS) or 0,
        "ms": None if state in OPEN_STATES else _whole(raw.get("ms"), MAX_MILLISECONDS),
        **({"detail": detail} if detail else {}),
        **{name: count for name, count in counts.items() if count is not None},
        **({"pages": pages} if pages else {}),
    }


def without_words(step: dict) -> dict:
    return {**{name: step[name] for name in ("kind", "state", "start_ms", "ms")}, "label": PLAIN_LABELS[step["kind"]],
            **{name: step[name] for name in ("id", UNWORKED_FIELD) if name in step}}


def _failures_in(step: dict) -> int:
    return step.get(UNWORKED_FIELD, int(step["state"] in (FAILED, REFUSED)))


def _bare(step: dict) -> dict:
    return {**without_words(step), "label": step["label"][:MAX_BARE_LABEL_CHARS].strip(),
            **{name: step[name] for name in ("now", "emptied") if name in step}}


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False))


def newest_open(steps: list[dict]) -> dict | None:
    return next((step for step in reversed(steps) if step["state"] in OPEN_STATES), None)


def newest_going_on(steps: list[dict]) -> dict | None:
    return next((step for step in reversed(steps)
                 if step["state"] == RUNNING or (step["state"] == WAITING and step is steps[-1])), None)


def is_emptied(step: dict) -> bool:
    return step["label"] == PLAIN_LABELS[step["kind"]]


def _joined_rest(rest: list[dict], named_step, emptied: int) -> dict:
    running = named_step(rest)
    ended = max(step["start_ms"] + (step["ms"] or 0) for step in rest)
    unworked = sum(step["state"] in UNWORKED_STATES for step in rest)
    failures = sum(map(_failures_in, rest))
    label = f"{len(rest)} more steps" + (f", {unworked} did not work" if unworked else "")
    return {"id": rest[0]["id"], "kind": OTHER, "label": label, "state": running["state"] if running else DONE,
            "start_ms": rest[0]["start_ms"], "ms": None if running else max(0, ended - rest[0]["start_ms"]),
            **({"now": {"kind": running["kind"], "label": running["label"]}} if running else {}),
            **({"emptied": emptied} if emptied else {}), **({UNWORKED_FIELD: failures} if failures else {})}


def limited(steps: list[dict], named_step=newest_open, emptied: int = 0) -> list[dict]:
    if len(steps) > MAX_STEPS:
        steps = [*steps[:MAX_STEPS - 1], _joined_rest(steps[MAX_STEPS - 1:], named_step, emptied)]
    bare = [_bare(step) for step in steps]
    room = MAX_STEPS_CHARS - sum(map(_size, bare))
    kept = []
    for step, short in zip(steps, bare):
        extra = _size(step) - _size(short)
        kept.append(step if extra <= room else short)
        room -= extra if extra <= room else 0
    return kept


def _closed(step: dict) -> dict:
    return {**step, "state": STOPPED} if step["state"] in OPEN_STATES else step


def saved_steps(value) -> dict | None:
    listed = value.get("steps") if isinstance(value, dict) else None
    if not isinstance(listed, list):
        return None
    cleaned = [step for step in (clean_step(raw) for raw in listed[:MAX_STEPS]) if step]
    steps = limited([{"id": number, **_closed(step)} for number, step in enumerate(cleaned, start=1)])
    if not steps:
        return None
    return {"steps": steps, "ms": _whole(value.get("ms"), MAX_MILLISECONDS) or 0}


class _RoomInAChat:

    def __init__(self):
        self.steps, self.chars = MAX_STEPS_IN_A_CHAT, MAX_STEPS_CHARS_IN_A_CHAT

    def takes(self, value) -> bool:
        listed = value.get("steps") if isinstance(value, dict) else None
        if not isinstance(listed, list):
            return False
        steps, chars = min(len(listed), MAX_STEPS), _size(listed[:MAX_STEPS])
        if steps > self.steps or chars > self.chars:
            return False
        self.steps, self.chars = self.steps - steps, self.chars - chars
        return True


def with_clean_steps(messages: list) -> list:
    cleaned, room = [], _RoomInAChat()
    for message in reversed(messages):
        if not isinstance(message, dict) or STEPS_FIELD not in message:
            cleaned.append(message)
            continue
        is_kept = message.get("role") == "assistant" and room.takes(message[STEPS_FIELD])
        steps = saved_steps(message[STEPS_FIELD]) if is_kept else None
        rest = {name: value for name, value in message.items() if name != STEPS_FIELD}
        cleaned.append({**rest, STEPS_FIELD: steps} if steps else rest)
    return cleaned[::-1]


class StepsSoFar:

    def __init__(self):
        self._steps: dict[int, dict] = {}
        self._ms = 0

    def take(self, event: dict) -> None:
        whole, step = event.get("steps"), event.get("step")
        if isinstance(whole, dict) and isinstance(whole.get("steps"), list):
            self._steps = {each["id"]: each for each in whole["steps"]}
            self._ms = whole.get("ms") or 0
        elif isinstance(step, dict):
            self._steps[step["id"]] = step
            self._ms = event.get("ms") or self._ms

    def kept(self) -> dict | None:
        return saved_steps({"steps": list(self._steps.values()), "ms": self._ms})
