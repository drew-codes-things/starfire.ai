from __future__ import annotations

import bisect
import html
import json
import re
import unicodedata
from urllib.parse import quote

MAX_SOURCES_PER_REPLY = 200
PARAGRAPH_CHARS = 1000
SHORT_BLOCK_CHARS = 80
SHORT_LINE_SHARE = 0.85
MAX_TITLE_CHARS = 200
MAX_URL_CHARS = 2000
PASSAGE_MARK = "Passage: "
MAX_RESULT_CHARS = 10_000
MAX_ESCAPED_RESULT_CHARS = 36_000
SOURCE_FIELD_CHARS = 20

_BLANK_LINES = re.compile(r"(?:\r?\n[ \t\f]*){2,}")
_SENTENCE_LINE = re.compile(r"[.!?:][\"')\]]*[ \t]*\r?\n")
_CUT_PLACES = (re.compile(r"\n"), re.compile(r"[.!?][\"')\]]*\s"), re.compile(r"\s"))
_GAP_AFTER = (".", "!", "?", ":", '"', "'", ")", "]")
_CITED = re.compile(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]")
_NOT_LIKE_SQUARE_BRACKETS = "(){}\uff08\uff09\uff5b\uff5d"
_TAG = re.compile(r"<[^<>]*>")
_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_BETWEEN_NUMBERS = ",;#^\\-\u2010\u2011\u2012\u2013\u2014\u060c\u061b\u3001\uff0c\uff1b"
_URL_CHARACTERS_KEPT = "%/:=&?~#+!$,;'@()*"


def _brackets(category: str, pieces: str) -> str:
    found = (chr(code) for code in range(0x10000) if unicodedata.category(chr(code)) == category)
    return re.escape("".join(c for c in found if c not in _NOT_LIKE_SQUARE_BRACKETS) + pieces)


_OPENING = f"(?:[{_brackets('Ps', chr(0x23a1) + chr(0x23a2) + chr(0x23a3))}]|&(?:lsqb|lbrack|#0*91|#[xX]0*5[bB]);)"
_CLOSING = f"(?:[{_brackets('Pe', chr(0x23a4) + chr(0x23a5) + chr(0x23a6))}]|&(?:rsqb|rbrack|#0*93|#[xX]0*5[dD]);)"
_BRACKETED = re.compile(f"{_OPENING}((?:(?!{_OPENING}|{_CLOSING}).)*){_CLOSING}", re.DOTALL)


def _trimmed(text: str, start: int, end: int) -> tuple[int, int] | None:
    piece = text[start:end]
    start += len(piece) - len(piece.lstrip())
    end = start + len(piece.strip())
    return (start, end) if end > start else None


