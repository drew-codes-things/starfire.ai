from __future__ import annotations

import logging
import re
from html import unescape
from itertools import islice

import httpx

import search_server
from capped_replies import MAX_SEARCH_PAGE_BYTES, asked_with_a_cap, drop_the_body_of_a_redirect
from remote_text import with_ordinary_encoding
from writable_text import HALVES, REPLACEMENT_CHARACTER

logger = logging.getLogger(__name__)

SEARCH_SECONDS = 8.0
REFUSING_STATUSES = frozenset({202, 403, 429})
NO_JSON_ALLOWED = 403
SITE_REFUSES = ("the search site refuses searches from starfire or wants a check that a person is there, "
                "so searching again now will not help")
SITE_NOT_REACHED = "the search site could not be reached, was too slow or had a fault of its own"
SERVER_NOT_REACHED = "the search server could not be reached or was too slow"
SERVER_ALLOWS_NO_JSON = "the search server refused (403): add json to search.formats in its settings.yml"
SERVER_POINTS_ELSEWHERE = "the search server points to another address: enter that one instead"
SERVER_SENT_NO_LIST = "the search server did not answer with a list of results as JSON"
SERVER_FAULT = "the search server sent something starfire could not read"
SERVER_ENGINES_SILENT = "the search server found nothing, and search engines it asks did not answer"

MAX_TITLE_CHARS = 1000
MAX_URL_CHARS = 4000
MAX_SNIPPET_CHARS = 5000
MAX_RESULT_CHARS = 20_000
MAX_ENTRIES_LOOKED_AT = 1000

_RESULT_START = '<a rel="nofollow" class="result__a" href="'
_SNIPPET_START = 'class="result__snippet"'
_LINK_END = "</a>"
_NO_RESULTS_RE = re.compile(r"""\bclass=["'][^"']*\bno-results?\b""")
_RESULT_OR_CHECK_RE = re.compile(r"""\b(?:class|id)=["'][^"']*\b(?:result__a\b|anomaly-modal|challenge-form)""")
_TAG_RE = re.compile(r"<[^<>]+>")


class SearchFailed(RuntimeError):
    pass


def _cut(html: str, most: int) -> str:
    if len(html) <= most:
        return html
    kept = html[:most]
    last_open = kept.rfind("<")
    return kept[:last_open] if last_open > kept.rfind(">") else kept


def _strip_tags(html: str, most: int) -> str:
    return HALVES.sub(REPLACEMENT_CHARACTER, unescape(_TAG_RE.sub("", _cut(html, most)))).strip()


def _cleaned_result(title: str, url: str, snippet: str) -> dict:
    return {"title": _strip_tags(title, MAX_TITLE_CHARS), "url": url,
            "snippet": _strip_tags(snippet, MAX_SNIPPET_CHARS)}


def _result_in(part: str) -> dict | None:
    url, _, rest = part.partition('"')
    title, title_end, rest = rest.partition(">")[2].partition(_LINK_END)
    if not url or len(url) > MAX_URL_CHARS or not title_end:
        return None
    snippet, snippet_end, _ = rest.partition(_SNIPPET_START)[2].partition(">")[2].partition(_LINK_END)
    return _cleaned_result(title, url, snippet if snippet_end else "")


def _results_on(page: str):
    start = page.find(_RESULT_START)
    while start >= 0:
        start += len(_RESULT_START)
        following = page.find(_RESULT_START, start)
        end = following if following >= 0 else len(page)
        if result := _result_in(page[start:min(end, start + MAX_RESULT_CHARS)]):
            yield result
        start = following


def _says_nothing_was_found(page: str) -> bool:
    return bool(_NO_RESULTS_RE.search(page)) and not _RESULT_OR_CHECK_RE.search(page)


