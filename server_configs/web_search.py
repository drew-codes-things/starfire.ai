from __future__ import annotations

import logging
import re
from html import unescape

import httpx

from capped_replies import MAX_SEARCH_PAGE_BYTES, asked_with_a_cap, drop_the_body_of_a_redirect
from remote_text import with_ordinary_encoding

logger = logging.getLogger(__name__)

_RESULT_RE = re.compile(
    r'<a rel="nofollow" class="result__a" href="(?P<url>[^"]+)"[^>]*>(?P<title>.*?)</a>.*?'
    r'<a[^>]*class="result__snippet"[^>]*>(?P<snippet>.*?)</a>',
    re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")

def _strip_tags(html: str) -> str:
    return unescape(_TAG_RE.sub("", html)).strip()

async def search(query: str, max_results: int = 5) -> list[dict]:
    query = (query or "").strip()
    if not query:
        return []
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True,
                                     event_hooks={"response": [drop_the_body_of_a_redirect]}) as client:
            r = await asked_with_a_cap(
                client, "POST", "https://html.duckduckgo.com/html/", max_bytes=MAX_SEARCH_PAGE_BYTES, data={"q": query},
                headers={"User-Agent": "Mozilla/5.0 (compatible; starfire.ai)"},
            )
        r.raise_for_status()
    except httpx.HTTPStatusError as error:
        logger.warning("web search failed: the search site answered %s", error.response.status_code)
        return []
    except httpx.HTTPError as error:
        logger.warning("web search failed: %r", error)
        return []

    results = []
    for match in _RESULT_RE.finditer(with_ordinary_encoding(r).text):
        results.append({
            "title": _strip_tags(match.group("title")),
            "url": match.group("url"),
            "snippet": _strip_tags(match.group("snippet")),
        })
        if len(results) >= max_results:
            break
    return results
