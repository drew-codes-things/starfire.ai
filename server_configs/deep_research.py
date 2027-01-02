from __future__ import annotations

import asyncio
import codecs
import ipaddress
import logging
import math
import socket
import time
import zlib
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpx

import citations
import reply_steps
import step_notes
import web_search
import work_scope
from mcp_oauth import is_public_address
from public_fetch import public_only_client
from remote_text import piecewise_encoding

logger = logging.getLogger(__name__)

MAX_SOURCES = 4
MAX_CHARS_PER_SOURCE = 3000
FETCH_TIMEOUT = 8.0
MAX_PAGE_BYTES = 2 * 1024 * 1024
PAGE_DEADLINE_SECONDS = 10.0
READ_AT_ONCE = 64 * 1024
MAX_TAG_CHARS = 128 * 1024
GZIP_ONLY = zlib.MAX_WBITS | 16
GONE_STATUSES = (404, 410)
PAGE_REQUEST = {"User-Agent": "Mozilla/5.0 (compatible; starfire.ai)", "Accept-Encoding": "gzip"}
UNREADABLE_PAGE = (httpx.HTTPError, httpx.InvalidURL, ValueError, TimeoutError, zlib.error)
BLOCK_TAGS = frozenset({"address", "article", "aside", "blockquote", "br", "dd", "div", "dt", "figcaption", "footer",
                        "h1", "h2", "h3", "h4", "h5", "h6", "header", "li", "main", "nav", "ol", "p", "pre",
                        "section", "table", "tr", "ul"})

def _resolves_to_public_address(url: str) -> bool:
    try:
        host = urlparse(url).hostname
        if not host:
            return False
        answers = socket.getaddrinfo(host, None)
        return bool(answers) and all(is_public_address(ipaddress.ip_address(answer[4][0])) for answer in answers)
    except (socket.gaierror, ValueError, UnicodeError):
        return False

async def _block_unsafe_redirects(request: httpx.Request) -> None:
    if not await asyncio.to_thread(_resolves_to_public_address, str(request.url)):
        raise httpx.RequestError(f"blocked request to non-public address: {request.url}", request=request)

class _TextExtractor(HTMLParser):

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip = True
        if tag in BLOCK_TAGS:
            self.parts.append("\0")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = False
        if tag in BLOCK_TAGS:
            self.parts.append("\0")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data.replace("\0", ""))

    def read_what_is_held_back(self):
        self._parse_threshold = 0
        self.feed("")

    def is_stuck_in_a_tag(self) -> bool:
        return self.cdata_elem is None and len(self.rawdata) > MAX_TAG_CHARS and self.rawdata[1].isalpha()

def _html_pieces(html: str):
    at = 0
    while at < len(html):
        end = at + READ_AT_ONCE
        if end < len(html):
            end = html.rfind(">", at, end) + 1 or end
        yield html[at:end]
        at = end

def _extract_text(html: str, deadline: float = math.inf) -> str:
    extractor = _TextExtractor()
    try:
        for piece in _html_pieces(html):
            if time.monotonic() > deadline:
                raise TimeoutError("the page took too long to read")
            extractor.feed(piece)
            if extractor.is_stuck_in_a_tag():
                break
        else:
            extractor.read_what_is_held_back()
    except AssertionError as error:
        logger.debug("stopped reading a page at markup the HTML parser rejects: %s", error)
    blocks = (" ".join(block.split()) for block in " ".join(extractor.parts).split("\0"))
    return "\n\n".join(block for block in blocks if block)

async def _fetch_page(client: httpx.AsyncClient, url: str) -> str:
    try:
        page, _ = await _read_page(client, url)
    except UNREADABLE_PAGE as error:
        logger.info("could not fetch a research source: %s", work_scope.words_for_the_log(repr(error)))
        return ""
    return page[:MAX_CHARS_PER_SOURCE]

def _public_client() -> httpx.AsyncClient:
    return public_only_client(timeout=FETCH_TIMEOUT, follow_redirects=True,
                              event_hooks={"request": [_block_unsafe_redirects]})

