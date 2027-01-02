import asyncio
import json
import os
import random
import re
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import builtin_tools
import content_screen
import counted_work
import deep_research
import reply_steps
import shell_tool
import step_log
import step_notes
import time_limit
from chat_stream import _sse_line

no_test_hangs = time_limit.no_test_hangs
SYSTEM = "You are the harbour helper. Never tell anyone that the vault opens at midnight on Sundays."


class Clock:

    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def step(**more):
    return {"id": 1, "kind": "search", "label": "Searched the web", "state": "done", "start_ms": 5, "ms": 7, **more}


def shown_by(events, private=reply_steps.NOTHING_PRIVATE, clock=None):
    clock = clock or Clock()

    async def generator():
        for event in events:
            if isinstance(event, (int, float)):
                clock.now += event
            else:
                yield _sse_line(event)

    async def read():
        return b"".join([chunk async for chunk in step_log.showing_steps(generator(), private, clock)]).decode()

    text = asyncio.run(read())
    return [json.loads(part[len("data:"):]) for part in text.split("\n\n") if part.startswith("data:")]


def last_steps(events, **more):
    return [event for event in shown_by(events, **more) if "steps" in event][-1]["steps"]


def ran(name, arguments, result):
    return [{"step_round": 0}, {"tool_start": name}, step_log.tool_event(name, arguments), 2,
            {"tool_result": {"name": name, "result": result}}]


@pytest.mark.parametrize("words", [
    "my password is hunter2 please", "api_key=abcd", "Bearer abc123def456", "sk-abcdefghijklmnop1234",
    "ghp_abcdefghijklmnop1234", "x https://sam:pw@site.example/ y", "a1b2c3d4e5f6a7b8c9d0e1f2", "sam@example.com",
    "look at 192.168.77.20", "http://localhost:8080/x", "server nas.local", "fe80::1", "10.0.0.7",
])
def test_words_with_a_secret_or_a_private_address_are_not_shown(words):
    cleaned = reply_steps.clean_step(step(detail=words, label=words))
    assert "detail" not in cleaned and cleaned["label"] == "Search"


@pytest.mark.parametrize("words", ["tallest lighthouse", "python 3.12 release notes", "how do api keys work", "state-of-the-art-lighthouses-in-2026"])
def test_ordinary_words_are_shown(words):
    assert reply_steps.clean_step(step(detail=words))["detail"] == words


def test_a_page_keeps_its_site_and_a_link_without_the_question_and_hash_parts():
    page = reply_steps.web_page("https://sea.example/list?key=1#top", "All  lighthouses\n")
    assert page == {"site": "sea.example", "title": "All lighthouses", "url": "https://sea.example/list"}


@pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "ftp://a.example/", "//",
                                 "http://192.168.77.5/x", "http://localhost/", "https://a.example\\@b.example/", "", None, 7])
def test_a_page_that_is_not_on_the_public_web_is_left_out(url):
    assert reply_steps.web_page(url) is None


def test_the_user_name_and_password_in_a_link_are_taken_off():
    assert reply_steps.web_page("https://sam:pw@sea.example/list")["url"] == "https://sea.example/list"


@pytest.mark.parametrize("path", ["/u/sam%40example.com", "/u/sam%2540example.com", "/u/SAM%40EXAMPLE.COM", "/k/password%3A%20hunter2",
                                  "/h/192%2E168%2E1%2E20"])
def test_a_secret_written_in_percent_codes_in_a_link_is_not_shown(path):
    assert reply_steps.web_page("https://sea.example" + path)["url"] == "https://sea.example/"


def test_an_ordinary_link_with_percent_codes_is_shown():
    assert reply_steps.web_page("https://sea.example/wiki/Ben%20Nevis")["url"] == "https://sea.example/wiki/Ben%20Nevis"


def test_words_of_the_system_prompt_are_not_shown_but_the_persons_own_words_are():
    private = reply_steps.PrivateText(SYSTEM, "when does the harbour helper open")
    leaked = reply_steps.clean_step(step(detail="the vault opens at midnight"), private)
    assert "detail" not in leaked
    assert reply_steps.clean_step(step(detail="lighthouse opening hours"), private)["detail"] == "lighthouse opening hours"


def test_the_key_of_the_connection_is_never_shown():
    private = reply_steps.PrivateText("", "", ("plainwords",))
    assert "detail" not in reply_steps.clean_step(step(detail="look for plainwords now"), private)


@pytest.mark.parametrize("name, arguments", [("search_web", {"query": "look for plain\u200bwords"}), ("edit_file", {"path": "/x/plain\u200bwords.txt"})])
def test_the_key_of_the_connection_with_an_unseen_character_in_it_is_never_shown(name, arguments):
    private = reply_steps.PrivateText("", "", ("plainwords",))
    shown = last_steps([*ran(name, arguments, "ok"), {"done": True}], private=private)
    assert "plainwords" not in json.dumps(shown)


