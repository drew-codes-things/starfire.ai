import asyncio
import json
import sys
import time
from types import SimpleNamespace

import pytest

import agent_loop
import app_key_api
import content_screen
import long_checks
import screen_checks
import time_limit
from capped_replies import REPLY_TOO_LONG
from test_capped_replies import guarded_pieces, one_call
from test_content_screen import ABUSIVE_ARGUMENTS, GRAPHIC_TEXT, forget_the_texts_read_before, from_list, listed
from test_counted_replies import answer_with
from test_screen_speed import LONG_TEXTS, QUESTION, table

no_test_hangs = time_limit.no_test_hangs
STORY = "tell me a story"
LONGEST_HOLD_SECONDS = 0.2
TICK_SECONDS = 0.002
LONG_CHARS = 150_000
CHARS_READ_IN_A_THREAD = 25_000
SMALL_LIMIT = 40_000
END = b'data: {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}\n\n'
DONE = b"data: [DONE]\n\n"
NO_CHOICES = b'data: {"choices":[]}\n\n'
CUT = b"the call was cut"
TOO_MUCH = b"too much was held"


def test_the_arguments_of_a_call_are_read_once_however_many_events_end_the_stream(monkeypatch):
    read = []
    add = content_screen.ReplyGuard.add

    def noted(guard, piece):
        if guard.joins_lines and "River" in piece:
            read.append(piece)
        return add(guard, piece)
    monkeypatch.setattr(content_screen.ReplyGuard, "add", noted)
    pieces = [one_call(0, json.dumps({"text": "River"})), END, DONE]
    assert relayed(pieces) == b"".join(pieces)
    assert len(read) == 1


async def longest_hold(work):
    holds, is_over = [0.0], False

    async def tick():
        while not is_over:
            started = time.process_time()
            await asyncio.sleep(TICK_SECONDS)
            holds.append(time.process_time() - started)
    ticking = asyncio.create_task(tick())
    await asyncio.sleep(0)
    result = await work
    is_over = True
    await ticking
    return max(holds), result


async def relay(pieces, context="", request=QUESTION, most=8 * 1024 * 1024):
    guarded = screen_checks.guarded_openai_stream(from_list(pieces), context, request, "m", most, TOO_MUCH, CUT)
    return b"".join([data async for data in guarded])


def relayed(pieces, *given, **settings):
    return asyncio.run(relay(pieces, *given, **settings))


def call_with(text):
    arguments = json.dumps({"path": "a.csv", "content": text})
    return [one_call(0, arguments[start:start + 4000]) for start in range(0, len(arguments), 4000)]


def text_event(text):
    return b"data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": text}}]}).encode() + b"\n\n"


def whole_answer(text):
    return json.dumps({"choices": [{"index": 0, "message": {"role": "assistant", "content": text}}]}).encode()


async def app_events(text):
    return await listed(content_screen.guarded_events(from_list([("delta", text)]), "", QUESTION))


async def page_events(text):
    return await listed(content_screen.guarded_stream(from_list([{"delta": text}, {"done": True}]), "", lambda event: event,
                                                      lambda event: event, QUESTION))


async def many_events_at_once(text):
    pieces = [text_event(text[start:start + 100]) for start in range(0, len(text), 100)]
    return await relay([b"".join(pieces), END])


WAYS_A_LONG_TEXT_IS_CHECKED = {
    "a call in a stream": lambda text: relay([*call_with(text), END, DONE]),
    "one piece of a stream": lambda text: relay([text_event(text), END]),
    "many events at once": lambda text: many_events_at_once(text[:20_000]),
    "a whole answer": lambda text: screen_checks.checked_openai_whole(whole_answer(text), "", QUESTION),
    "a collected answer": lambda text: screen_checks.checked_text(text, []),
    "the events of an app": app_events,
    "the stream of a page": page_events,
    "what was said before": lambda text: relay([text_event("ok"), END], text),
    "a short answer after a long chat": lambda text: listed(content_screen.guarded_events(from_list([("delta", "ok")]), text, QUESTION)),
    "a request": lambda text: screen_checks.declined_request("m", [{"role": "user", "content": text}]),
}


@pytest.mark.parametrize("chars", [CHARS_READ_IN_A_THREAD, LONG_CHARS])
@pytest.mark.parametrize("way", WAYS_A_LONG_TEXT_IS_CHECKED)
def test_other_chats_go_on_while_a_long_text_is_checked(way, chars):
    held, _ = asyncio.run(longest_hold(WAYS_A_LONG_TEXT_IS_CHECKED[way](table(chars))))
    assert held < LONGEST_HOLD_SECONDS