async def ask_the_search_site(query: str, max_results: int) -> list[dict]:
    try:
        async with httpx.AsyncClient(timeout=SEARCH_SECONDS, follow_redirects=True,
                                     event_hooks={"response": [drop_the_body_of_a_redirect]}) as client:
            r = await asked_with_a_cap(
                client, "POST", "https://html.duckduckgo.com/html/", max_bytes=MAX_SEARCH_PAGE_BYTES, data={"q": query},
                headers={"User-Agent": "Mozilla/5.0 (compatible; starfire.ai)"},
            )
        if r.status_code in REFUSING_STATUSES:
            logger.warning("web search failed: the search site refused with %s", r.status_code)
            raise SearchFailed(SITE_REFUSES)
        r.raise_for_status()
    except httpx.HTTPStatusError as error:
        logger.warning("web search failed: the search site answered %s", error.response.status_code)
        raise SearchFailed(SITE_NOT_REACHED) from error
    except httpx.HTTPError as error:
        logger.warning("web search failed: %r", error)
        raise SearchFailed(SITE_NOT_REACHED) from error

    page = with_ordinary_encoding(r).text
    results = list(islice(_results_on(page), max_results))
    if not results and not _says_nothing_was_found(page):
        logger.warning("web search failed: the search site sent a page without a result list")
        raise SearchFailed(SITE_REFUSES)
    return results


def _server_problem(answer: httpx.Response) -> str:
    if answer.is_success:
        return ""
    if answer.is_redirect:
        return SERVER_POINTS_ELSEWHERE
    if answer.status_code == NO_JSON_ALLOWED:
        return SERVER_ALLOWS_NO_JSON
    return f"the search server answered with status {answer.status_code}"


def _result_of_the_server(found) -> dict | None:
    if not isinstance(found, dict):
        return None
    title, url, content = (found.get(name) if isinstance(found.get(name), str) else "" for name in ("title", "url", "content"))
    if len(url) > MAX_URL_CHARS or not url.lower().startswith(("http://", "https://")) or HALVES.search(url):
        return None
    return _cleaned_result(title, url, content)


async def _results_of_the_server(address: str, query: str, max_results: int) -> list[dict]:
    try:
        async with httpx.AsyncClient(timeout=SEARCH_SECONDS, follow_redirects=False) as client:
            answer = await asked_with_a_cap(client, "GET", address.rstrip("/") + "/search", max_bytes=MAX_SEARCH_PAGE_BYTES,
                                            max_seconds=SEARCH_SECONDS, params={"q": query, "format": "json"})
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        logger.info("the search server did not answer: %r", error)
        raise SearchFailed(SERVER_NOT_REACHED) from error
    if problem := _server_problem(answer):
        raise SearchFailed(problem)
    try:
        told = answer.json()
    except ValueError as error:
        raise SearchFailed(SERVER_SENT_NO_LIST) from error
    if not isinstance(told, dict) or not isinstance(told.get("results"), list):
        raise SearchFailed(SERVER_SENT_NO_LIST)
    results = list(islice(filter(None, map(_result_of_the_server, told["results"][:MAX_ENTRIES_LOOKED_AT])), max_results))
    if not results and told.get("unresponsive_engines"):
        raise SearchFailed(SERVER_ENGINES_SILENT)
    return results


async def ask_the_search_server(address: str, query: str, max_results: int) -> list[dict]:
    try:
        return await _results_of_the_server(address, query, max_results)
    except SearchFailed:
        raise
    except Exception as error:
        logger.warning("the search server led to an unexpected fault: %s", type(error).__name__)
        raise SearchFailed(SERVER_FAULT) from error


async def search(query: str, max_results: int = 5) -> list[dict]:
    query = HALVES.sub(REPLACEMENT_CHARACTER, query or "").strip()
    if not query:
        return []
    if address := search_server.address():
        try:
            return await ask_the_search_server(address, query, max_results)
        except SearchFailed as failure:
            logger.warning("the search site is asked instead: %s", failure)
    return await ask_the_search_site(query, max_results)