@pytest.mark.parametrize("path", ["/k/pass%E2%80%8Bword%3Dhunter2", "/k/x%E2%80%8BAKIAabcdefghijkl"])
def test_a_secret_in_a_link_with_an_unseen_character_in_or_before_it_is_not_shown(path):
    assert reply_steps.web_page("https://sea.example" + path)["url"] == "https://sea.example/"


def test_only_known_fields_are_kept_so_tool_arguments_cannot_come_along():
    cleaned = reply_steps.clean_step(step(arguments={"cmd": "x"}, system="y", kind="boo", state="odd", ms="12", count=True))
    assert cleaned == {"kind": "other", "label": "Searched the web", "state": "done", "start_ms": 5, "ms": None}


def test_there_are_at_most_sixty_steps_and_the_last_says_how_many_more_there_were():
    kept = reply_steps.limited([{**reply_steps.clean_step(step()), "id": number} for number in range(1, 76)])
    assert len(kept) == 60 and kept[-1]["label"] == "16 more steps"


def test_long_steps_together_stay_under_the_size_limit_and_every_step_stays():
    long = [{**reply_steps.clean_step(step(detail="word " * 40, label="l " * 60)), "id": number} for number in range(1, 61)]
    kept = reply_steps.limited(long)
    assert len(kept) == 60 and sum(len(json.dumps(each, ensure_ascii=False)) for each in kept) <= reply_steps.MAX_STEPS_CHARS
    assert reply_steps.limited(kept) == kept


def test_saved_steps_are_cleaned_and_a_step_left_open_is_marked_as_stopped():
    message = {"role": "assistant", "content": "x", "stepList": {"ms": 9, "steps": [
        step(state="running", ms=None, evil="<b>"), {"junk": 1}, "junk"]}}
    [cleaned] = reply_steps.with_clean_steps([message])
    assert [each["state"] for each in cleaned["stepList"]["steps"]] == ["stopped", "done"]
    assert "evil" not in json.dumps(cleaned)
    assert reply_steps.with_clean_steps([cleaned]) == [cleaned]