def _cut_to_size(text: str, start: int, end: int):
    while end - start > PARAGRAPH_CHARS:
        window = text[start:start + PARAGRAPH_CHARS]
        cut = PARAGRAPH_CHARS
        for place in _CUT_PLACES:
            found = [m.end() for m in place.finditer(window) if m.end() > PARAGRAPH_CHARS // 3]
            if found:
                cut = found[-1]
                break
        yield start, start + cut
        start += cut
    yield start, end


def _at_short_lines(text: str, start: int, end: int):
    block = text[start:end]
    longest = max(len(line.rstrip()) for line in block.split("\n"))
    begun = 0
    for found in _SENTENCE_LINE.finditer(block):
        line_start = block.rfind("\n", 0, found.start()) + 1
        if len(block[line_start:found.end()].rstrip()) < longest * SHORT_LINE_SHARE:
            yield start + begun, start + found.end()
            begun = found.end()
    yield start + begun, end


def with_paragraph_gaps(plain: str, laid_out: str) -> str:
    blocks = ["".join(block.split()) for block in _BLANK_LINES.split(laid_out)]
    blocks = [block for block in blocks if block]
    places = [i for i, character in enumerate(plain) if not character.isspace()]
    if "".join(blocks) != "".join(plain[i] for i in places):
        return plain
    parts, done, seen = [], 0, 0
    for block in blocks[:-1]:
        seen += len(block)
        if block.endswith(_GAP_AFTER):
            cut = places[seen - 1] + 1
            parts.append(plain[done:cut])
            done = places[seen]
    return "\n\n".join([*parts, plain[done:]])


def paragraph_spans(text: str, start: int = 0, end: int | None = None, pdf: bool = False) -> list[tuple[int, int]]:
    end = len(text) if end is None else end
    blocks = []
    for gap in _BLANK_LINES.finditer(text, start, end):
        blocks.append((start, gap.start()))
        start = gap.end()
    blocks.append((start, end))
    if pdf:
        blocks = [part for block in blocks for part in _at_short_lines(text, *block)]
    pieces = (part for block in blocks for part in _cut_to_size(text, *block))
    return [span for span in (_trimmed(text, *piece) for piece in pieces) if span]


def chunk_spans(text: str, chunks: list[str], overlap: int) -> list[tuple[int | None, int | None]]:
    places = [i for i, character in enumerate(text) if not character.isspace()]
    squashed = "".join(text[i] for i in places)
    spans: list[tuple[int | None, int | None]] = []
    previous_start = previous_end = 0
    for chunk in chunks:
        wanted = "".join(chunk.split())
        at = squashed.find(wanted, max(previous_start, previous_end - overlap))
        if at < 0 or not wanted:
            spans.append((None, None))
            continue
        previous_start, previous_end = at, at + len(wanted)
        spans.append((places[at], places[previous_end - 1] + 1))
    return spans


def page_of(page_starts: list[int], position: int) -> int:
    return max(1, bisect.bisect_right(page_starts, position))


def document_paragraphs(text: str, page_starts: list[int], pdf: bool) -> list[tuple[int, int, int]]:
    ends = [*page_starts[1:], len(text)]
    return [(start, end, number)
            for number, (page_start, page_end) in enumerate(zip(page_starts, ends), 1)
            for start, end in paragraph_spans(text, page_start, page_end, pdf=pdf)]


def web_paragraphs(text: str) -> list[str]:
    paragraphs: list[str] = []
    short = ""
    for block in _BLANK_LINES.split(text):
        block = f"{short} {block.strip()}".strip()
        if len(block) < SHORT_BLOCK_CHARS:
            short = block
            continue
        short = ""
        paragraphs.extend(block[start:end].strip() for start, end in _cut_to_size(block, 0, len(block)))
    if short:
        paragraphs.append(short)
    return paragraphs


def _is_only_numbers(inside: str) -> bool:
    return any(c.isnumeric() for c in inside) and all(
        c.isnumeric() or c in _BETWEEN_NUMBERS or unicodedata.category(c)[0] in "ZCM" for c in inside)


def _in_round_brackets(found: re.Match) -> str:
    inside = html.unescape(_TAG.sub("", found[1]))
    return f"({inside})" if _is_only_numbers(inside) else found[0]


def without_source_numbers(text: str) -> str:
    return _BRACKETED.sub(_in_round_brackets, text)


def on_one_line(text: str) -> str:
    return " ".join(_CONTROLS.sub(" ", without_source_numbers(text)).split())


def word_first(text: str) -> str:
    line = on_one_line(text)
    opens_with_a_word = line.split(" ", 1)[0].rstrip(".,:;!?").isalpha()
    return line if opens_with_a_word or not line else f"{PASSAGE_MARK}{line}"


def passage_line(text: str) -> str:
    line = word_first(text)
    could_be_a_heading = "//" in line and not line.startswith(PASSAGE_MARK)
    return f"{PASSAGE_MARK}{line}" if could_be_a_heading else line


def model_url(url: str) -> str:
    return quote(url, safe=_URL_CHARACTERS_KEPT)


class Ledger:

    def __init__(self):
        self.entries: list[dict] = []
        self._numbers: dict[tuple, int] = {}
        self._taken = 0

    def add(self, kind: str, text: str, title: str, **where) -> int | None:
        url = where.get("url")
        if url is not None:
            where["url"] = ("https:" + url if url.startswith("//") else url)[:MAX_URL_CHARS]
        key = (kind, where.get("document_id"), where.get("url"), where.get("start"), text)
        if key in self._numbers:
            return self._numbers[key]
        if len(self.entries) >= MAX_SOURCES_PER_REPLY:
            return None
        number = len(self.entries) + 1
        self._numbers[key] = number
        self.entries.append({"n": number, "kind": kind, "title": title[:MAX_TITLE_CHARS], "text": text,
                             **{name: value for name, value in where.items() if value is not None}})
        return number

    def take_new(self) -> list[dict]:
        new = self.entries[self._taken:]
        self._taken = len(self.entries)
        return new


def cited_sources(content: str, sources: list[dict]) -> list[dict]:
    cited = {int(number) for found in _CITED.findall(content) for number in found.split(",")}
    return [source for source in sources if isinstance(source, dict) and source.get("n") in cited]


def numbered(entry: dict, number: int | None) -> dict:
    return {"source": number, **entry} if number is not None else entry


def document_passages(results: list[dict], read, ledger: Ledger) -> list[dict]:
    passages: list[dict] = []
    seen: set[tuple] = set()
    readings: dict[str, tuple] = {}
    shown = escaped = 0
    for result in results:
        document_id, filename = result["document_id"], result["filename"]
        start, end = result.get("start"), result.get("end")
        if document_id not in readings:
            held = read(document_id) if start is not None else None
            readings[document_id] = (held, document_paragraphs(held["text"], held["pages"], held["pdf"])
                                     if held else [])
        held, paragraphs = readings[document_id]
        found = [(held["text"][s:e], s, e, page) for s, e, page in paragraphs if s < end and e > start] \
            if held and start is not None else [(result["text"], None, None, None)]
        for text, s, e, page in found:
            if (document_id, s, text) in seen:
                continue
            seen.add((document_id, s, text))
            page = page if held and held["pdf"] else None
            scope = {"scope": result["scope"]} if "scope" in result else {}
            passage = {"document_id": document_id, **scope,
                       "filename": without_source_numbers(filename[:MAX_TITLE_CHARS]),
                       **({"page": page} if page else {}), "text": without_source_numbers(text)}
            shown += len(json.dumps(passage, ensure_ascii=False)) + SOURCE_FIELD_CHARS
            escaped += len(json.dumps(passage)) + SOURCE_FIELD_CHARS
            if shown > MAX_RESULT_CHARS or escaped > MAX_ESCAPED_RESULT_CHARS:
                return passages
            number = ledger.add("document", text, filename, document_id=document_id, start=s, end=e, page=page,
                                project_id=result.get("project_id"))
            passages.append(numbered(passage, number))
    return passages
