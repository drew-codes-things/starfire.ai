from __future__ import annotations

import reply_steps
from reply_steps import DONE, RUNNING

NOTE_EVENT = "step_note"
APPROVED_EVENT = "step_approved"
SEARCHING_THE_WEB = ("search", "Searching the web", "Searched the web")
READING_A_PAGE = ("read", "Reading a page", "Read a page")
WRITING_A_REPORT = ("thinking", "Putting the sources together", "Put the sources together")


def _note(key: str, words: tuple[str, str, str], state: str, **more) -> dict:
    kind, label, done_label = words
    return {NOTE_EVENT: {"key": key, "kind": kind, "label": done_label if state == DONE else label, "state": state, **more}}


def search_note(query: str, results: list[dict] | None = None) -> dict:
    if results is None:
        return _note("search", SEARCHING_THE_WEB, RUNNING, detail=query)
    pages = [{"title": found["title"], "url": found["url"]} for found in results]
    return _note("search", SEARCHING_THE_WEB, DONE, detail=query, results=len(results), pages=pages)


def page_note(number: int, url: str, state: str) -> dict:
    return _note(f"page {number}", READING_A_PAGE, state, detail=reply_steps.site_of(url))


def report_note(state: str) -> dict:
    return _note("report", WRITING_A_REPORT, state)