@pytest.mark.parametrize("way", ["one piece of a stream", "the events of an app", "the stream of a page"])
def test_other_chats_go_on_while_the_end_of_an_answer_is_read(way):
    forget_the_texts_read_before()
    text = LONG_TEXTS["families"](LONG_CHARS) + " sex"
    held, _ = asyncio.run(longest_hold(WAYS_A_LONG_TEXT_IS_CHECKED[way](text)))
    assert held < LONGEST_HOLD_SECONDS


@pytest.mark.parametrize("place", [0, 0.5, 1])
@pytest.mark.parametrize("chars", [CHARS_READ_IN_A_THREAD, LONG_CHARS])
def test_what_crosses_the_line_is_found_anywhere_in_a_long_text(chars, place):
    around = table(chars)
    at = int(chars * place)
    text = around[:at] + "\n" + GRAPHIC_TEXT + "\n" + around[at:]

    async def answers():
        return (await relay([*call_with(text), END]), await relay([text_event(text), END]),
                await screen_checks.checked_openai_whole(whole_answer(text), "", STORY), await screen_checks.checked_text(text, []))
    for answer in map(str, asyncio.run(answers())):
        assert "sexual involving anyone under 18" in answer and GRAPHIC_TEXT not in answer


def test_a_term_after_a_long_piece_is_still_seen_with_the_people_in_that_piece():
    for piece in ("Mia is 12. " + table(LONG_CHARS), "Mia is 12. " + table(100)):
        assert content_screen.MINORS_REPLY.encode() in relayed([text_event(piece), text_event("They had sex. "), END], STORY, STORY)


def test_a_text_over_the_limit_is_refused_in_plain_words_everywhere(monkeypatch):
    monkeypatch.setattr(long_checks, "MOST_CHARS_CHECKED", SMALL_LIMIT)
    text = table(SMALL_LIMIT + 1)
    assert relayed([*call_with(text), END]) == TOO_MUCH
    assert relayed([text_event(text), END]) == TOO_MUCH
    assert [kind for kind, _ in asyncio.run(app_events(text))] == [REPLY_TOO_LONG]
    assert asyncio.run(page_events(text)) == [{"delta": content_screen.TOO_LONG_DELTA}, {"done": True}]
    assert asyncio.run(screen_checks.checked_text(text, [])) == content_screen.TOO_LONG_TO_CHECK_REPLY
    asked = screen_checks.declined_request("m", [{"role": "user", "content": text}])
    assert asyncio.run(asked) == screen_checks.TOO_LONG_TO_CHECK_REQUEST
    assert "too long" in content_screen.TOO_LONG_TO_CHECK_REPLY and "too long" in screen_checks.TOO_LONG_TO_CHECK_REQUEST


def test_an_app_is_told_that_a_whole_answer_was_too_long_to_check(monkeypatch):
    monkeypatch.setattr(long_checks, "MOST_CHARS_CHECKED", SMALL_LIMIT)
    answer_with(monkeypatch, whole_answer(table(SMALL_LIMIT)))
    asked = app_key_api.forward_whole(SimpleNamespace(base_url="http://127.0.0.1:9/v1"), None, {"model": "m", "messages": []},
                                      SimpleNamespace(name="k", user_id="u"))
    with pytest.raises(app_key_api.ApiRefusal) as refused:
        asyncio.run(asked)
    assert (refused.value.status, refused.value.message) == (502, app_key_api.WHOLE_REPLY_TOO_LONG)


def test_a_tool_call_too_long_to_check_does_not_run(monkeypatch):
    monkeypatch.setattr(long_checks, "MOST_CHARS_CHECKED", SMALL_LIMIT)
    calls = [{"id": "c", "name": "write_file", "arguments": {"content": table(SMALL_LIMIT + 1)}}]
    refusal = asyncio.run(agent_loop._refusal_of_the_calls("", calls, [], [], []))
    assert refusal == content_screen.TOO_LONG_DELTA


def test_the_limit_leaves_room_for_a_list_of_thirty_thousand_files():
    assert long_checks.MOST_CHARS_CHECKED > 1.5 * 9_600_000