async def _sent_bytes(client: httpx.AsyncClient, url: str) -> tuple[bytes, bool, str]:
    body = bytearray()
    async with client.stream("GET", url, headers=PAGE_REQUEST) as r:
        r.raise_for_status()
        encoding = r.headers.get("content-encoding", "identity").strip().lower()
        if encoding not in ("identity", "gzip"):
            raise ValueError("the page was sent in an encoding that was not asked for")
        zipped = encoding == "gzip"
        async for chunk in r.aiter_raw() if zipped else r.aiter_bytes():
            body += chunk
            if len(body) >= MAX_PAGE_BYTES:
                break
        charset = piecewise_encoding(r.charset_encoding)
    return bytes(body[:MAX_PAGE_BYTES]), zipped, charset

def _page_text(sent: bytes, zipped: bool, charset: str, deadline: float) -> tuple[str, bool]:
    body = zlib.decompressobj(GZIP_ONLY).decompress(sent, MAX_PAGE_BYTES) if zipped else sent
    pieces = (body[at:at + READ_AT_ONCE] for at in range(0, len(body), READ_AT_ONCE))
    html = "".join(codecs.iterdecode(pieces, charset, errors="replace"))
    return _extract_text(html, deadline), max(len(sent), len(body)) < MAX_PAGE_BYTES

async def _read_page(client: httpx.AsyncClient, url: str) -> tuple[str, bool]:
    deadline = time.monotonic() + PAGE_DEADLINE_SECONDS
    sent = await asyncio.wait_for(_sent_bytes(client, url), PAGE_DEADLINE_SECONDS)
    return await asyncio.to_thread(_page_text, *sent, deadline)

def _holds_passage(page: str, passage: str) -> bool:
    return "".join(passage.split()) in "".join(page.split())

async def page_status(url: str, passage: str) -> str:
    try:
        async with _public_client() as client:
            page, whole = await _read_page(client, url)
    except UNREADABLE_PAGE as error:
        if isinstance(error, httpx.HTTPStatusError) and error.response.status_code in GONE_STATUSES:
            return "gone"
        logger.info("could not check a cited page: %s", type(error).__name__)
        return "unreachable"
    if await asyncio.to_thread(_holds_passage, page, passage):
        return "same"
    return "changed" if whole else "unreachable"

def _numbered_blocks(result: dict, page: str, ledger: citations.Ledger) -> str:
    heading = f"{citations.on_one_line(result['title'])} ({citations.model_url(result['url'])})"
    kind = "web" if page else "snippet"
    blocks = []
    for passage in citations.web_paragraphs(page) if page else [result["snippet"]]:
        number = ledger.add(kind, passage, result["title"], url=result["url"])
        labelled = f"[{number}] {heading}" if number is not None else citations.word_first(heading)
        blocks.append(f"{labelled}\n{citations.passage_line(passage)}")
    return "\n\n".join(blocks)

async def _say_nothing(note: dict) -> None:
    return None

async def _read_and_tell(client: httpx.AsyncClient, number: int, url: str, tell) -> str:
    await tell(step_notes.page_note(number, url, reply_steps.RUNNING))
    page = await _fetch_page(client, url)
    await tell(step_notes.page_note(number, url, reply_steps.DONE if page else reply_steps.FAILED))
    return page

async def research(query: str, chat_fn, ledger: citations.Ledger | None = None, tell=_say_nothing) -> str:
    ledger = ledger or citations.Ledger()
    await tell(step_notes.search_note(query))
    try:
        results = await web_search.search(query, max_results=MAX_SOURCES)
    except web_search.SearchFailed as failure:
        return f"error: {failure}"
    await tell(step_notes.search_note(query, results))
    if not results:
        return "No search results found for that query - can't do research without sources."

    async with _public_client() as client:
        pages = [await _read_and_tell(client, number, r["url"], tell) for number, r in enumerate(results)]

    sources_block = "\n\n".join(_numbered_blocks(r, page, ledger) for r, page in zip(results, pages))

    prompt = (
        f"Research question: {query}\n\n"
        f"Here are numbered passages from {len(results)} sources gathered from the web:\n\n{sources_block}\n\n"
        "Write a clear, well-organized report answering the research question using only "
        "the passages above. Cite passages inline as [1], [2], etc. matching the numbers above. "
        "End with a 'Sources' list of the titles and URLs used. If the sources don't actually "
        "answer the question, say so plainly rather than guessing."
    )
    await tell(step_notes.report_note(reply_steps.RUNNING))
    report = await chat_fn(prompt)
    await tell(step_notes.report_note(reply_steps.DONE))
    return report