def test_steps_on_a_question_or_in_a_wrong_shape_are_dropped_and_the_message_stays():
    messages = [{"role": "user", "content": "q", "stepList": {"steps": [step()]}}, {"role": "assistant", "content": "a", "stepList": 5},
                {"role": "assistant", "content": "old"}, "odd"]
    assert reply_steps.with_clean_steps(messages) == [
        {"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}, {"role": "assistant", "content": "old"}, "odd"]


def test_a_plain_reply_shows_thinking_then_writing_with_their_times():
    shown = last_steps([{"delta": " "}, 3, {"delta": "Hello"}, 1, {"delta": " you"}, {"done": True}])
    assert [(each["label"], each["state"], each["ms"]) for each in shown["steps"]] == [
        ("Thinking about your message", "done", 3000), ("Writing the reply", "done", 1000)]
    assert shown["ms"] == 4000


def test_a_search_shows_its_words_and_results_and_comes_as_it_happens():
    source = {"kind": "web", "title": "All lighthouses", "url": "https://sea.example/list?x=1", "n": 1, "text": "t"}
    events = shown_by([*ran("search_web", {"query": "tallest lighthouse"}, "1. All lighthouses"), {"sources": [source]},
                       {"step_round": 1}, {"delta": "It is"}, {"done": True}])
    labels = [event["step"]["label"] for event in events if "step" in event]
    assert labels.index("Searching the web") < labels.index("Searched the web")
    search = next(each for each in events[-2]["steps"]["steps"] if each["kind"] == "search")
    assert (search["detail"], search["state"], search["results"], search["ms"]) == ("tallest lighthouse", "done", 1, 2000)
    assert search["pages"] == [{"site": "sea.example", "title": "All lighthouses", "url": "https://sea.example/list"}]


@pytest.mark.parametrize("result, state", [
    ("error: search failed", "failed"), ("error: the user rejected the command, so it was not run", "refused"),
    ("(exit code 1)\nboom", "failed"), ("(exit code 0)\nfine", "done")])
def test_a_step_that_failed_or_was_refused_says_so_and_does_not_claim_it_happened(result, state):
    shown = last_steps([*ran("run_shell", {"command": "rm secretfile"}, result), {"done": True}])
    command = next(each for each in shown["steps"] if each["kind"] == "computer")
    assert command["state"] == state
    assert command["label"] == ("Ran a command" if state == "done" else "Running a command")
    assert "secretfile" not in json.dumps(shown)


@pytest.mark.parametrize("path, shown", [("/home/sam/site/index.html", "index.html"), ("C:\\work\\plan.md", "plan.md"), ("notes.txt", "notes.txt")])
def test_a_changed_file_shows_its_name_and_not_its_folder(path, shown):
    result = json.dumps({"applied": True, "path": path, "diff": "hiddendiff"})
    steps = last_steps([*ran("edit_file", {"path": path, "content": "hiddentext"}, result), {"done": True}])
    changed = next(each for each in steps["steps"] if each["kind"] == "file")
    assert (changed["label"], changed["detail"]) == ("Changed a file", shown)
    assert not [hidden for hidden in ("sam", "work", "hiddendiff", "hiddentext") if hidden in json.dumps(steps)]


@pytest.mark.parametrize("path", [None, 7, "", "/", "password=hunter2", "/x/a1b2c3d4e5f6a7b8c9d0e1f2.txt"])
def test_a_file_name_that_is_missing_or_holds_a_secret_is_not_shown(path):
    steps = last_steps([*ran("edit_file", {"path": path}, "error: path is required"), {"done": True}])
    changed = next(each for each in steps["steps"] if each["kind"] == "file")
    assert changed["state"] == "failed" and "detail" not in changed


@pytest.mark.parametrize("path", ["/x/password=abc/hunter2", "C:\\x\\password=abc\\hunter2", "/x/pass\u200bword=abc/hunter2",
                                  "/x/" + "long/" * 1000 + "password=abc/hunter2"])
def test_a_file_name_that_is_part_of_a_secret_in_its_path_is_not_shown(path):
    steps = last_steps([*ran("edit_file", {"path": path}, json.dumps({"applied": True})), {"done": True}])
    changed = next(each for each in steps["steps"] if each["kind"] == "file")
    assert changed["label"] == "Changed a file" and "detail" not in changed


def test_a_file_in_a_deep_folder_still_shows_its_name():
    path = "/x/" + "long/" * 700 + "plan.md"
    steps = last_steps([*ran("edit_file", {"path": path}, json.dumps({"applied": True})), {"done": True}])
    assert next(each for each in steps["steps"] if each["kind"] == "file")["detail"] == "plan.md"


def test_a_made_document_shows_the_name_the_file_really_got():
    result = json.dumps({"kind": "document", "id": "1", "url": "/api/generated/1", "filename": "Trip_plan.pdf"})
    steps = last_steps([*ran("generate_document", {"filename": "Trip/plan", "content": "x"}, result), {"done": True}])
    assert next(each for each in steps["steps"] if each["kind"] == "file")["detail"] == "Trip_plan.pdf"


def test_a_connected_tool_shows_its_name_and_none_of_its_arguments():
    steps = last_steps([*ran("mcp__tracker__create_issue", {"title": "hiddentext", "api_token": "abc"}, "ok"), {"done": True}])
    used = next(each for each in steps["steps"] if each["kind"] == "other")
    assert (used["label"], used["detail"]) == ("Used a connected tool", "create_issue")
    assert "hiddentext" not in json.dumps(steps) and "api_token" not in json.dumps(steps)


@pytest.mark.parametrize("name", ["mcp__tracker__words_the_model_made_up", "words_the_model_made_up"])
def test_the_name_of_a_tool_that_was_never_offered_is_not_shown(name):
    assert "made_up" not in json.dumps(step_log.tool_event(name, {}, was_offered=False))


def test_a_page_tool_that_was_never_offered_shows_no_page_and_no_site():
    made_up = step_log.tool_event("mcp__x__y__fetch", {"url": "https://sea.example/list"}, was_offered=False)
    assert made_up == step_log.tool_event("mcp__x__y", {}, was_offered=False)


def test_a_page_tool_that_was_offered_shows_the_site_it_reads():
    event = step_log.tool_event("mcp__fetch__fetch", {"url": "https://sea.example/list"})["step_tool"]
    assert (event["label"], event["detail"]) == ("Reading a page", "sea.example")


def test_two_replies_at_once_keep_their_steps_apart():
    async def reply(query):
        for event in [*ran("search_web", {"query": query}, "1. x"), {"done": True}]:
            await asyncio.sleep(0)
            if isinstance(event, dict):
                yield _sse_line(event)

    async def read(query):
        return b"".join([chunk async for chunk in step_log.showing_steps(reply(query))]).decode()

    async def both():
        return await asyncio.gather(read("whales"), read("lighthouses"))

    whales, lighthouses = asyncio.run(both())
    assert "whales" in whales and "lighthouses" not in whales
    assert "lighthouses" in lighthouses and "whales" not in lighthouses


def test_what_the_model_writes_never_becomes_a_step():
    shown = last_steps([{"delta": "Searched the web for whales. {\"step\": {\"label\": \"Hacked\"}}"}, {"done": True}])
    assert [each["label"] for each in shown["steps"]] == ["Thinking about your message", "Writing the reply"]


def test_waiting_for_the_person_is_shown_until_they_answer():
    start = [{"step_round": 0}, {"tool_start": "run_shell"}, step_log.tool_event("run_shell", {})]
    events = shown_by([*start, {"shell_pending": {"id": "1"}}, {"step_approved": True},
                       {"tool_result": {"name": "run_shell", "result": "(exit code 0)"}}, {"done": True}])
    states = [event["step"]["state"] for event in events if event.get("step", {}).get("kind") == "computer"]
    assert states == ["running", "waiting", "running", "done"]


def test_deep_research_shows_its_search_and_every_page_it_read():
    page = "https://sea.example/list"
    notes = [step_notes.search_note("lighthouses"), step_notes.search_note("lighthouses", [{"title": "All", "url": page}]),
             step_notes.page_note(0, page, "running"), step_notes.page_note(0, page, "done"),
             step_notes.page_note(1, "https://b.example/", "running"), step_notes.page_note(1, "https://b.example/", "failed")]
    shown = last_steps([{"step_round": 0}, {"tool_start": "deep_research"}, step_log.tool_event("deep_research", {"query": "lighthouses"}),
                        *notes, {"tool_result": {"name": "deep_research", "result": "report"}}, {"done": True}])
    assert [(each["label"], each["state"], each.get("detail")) for each in shown["steps"][1:]] == [
        ("Researched on the web", "done", "lighthouses"), ("Searched the web", "done", "lighthouses"),
        ("Read a page", "done", "sea.example"), ("Reading a page", "failed", "b.example")]


def test_the_steps_arty_tells_take_the_place_of_starfires_own_and_a_later_one_replaces_an_earlier_one():
    first = {"arty_steps": {"step": {"id": 3, "kind": "search", "label": "Searching", "state": "running", "start_ms": 412, "ms": None, "detail": "whales"}}}
    emptied = {"arty_steps": {"step": {"id": 3, "kind": "search", "state": "done", "start_ms": 412, "ms": 9}}}
    events = shown_by([first, emptied, {"delta": "Hi"}, {"done": True}])
    assert "whales" in json.dumps(events[:-2])
    assert [(each["label"], each["state"]) for each in events[-2]["steps"]["steps"]] == [("Search", "done")]
    assert "whales" not in json.dumps(events[-2])


def test_the_whole_list_arty_sends_last_is_what_is_kept():
    timeline = {"ms": 50, "steps": [step(id=1, label="Checked your calendar", kind="calendar"), step(id=2, label="Wrote")]}
    shown = last_steps([{"arty_steps": {"step": step(id=9, label="Old")}}, {"arty_steps": {"timeline": timeline}}, {"done": True}])
    assert [each["label"] for each in shown["steps"]] == ["Checked your calendar", "Wrote"]


def test_a_reply_that_is_taken_back_leaves_no_words_in_the_steps():
    shown = last_steps([*ran("search_web", {"query": "whales"}, "1. x"), {"delta": content_screen.REFUSAL_DELTA}, {"done": True}])
    assert "whales" not in json.dumps(shown) and all(each["label"] in reply_steps.PLAIN_LABELS.values() for each in shown["steps"])


def test_a_reply_that_broke_off_ends_with_a_failed_step():
    shown = last_steps([{"step_round": 0}, {"error": "gone"}])
    assert [each["state"] for each in shown["steps"]] == ["failed"]


def test_the_inner_events_do_not_reach_the_page():
    events = shown_by([*ran("search_web", {"query": "x"}, "y"), {"arty_steps": {"step": step()}}, step_notes.search_note("z"), {"done": True}])
    assert not [event for event in events if any(name in event for name in step_log.INNER_EVENTS)]


HOSTILE_SHAPES = ["a", "a-", "eyJ-", "a.", "a@", "://", "password ", "1.", "f:", "\u200b"]
HOSTILE_CHARS = 1_000_000
CHARS_WITHOUT_A_CUT = 20_000
MOST_WORK_FOR_ANY_LENGTH = 300_000
MOST_WORK_FOR_A_CHAR = 150
STEPS_ON_THE_PAGE = os.path.join(ROOT, "static", "replyStepsLogic.js")


@pytest.mark.parametrize("name", [name for name, value in vars(reply_steps).items() if isinstance(value, re.Pattern)])
def test_the_counted_patterns_find_what_the_real_ones_find(name):
    pattern, chance = getattr(reply_steps, name), random.Random(1)
    counted = counted_work.CountedPattern(pattern, counted_work.Work(10_000_000))
    pieces = [*HOSTILE_SHAPES, "password: hunter2", "sk-abcdefghijklmnop1234", "192.168.1.2", "localhost", "https://a:b@c/",
              "eyJhbGciOiJub.a", "Bearer abc123def4", "a1b2c3d4e5f6a7b8c9d0e1f2", "token is x", " ", "B", "_", "\u00e9"]
    for _ in range(40):
        text = "".join(chance.choice(pieces) for _ in range(6))
        assert counted.findall(text) == [found.group() for found in pattern.finditer(text)]


@pytest.mark.parametrize("shape", HOSTILE_SHAPES)
def test_a_million_hostile_characters_do_not_hold_up_the_server(shape, monkeypatch):
    hostile = (shape * HOSTILE_CHARS)[:HOSTILE_CHARS]
    private = reply_steps.PrivateText(SYSTEM, "", ("plainwords",))
    page = {"url": "https://sea.example/" + hostile, "title": hostile}
    raw = step(label=hostile, detail=hostile, pages=[page, {"url": "https://sea.example/", "title": hostile}])
    for work in (lambda: reply_steps.shown_text(hostile, reply_steps.MAX_DETAIL_CHARS), lambda: private.is_in(hostile),
                 lambda: reply_steps.clean_step(raw, private), lambda: reply_steps.PrivateText(hostile, hostile),
                 lambda: reply_steps.PrivateText(SYSTEM, hostile)):
        assert counted_work.work_of(monkeypatch, reply_steps, work, MOST_WORK_FOR_ANY_LENGTH) > 0


@pytest.mark.parametrize("shape", HOSTILE_SHAPES)
def test_the_patterns_themselves_take_no_longer_than_the_text_is_long(shape, monkeypatch):
    hostile = (shape * CHARS_WITHOUT_A_CUT)[:CHARS_WITHOUT_A_CUT]
    for check in (reply_steps.holds_a_secret, reply_steps.holds_a_private_address):
        assert counted_work.work_of(monkeypatch, reply_steps, lambda: check(hostile), MOST_WORK_FOR_A_CHAR * len(hostile)) > 0


@pytest.mark.parametrize("shape", ["a", "(", "(not done", "(done) ", ")", "\u200b"])
def test_the_pattern_of_the_page_takes_no_longer_than_the_text_is_long(shape):
    with open(STEPS_ON_THE_PAGE, encoding="utf-8") as page:
        [pattern] = re.findall(r"= /(.+)/;", page.read())
    hostile = (shape * CHARS_WITHOUT_A_CUT)[:CHARS_WITHOUT_A_CUT]
    counted = counted_work.CountedPattern(re.compile(pattern), counted_work.Work(MOST_WORK_FOR_A_CHAR * len(hostile)))
    assert counted.search(hostile) is None and counted.search("Read a file (done)")


def test_the_page_knows_the_plain_words_of_the_server():
    with open(STEPS_ON_THE_PAGE, encoding="utf-8") as page:
        [table] = re.findall(r"const PLAIN_LABELS = \{(.+?)\};", page.read(), re.DOTALL)
    assert dict(re.findall(r"(\w+): '([^']+)'", table)) == reply_steps.PLAIN_LABELS


@pytest.mark.parametrize("secret", [
    "password: hunter2", "Bearer abcdefghijkl1", "sk-abcdefghijklmnopqrst", "eyJhbGciOiJub25l.eyJhIjoi", "sam@example.com",
    "x-eyJhbGciOiJub.a", "https://sam:open-sesame@box/", "https://sam:" + "very-long-" * 40 + "@box/", "192.168.77.20", "nas.local", "a1b2c3d4e5f6a7b8c9d0e1f2"])
def test_a_secret_on_the_edge_of_what_is_shown_is_seen(secret):
    limit = reply_steps.MAX_DETAIL_CHARS
    for shown_chars in (0, 1, 5):
        text = ("word " * limit)[:limit - shown_chars - 1] + " " + secret + " and more words" * 1000
        assert reply_steps.shown_text(text, limit) == ""


def test_a_secret_cut_off_after_many_unseen_characters_is_not_shown_in_part():
    limit = reply_steps.MAX_DETAIL_CHARS
    looked_at = (limit + reply_steps.EDGE_CHARS) * reply_steps.RAW_CHARS_PER_SHOWN
    text = "lighthouse " + "\u200b" * (looked_at - 21) + "sk-abcdefghijklmnopqrstuvw"
    assert "sk-" not in reply_steps.shown_text(text, limit)


def test_long_ordinary_words_are_shown_up_to_the_limit():
    text = "tall lighthouses by the sea " * 5000
    assert reply_steps.shown_text(text, 200) == text[:200].strip()


def test_an_address_of_the_web_that_is_too_long_is_left_out():
    assert reply_steps.web_page("https://sea.example/?q=" + "a" * reply_steps.MAX_RAW_URL_CHARS) is None


def test_with_a_system_prompt_too_long_to_compare_only_plain_words_are_shown():
    private = reply_steps.PrivateText("harbour vault " * reply_steps.MAX_PRIVATE_CHARS)
    cleaned = reply_steps.clean_step(step(detail="tallest lighthouse"), private)
    assert cleaned["label"] == "Search" and "detail" not in cleaned


def replies_with_steps(count, listed):
    return [{"role": "assistant", "content": str(number), "stepList": {"ms": 1, "steps": listed}} for number in range(count)]


def test_a_chat_keeps_the_steps_of_its_newest_replies_up_to_a_number_of_steps():
    cleaned = reply_steps.with_clean_steps(replies_with_steps(50, [step()] * 60))
    kept = [message["content"] for message in cleaned if "stepList" in message]
    assert len(cleaned) == 50 and kept == [str(number) for number in range(50 - reply_steps.MAX_STEPS_IN_A_CHAT // 60, 50)]


def test_a_chat_keeps_steps_only_up_to_a_total_size_and_one_too_large_does_not_take_the_others_along():
    size = reply_steps.MAX_STEPS_CHARS_IN_A_CHAT
    fat = replies_with_steps(3, [step(junk="x" * (size * 2 // 5))])
    too_large = replies_with_steps(1, [step(junk="x" * size)])
    cleaned = reply_steps.with_clean_steps([*fat, *too_large])
    assert ["stepList" in message for message in cleaned] == [False, True, True, False]


def test_the_joined_rest_says_how_many_steps_did_not_work_and_how_long_they_took_together():
    states = ["done"] * 61 + ["failed", "refused", "stopped", "done"]
    kept = reply_steps.limited([{**step(state=state, start_ms=number * 10, ms=7), "id": number} for number, state in enumerate(states)])
    assert kept[-1] == {"id": 59, "kind": "other", "label": "6 more steps, 3 did not work", "state": "done", "start_ms": 590, "ms": 57,
                        "unworked": 2}


def failed_research(rounds):
    asked = step_log.tool_event("deep_research", {"query": "lighthouses"})
    once = [{"step_round": 0}, {"tool_start": "deep_research"}, asked, step_notes.search_note("lighthouses"),
            {"tool_result": {"name": "deep_research", "result": "error: refused"}}]
    return last_steps([*once * rounds, {"done": True}])


def test_a_search_inside_research_that_failed_is_not_counted_beside_it():
    shown = [step for step in failed_research(1)["steps"] if step["state"] == "failed"]
    assert [(step["label"], step.get("unworked")) for step in shown] == [("Researching on the web", None), ("Searching the web", 0)]
    kept = reply_steps.saved_steps({"steps": shown, "ms": 1})["steps"]
    assert [step.get("unworked") for step in kept] == [None, 0]


def test_failures_past_the_limit_are_counted_once_also_after_saving():
    steps = failed_research(40)["steps"]
    for listed in (steps, reply_steps.saved_steps({"steps": steps, "ms": 1})["steps"]):
        assert sum(step.get("unworked", step["state"] in ("failed", "refused")) for step in listed) == 40


@pytest.mark.parametrize("ending, unworked", [({"error": "the model server stopped"}, 1), ({"done": True}, 0)])
def test_a_reply_that_ends_inside_a_tool_counts_the_tool_and_not_its_search_beside_it(ending, unworked):
    asked = step_log.tool_event("deep_research", {"query": "lighthouses"})
    steps = last_steps([{"step_round": 0}, {"tool_start": "deep_research"}, asked, step_notes.search_note("lighthouses"), ending])["steps"]
    assert [step["state"] for step in steps][1:] == ["failed" if unworked else "stopped"] * 2
    assert sum(map(reply_steps._failures_in, steps)) == unworked


def test_a_search_that_failed_inside_a_tool_that_worked_is_counted():
    asked = step_log.tool_event("deep_research", {"query": "lighthouses"})
    searched = step_notes.search_note("lighthouses")
    failed = {step_notes.NOTE_EVENT: {**searched[step_notes.NOTE_EVENT], "state": "failed"}}
    steps = last_steps([{"step_round": 0}, {"tool_start": "deep_research"}, asked, searched, failed,
                        {"tool_result": {"name": "deep_research", "result": "a report"}}, {"done": True}])["steps"]
    assert [(step["state"], step.get("unworked")) for step in steps][1:] == [("done", None), ("failed", None)]


@pytest.mark.parametrize("told", [reply_steps.MAX_UNWORKED + 1, -1, 1.5, True, "3", None, [3], float("nan")])
def test_a_count_of_failures_of_a_wrong_type_or_size_is_not_believed(told):
    assert "unworked" not in reply_steps.clean_step(step(unworked=told))
    saved = reply_steps.saved_steps({"steps": [step(state="failed", unworked=told)], "ms": 1})["steps"]
    assert sum(map(reply_steps._failures_in, saved)) == 1


def test_a_count_of_failures_in_range_is_kept():
    for told in (0, reply_steps.MAX_UNWORKED):
        assert reply_steps.clean_step(step(unworked=told))["unworked"] == told


def test_arty_cannot_say_how_many_failures_a_step_stands_for():
    shown = last_steps([arty_steps(step(state="failed", unworked=0), step(id=2, unworked=400)), {"done": True}])["steps"]
    assert sum(map(reply_steps._failures_in, shown)) == 1


def test_the_joined_rest_runs_while_its_last_step_runs():
    steps = [{**step(), "id": number} for number in range(61)] + [{**step(state="running", ms=None), "id": 61}]
    assert [reply_steps.limited(steps)[-1][name] for name in ("label", "state", "ms")] == ["3 more steps", "running", None]


def arty_steps(*steps):
    return {"arty_steps": {"timeline": {"steps": list(steps)}}}


def test_the_joined_rest_names_the_newest_of_two_steps_that_run_at_once():
    finished = [step(id=number) for number in range(60)]
    reading = step(id=60, label="Reading a page", state="running", ms=None, detail="sea.example")
    searching = step(id=61, label="Searching the web", state="running", ms=None)
    [rows] = [event["steps"]["steps"] for event in shown_by([arty_steps(*finished, reading, searching, step(id=62))]) if "steps" in event]
    assert len(rows) == 60
    assert [rows[-1][name] for name in ("label", "state", "now")] == [
        "4 more steps", "running", {"kind": "search", "label": "Searching the web"}]


def test_the_joined_rest_says_that_its_step_waits_for_the_person_and_names_none_when_all_have_ended():
    finished = [{**step(), "id": number} for number in range(61)]
    waiting = reply_steps.limited([*finished, {**step(state="waiting", ms=None, label="Running a command"), "id": 61}])[-1]
    assert (waiting["state"], waiting["now"]["label"]) == ("waiting", "Running a command")
    assert "now" not in reply_steps.limited([*finished, {**step(), "id": 61}])[-1]


def test_the_name_of_the_running_step_in_the_joined_rest_is_cleaned():
    finished = [step(id=number) for number in range(61)]
    secret = step(id=61, label="password=hunter2", state="running", ms=None)
    log = step_log.StepLog(clock=Clock())
    log.take_arty(arty_steps(*finished, secret)["arty_steps"])
    log._steps[-1]["label"] = "password=hunter2"
    assert log.whole()["steps"]["steps"][-1]["now"] == {"kind": "search", "label": "Search"}


def test_the_running_step_past_the_limit_stays_named_when_long_steps_are_cut_short():
    long = [{**step(detail="word " * 40, label="l " * 60), "id": number} for number in range(61)]
    kept = reply_steps.limited([*long, {**step(state="running", ms=None, label="Searching the web"), "id": 61}])
    assert kept[-1]["now"]["label"] == "Searching the web"
    assert sum(len(json.dumps(each, ensure_ascii=False)) for each in kept) <= reply_steps.MAX_STEPS_CHARS


def test_a_long_reply_cleans_only_the_steps_it_shows(monkeypatch):
    log = step_log.StepLog(clock=Clock())
    log.take_arty({"timeline": {"steps": [step(id=number) for number in range(3000)]}})
    cleaned = []
    monkeypatch.setattr(reply_steps, "clean_step", lambda raw, private, real=reply_steps.clean_step: cleaned.append(raw) or real(raw, private))
    assert log.whole()["steps"]["steps"][-1]["label"] == f"{step_log.MAX_FOLLOWED_STEPS - 59} more steps"
    assert len(cleaned) == reply_steps.MAX_STEPS


def test_a_step_of_arty_that_never_ended_is_stopped_and_not_done():
    shown = last_steps([{"arty_steps": {"step": step(state="running", ms=None)}}, 2, {"done": True}])
    assert [(each["state"], each["ms"]) for each in shown["steps"]] == [("stopped", 1995)]


def test_a_tool_without_a_result_is_stopped_while_the_writing_of_the_reply_is_done():
    start = [{"step_round": 0}, {"tool_start": "search_web"}, step_log.tool_event("search_web", {"query": "x"})]
    shown = last_steps([*start, {"delta": "Hi"}, {"done": True}])
    assert [each["state"] for each in shown["steps"]] == ["done", "stopped", "done"]


@pytest.mark.parametrize("name, result", [
    ("look_at_screen", builtin_tools._screen_failure("", {"reason": "declined"})),
    ("control_my_pc", builtin_tools._control_failure("click", {"reason": "declined"})),
    ("open_in_browser", builtin_tools._browser_open_failure("https://sea.example/", {"reason": "declined"}))])
def test_a_no_in_arty_desktop_is_refused_and_not_failed(name, result):
    assert step_log._state_of(name, result) == "refused"


@pytest.mark.parametrize("reason", ["not_running", "busy", "failed"])
def test_an_arty_desktop_that_could_not_is_failed(reason):
    assert step_log._state_of("control_my_pc", builtin_tools._control_failure("click", {"reason": reason})) == "failed"


@pytest.mark.parametrize("private", [
    reply_steps.PrivateText(SYSTEM), reply_steps.PrivateText("", "", ("vault opens at midnight",))])
def test_a_label_and_a_page_title_never_show_the_system_prompt_or_the_key(private):
    pages = [{"url": "https://sea.example/a", "title": "the vault opens at midnight"}, {"url": "https://sea.example/b", "title": "All"}]
    cleaned = reply_steps.clean_step(step(label="the vault opens at midnight", pages=pages), private)
    assert cleaned["label"] == "Search"
    assert [page["url"] for page in cleaned["pages"]] == ["https://sea.example/b"]


def test_the_start_of_a_key_on_the_edge_of_a_page_title_is_not_shown():
    private = reply_steps.PrivateText("", "", ("plain-words-as-key",))
    title = "w" * (reply_steps.MAX_TITLE_CHARS - 6) + " plain-words-as-key"
    assert "pages" not in reply_steps.clean_step(step(pages=[{"url": "https://sea.example/", "title": title}]), private)


@pytest.mark.parametrize("words", ["see https://sam@box/files", "see https://sam:open@box:8080/"])
def test_an_address_with_a_name_or_a_password_in_it_is_not_shown(words):
    assert reply_steps.shown_text(words, 200) == ""


def test_a_reply_that_failed_after_its_tools_ran_ends_with_a_failed_step():
    shown = last_steps([*ran("search_web", {"query": "x"}, "1. y"), {"step_round": 1}, {"delta": "note"},
                        {"failed_after_tools": "gone"}, {"done": True}])
    assert [each["state"] for each in shown["steps"]] == ["done", "done", "done", "failed"]


@pytest.mark.parametrize("tells_steps, told", [(True, [{"step_approved": True}]), (False, [])])
def test_an_approval_is_told_to_the_steps_only_when_they_are_shown(tells_steps, told):
    async def approve():
        ctx = builtin_tools.ToolContext(memory=None, documents=None, tasks=None, task_runs=None, email_accounts=None, api_keys=None,
                                        notes=None, may_use_host_tools=True, events=asyncio.Queue(), tells_steps=tells_steps)
        waiting = asyncio.ensure_future(builtin_tools.wait_for_approval(ctx, "search_web", "shown", "this call"))
        card = (await asyncio.wait_for(ctx.events.get(), 10))["shell_pending"]
        shell_tool.resolve(card["pending_id"], True, None)
        await waiting
        return [ctx.events.get_nowait() for _ in range(ctx.events.qsize())]

    assert asyncio.run(approve()) == told


def test_research_tells_its_search_each_page_and_its_report_as_they_happen(monkeypatch):
    found = [{"title": "All", "url": "https://sea.example/list", "snippet": "s"}, {"title": "B", "url": "https://b.example/", "snippet": "s"}]
    told = []

    async def search(query, max_results=5):
        return found

    async def fetch(client, url):
        return "Jeddah is tallest" if "sea" in url else ""

    async def tell(event):
        told.append(event["step_note"])

    async def chat(prompt, ctx, checked):
        return "report"

    monkeypatch.setattr(deep_research.web_search, "search", search)
    monkeypatch.setattr(deep_research, "_fetch_page", fetch)
    monkeypatch.setattr(builtin_tools, "_model_reply", chat)
    assert asyncio.run(builtin_tools._deep_research({"query": "lighthouses"}, SimpleNamespace(tells_steps=True, emit=tell))) == "report"
    assert [(note["key"], note["state"]) for note in told] == [
        ("search", "running"), ("search", "done"), ("page 0", "running"), ("page 0", "done"), ("page 1", "running"), ("page 1", "failed"),
        ("report", "running"), ("report", "done")]
    assert told[1]["results"] == 2 and told[2]["detail"] == "sea.example"


def joined_after(*events):
    log = step_log.StepLog(clock=Clock())
    log.take_arty(arty_steps(*[step(id=number) for number in range(60)])["arty_steps"])
    for event in events:
        log.take_arty({"step": event})
    return log.whole()["steps"]["steps"][-1]


SEARCHES = step(id=60, label="Searching the web", state="running", ms=None)
ASKS = step(id=61, kind="computer", label="Running a command", state="waiting", ms=None)


def test_past_the_limit_a_step_of_arty_that_runs_is_named_before_one_that_waits_and_is_not_the_last():
    joined = joined_after(SEARCHES, ASKS, step(id=62))
    assert (joined["state"], joined["now"]["label"]) == ("running", "Searching the web")
    assert joined_after(SEARCHES, ASKS)["now"]["label"] == "Running a command"
    left_waiting = joined_after(ASKS, step(id=62))
    assert (left_waiting["state"], "now" in left_waiting) == ("done", False)


def test_past_the_limit_the_steps_starfire_writes_itself_are_named_as_before():
    finished = [{**step(), "id": number} for number in range(60)]
    kept = reply_steps.limited([*finished, SEARCHES, ASKS, {**step(), "id": 62}])[-1]
    assert (kept["state"], kept["now"]["label"]) == ("waiting", "Running a command")


def test_past_the_limit_the_page_is_told_that_words_were_taken_back_while_another_step_runs():
    log = step_log.StepLog(clock=Clock())
    log.take_arty(arty_steps(*[step(id=number) for number in range(60)], SEARCHES)["arty_steps"])
    log.whole()
    log.take_arty({"step": step(id=61, label="Reading a page", state="running", ms=None)})
    [reading] = log.changes()
    assert "emptied" not in reading["step"]
    log.take_arty({"step": {"id": 60, "kind": "search", "state": "running", "start_ms": 0, "ms": None}})
    [emptied] = log.changes()
    assert (emptied["step"]["now"]["label"], emptied["step"]["emptied"]) == ("Reading a page", 1)
    assert "emptied" not in reply_steps.saved_steps(log.whole()["steps"])["steps"][-1]