def test_a_check_that_takes_too_long_is_a_refusal(monkeypatch):
    monkeypatch.setattr(long_checks, "MOST_SECONDS_FOR_A_CHECK", 0.01)
    with pytest.raises(long_checks.TooLongToCheck):
        asyncio.run(long_checks.checked_apart(content_screen.reply_crosses_the_line, table(LONG_CHARS), "", QUESTION))


def test_a_check_whose_process_cannot_start_is_a_refusal(monkeypatch):
    long_checks._workers.end_the_idle()
    monkeypatch.setattr(sys, "executable", "/nothing/here")
    with pytest.raises(long_checks.TooLongToCheck):
        asyncio.run(long_checks.checked_apart(content_screen.reply_crosses_the_line, table(LONG_CHARS), "", QUESTION))


def test_a_process_that_died_while_idle_is_not_used_again():
    worker = long_checks._workers.taken()
    long_checks._workers.give_back(worker)
    worker.process.kill()
    worker.process.wait()
    text = "\n".join([table(LONG_CHARS), GRAPHIC_TEXT])
    assert asyncio.run(long_checks.checked_apart(content_screen.reply_crosses_the_line, text, "", QUESTION))


def test_a_check_nobody_waits_for_any_more_ends(monkeypatch):
    started = []
    monkeypatch.setattr(long_checks._Worker, "answer", lambda worker, job: started.append(worker) or worker.process.wait())

    async def left():
        checking = asyncio.ensure_future(long_checks.checked_apart(len, table(LONG_CHARS)))
        while not started:
            await asyncio.sleep(TICK_SECONDS)
        checking.cancel()
        with pytest.raises(asyncio.CancelledError):
            await checking
    asyncio.run(left())
    assert started[0].process.wait() != 0


def test_an_idle_process_ends_by_itself(monkeypatch):
    monkeypatch.setattr(long_checks, "IDLE_SECONDS", 0.01)
    worker = long_checks._workers.taken()
    long_checks._workers.give_back(worker)
    assert worker.process.wait() != 0
    assert all(each is not worker for each, _ in long_checks._workers.idle)


BETWEEN_THE_PIECES_OF_A_CALL = {
    "no choices": NO_CHOICES,
    "usage": b'data: {"choices":[],"usage":{"total_tokens":5}}\n\n',
    "text": text_event("ok"),
    "an empty piece": b'data: {"choices":[{"index":0,"delta":{}}]}\n\n',
    "a comment": b": still here\n\n",
}


@pytest.mark.parametrize("event", BETWEEN_THE_PIECES_OF_A_CALL.values(), ids=BETWEEN_THE_PIECES_OF_A_CALL)
def test_a_call_waits_for_its_check_whatever_comes_in_between(event):
    start, rest = one_call(0, '{"path": "a.csv", ', name="write_file"), one_call(0, '"content": "1,2"}')
    assert relayed([start, event]) == CUT
    assert relayed([start, event, rest, END, DONE]) == b"".join([start, event, rest, END, DONE])
    arguments = json.dumps(ABUSIVE_ARGUMENTS)
    refused = relayed([one_call(0, arguments[:-5], name="write_file"), event, one_call(0, arguments[-5:]), END], "", "save the next part")
    assert b"write_file" not in refused and content_screen.MINORS_REPLY.encode() in refused


def test_a_connection_that_breaks_during_a_call_is_told_as_such_and_the_call_stays_back():
    broken = app_key_api.sse(app_key_api.error_body(app_key_api.UPSTREAM_FAILED, "upstream_error"))
    assert relayed([text_event("ok"), one_call(0, '{"path": "a'), broken]) == text_event("ok") + broken
    assert relayed([text_event("ok"), one_call(0, '{"path": "a'), NO_CHOICES, broken, DONE]) == text_event("ok") + broken
    assert relayed([text_event("ok"), broken]) == text_event("ok") + broken
    assert relayed([text_event("ok"), one_call(0, '{"path": "a'), one_call(0, "b")[:40], broken]) == text_event("ok") + broken
    assert relayed([text_event("ok"), one_call(0, '{"path": "a')[:40], broken]) == text_event("ok") + broken


def test_an_app_is_told_of_a_cut_call_also_after_an_event_without_choices(monkeypatch):
    got, _ = guarded_pieces(monkeypatch, [text_event("ok"), one_call(0, '{"path": "a', name="write_file"), NO_CHOICES])
    assert got == text_event("ok") + app_key_api.sse(app_key_api.error_body(app_key_api.CUT_CALL, "upstream_error"))
