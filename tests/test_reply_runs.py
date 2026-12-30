import asyncio
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import chat_stream
import work_scope
from chat_session_store import ChatSessionStore
from reply_runs import KEEP_STOPPED_TURNS_SECONDS, MAX_STOPPED_TURNS_PER_ACCOUNT, ChatIsBusy, ReplyRuns, TooManyReplies, TurnStopped, finished_reply

MODEL = "general:14b"
WAIT_SECONDS = 20


def line(event):
    return chat_stream._sse_line(event)


async def held_stream(release: asyncio.Event, parts):
    for part in parts[:1]:
        yield line({"delta": part})
    await release.wait()
    for part in parts[1:]:
        yield line({"delta": part})
    yield line({"done": True})


def test_a_reply_keeps_going_after_its_reader_leaves_and_reports_it_finished():
    async def scenario():
        runs = ReplyRuns()
        release = asyncio.Event()
        finished = []
        run = runs.start("u1", "s1", 1, held_stream(release, ["Hello", " world"]),
                         lambda r, completed: finished.append((completed, finished_reply(r.chunks, MODEL))))
        reader = runs.follow(run)
        assert json.loads((await reader.__anext__()).decode()[len("data:"):]) == {"delta": "Hello"}
        await reader.aclose()
        release.set()
        await asyncio.wait_for(run.task, WAIT_SECONDS)
        return run, finished, [chunk async for chunk in runs.follow(run)]

    run, finished, replayed = asyncio.run(scenario())
    assert finished[0][0] is True
    assert finished[0][1]["content"] == "Hello world" and finished[0][1]["model"] == MODEL
    assert len(replayed) == 3 and run.finished


def test_a_stopped_reply_is_reported_unfinished():
    async def scenario():
        runs = ReplyRuns()
        finished = []
        run = runs.start("u1", "s1", 1, held_stream(asyncio.Event(), ["Hel"]), lambda r, c: finished.append(c))
        await asyncio.sleep(0)
        assert runs.stop("someone-else", run.id) is False
        assert runs.stop("u1", run.id) is True
        await asyncio.wait_for(asyncio.gather(run.task, return_exceptions=True), WAIT_SECONDS)
        return finished

    assert asyncio.run(scenario()) == [False]


def test_an_account_can_only_have_a_few_replies_running_at_once():
    async def scenario():
        runs = ReplyRuns(max_running=2)
        release = asyncio.Event()
        for index in range(2):
            runs.start("u1", f"s{index}", 1, held_stream(release, ["x"]), lambda r, c: None)
        with pytest.raises(TooManyReplies):
            runs.start("u1", "s9", 1, held_stream(release, ["x"]), lambda r, c: None)
        other = runs.start("u2", "s1", 1, held_stream(release, ["x"]), lambda r, c: None)
        release.set()
        await asyncio.wait_for(other.task, WAIT_SECONDS)

    asyncio.run(scenario())


def test_a_reply_that_failed_or_said_nothing_is_not_saved():
    assert finished_reply([line({"delta": "half"}), line({"error": "boom"})], MODEL) is None
    assert finished_reply([line({"done": True})], MODEL) is None
    saved = finished_reply([line({"model_choice": {"model": "coder:7b", "role": "code"}}),
                            line({"untrusted_read": True}), line({"delta": "ok"})], "auto")
    assert (saved["model"], saved["auto"], saved["untrustedRead"], saved["content"]) == ("coder:7b", "code", True, "ok")


async def one_part(text):
    yield line({"delta": text})
    yield line({"done": True})


def test_finished_replies_beyond_the_kept_byte_cap_are_dropped_oldest_first():
    part = "x" * 1000
    reply_bytes = len(line({"delta": part})) + len(line({"done": True}))

    async def scenario():
        runs = ReplyRuns(max_kept_bytes=2 * reply_bytes)
        finished = []
        for index in range(4):
            run = runs.start("u1", f"s{index}", 1, one_part(part), lambda r, c: None)
            await asyncio.wait_for(run.task, WAIT_SECONDS)
            finished.append(run.id)
        return [runs.get("u1", run_id) is not None for run_id in finished]

    assert asyncio.run(scenario()) == [False, False, True, True]


def test_a_running_reply_is_never_dropped_for_the_kept_byte_cap():
    async def scenario():
        runs = ReplyRuns(max_kept_bytes=1)
        release = asyncio.Event()
        running = runs.start("u1", "s1", 1, held_stream(release, ["a long first part", "!"]), lambda r, c: None)
        await asyncio.sleep(0)
        done = runs.start("u2", "s2", 1, one_part("short"), lambda r, c: None)
        await asyncio.wait_for(done.task, WAIT_SECONDS)
        kept = runs.get("u1", running.id) is not None
        release.set()
        await asyncio.wait_for(running.task, WAIT_SECONDS)
        return kept, runs.get("u2", done.id)

    kept, dropped = asyncio.run(scenario())
    assert kept and dropped is None


def test_a_reply_past_the_size_limit_is_stopped_with_an_error_and_reported_unfinished():
    async def two_parts():
        yield line({"delta": "x" * 10})
        yield line({"delta": "y" * 10})

    async def scenario():
        runs = ReplyRuns(max_reply_bytes=len(line({"delta": "x" * 10})) + 1)
        finished = []
        run = runs.start("u1", "s1", 1, two_parts(), lambda r, completed: finished.append(completed))
        await asyncio.wait_for(run.task, WAIT_SECONDS)
        return finished, [json.loads(chunk.decode()[len("data:"):]) for chunk in run.chunks]

    finished, events = asyncio.run(scenario())
    assert finished == [False]
    assert events == [{"delta": "x" * 10}, {"error": "this reply grew too long to keep, so it was stopped"}]


def test_a_finished_reply_is_forgotten_after_its_keeping_time():
    now = [100.0]

    async def scenario():
        runs = ReplyRuns(clock=lambda: now[0], keep_finished_seconds=10)
        run = runs.start("u1", "s1", 1, one_part("done"), lambda r, c: None)
        await asyncio.wait_for(run.task, WAIT_SECONDS)
        now[0] += 9
        kept = runs.get("u1", run.id) is not None
        now[0] += 2
        return kept, runs.get("u1", run.id)

    kept, later = asyncio.run(scenario())
    assert kept and later is None


def test_a_reply_is_only_placed_right_after_the_question_it_answers(tmp_path):
    store = ChatSessionStore(str(tmp_path))
    answered = store.add(messages=[{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}])
    asked = store.add(messages=[{"role": "user", "content": "q"}])
    reply = {"role": "assistant", "content": "late"}
    assert store.place_reply(answered.id, 2, reply) is False
    assert store.place_reply(asked.id, 2, reply) is False
    assert store.place_reply(asked.id, 1, reply) is True
    assert [m["content"] for m in store.get(answered.id).messages] == ["q", "a"]
    assert [m["content"] for m in store.get(asked.id).messages] == ["q", "late"]


def test_a_reply_the_server_saves_names_the_connection_it_came_from():
    saved = finished_reply([line({"delta": "hello"})], MODEL, "endpoint-1")
    assert saved["endpointId"] == "endpoint-1" and saved["model"] == MODEL
    assert "endpointId" not in finished_reply([line({"delta": "hello"})], MODEL)


def test_a_model_the_auto_pick_chose_names_its_own_connection():
    chosen = {"model": "coder:7b", "role": "code", "endpoint_id": "endpoint-2"}
    saved = finished_reply([line({"model_choice": chosen}), line({"delta": "x"})], MODEL, "endpoint-1")
    assert saved["model"] == "coder:7b" and saved["endpointId"] == "endpoint-2"


def test_a_turn_stopped_before_its_run_exists_cannot_start_a_run():
    async def scenario():
        runs = ReplyRuns()
        runs.stop_turn("u1", "turn-1")
        with pytest.raises(TurnStopped):
            runs.start("u1", "s1", 1, held_stream(asyncio.Event(), ["Hel"]), lambda r, c: None, turn_id="turn-1")
        runs.start("u1", "s1", 1, held_stream(asyncio.Event(), ["Hel"]), lambda r, c: None, turn_id="turn-2").task.cancel()
        assert runs.turn_was_stopped("u1", "turn-1") is True
        assert runs.turn_was_stopped("u2", "turn-1") is False

    asyncio.run(scenario())


def test_stopping_a_turn_cancels_the_run_started_under_it_and_places_nothing():
    async def scenario():
        runs = ReplyRuns()
        finished = []
        run = runs.start("u1", "s1", 1, held_stream(asyncio.Event(), ["Hel"]), lambda r, c: finished.append(c), turn_id="t")
        await asyncio.sleep(0)
        assert runs.stop_turn("u2", "t") is False
        assert runs.stop_turn("u1", "t") is True
        await asyncio.wait_for(asyncio.gather(run.task, return_exceptions=True), WAIT_SECONDS)
        return finished, run.finished

    assert asyncio.run(scenario()) == ([False], True)


def test_a_run_stopped_before_it_first_ran_is_still_finished_and_frees_its_slot():
    async def scenario():
        runs = ReplyRuns(max_running=1)
        run = runs.start("u1", "s1", 1, held_stream(asyncio.Event(), ["Hel"]), lambda r, c: None, turn_id="t")
        assert runs.stop_turn("u1", "t") is True
        await asyncio.wait_for(asyncio.gather(run.task, return_exceptions=True), WAIT_SECONDS)
        await asyncio.sleep(0.01)
        return run.finished, runs.start("u1", "s2", 1, held_stream(asyncio.Event(), ["x"]), lambda r, c: None)

    finished, replacement = asyncio.run(scenario())
    assert finished is True and replacement is not None


def test_a_stopped_turn_is_forgotten_after_its_keeping_time():
    now = [0.0]
    runs = ReplyRuns(clock=lambda: now[0])
    runs.stop_turn("u1", "t")
    now[0] += KEEP_STOPPED_TURNS_SECONDS + 1
    assert runs.turn_was_stopped("u1", "t") is False


def test_a_stop_is_remembered_longer_than_the_slowest_upload():
    now = [0.0]
    runs = ReplyRuns(clock=lambda: now[0])
    runs.stop_turn("u1", "t")
    now[0] += 330
    assert runs.turn_was_stopped("u1", "t") is True


def test_one_account_cannot_flush_another_accounts_remembered_stops():
    runs = ReplyRuns()
    runs.stop_turn("bob", "t-bob")
    for index in range(MAX_STOPPED_TURNS_PER_ACCOUNT * 3):
        runs.stop_turn("mallory", f"made-up-{index}")
    assert runs.turn_was_stopped("bob", "t-bob") is True
    kept = [i for i in range(MAX_STOPPED_TURNS_PER_ACCOUNT * 3) if runs.turn_was_stopped("mallory", f"made-up-{i}")]
    assert len(kept) == MAX_STOPPED_TURNS_PER_ACCOUNT
    assert kept[-1] == MAX_STOPPED_TURNS_PER_ACCOUNT * 3 - 1


def test_the_task_that_settles_a_never_started_run_is_kept_until_it_is_done():
    async def scenario():
        runs = ReplyRuns()
        run = runs.start("u1", "s1", 1, held_stream(asyncio.Event(), ["Hel"]), lambda r, c: None, turn_id="t")
        runs.stop_turn("u1", "t")
        await asyncio.gather(run.task, return_exceptions=True)
        held_while_settling = len(runs._settling)
        await asyncio.sleep(0.01)
        return held_while_settling, len(runs._settling), run.finished

    assert asyncio.run(scenario()) == (1, 0, True)


def test_a_held_chat_is_busy_until_its_reply_ends_and_cannot_be_held_twice():
    async def scenario():
        runs, release = ReplyRuns(), asyncio.Event()
        hold = runs.hold_chat("u1", "c1", "t1")
        with pytest.raises(ChatIsBusy):
            runs.hold_chat("u1", "c1")
        assert not runs.chat_is_busy("u2", "c1") and not runs.chat_is_busy("u1", "c2")
        run = runs.start("u1", "c1", 1, held_stream(release, ["a"]), lambda *_: None, turn_id="t1", hold=hold)
        assert runs.chat_is_busy("u1", "c1")
        release.set()
        await run.task
        return runs.chat_is_busy("u1", "c1")

    assert asyncio.run(scenario()) is False


def test_an_old_hold_neither_starts_a_reply_nor_frees_a_newer_one():
    async def scenario():
        runs = ReplyRuns()
        old = runs.hold_chat("u1", "c1", "t1")
        runs.stop_turn("u1", "t1")
        newer = runs.hold_chat("u1", "c1", "t2")
        runs.release_chat(old)
        assert runs.chat_is_busy("u1", "c1")
        with pytest.raises(TurnStopped):
            runs.start("u1", "c1", 1, one_part("a"), lambda *_: None, turn_id="other", hold=old)
        runs.stop_turn("u2", "t2")
        assert runs.chat_is_busy("u1", "c1")
        runs.release_chat(newer)
        return runs.chat_is_busy("u1", "c1")

    assert asyncio.run(scenario()) is False


def test_a_started_reply_gives_its_chat_hold_back_and_runs_inside_its_own_scope():
    async def scenario():
        runs, seen, ended = ReplyRuns(), [], []

        async def scoped():
            seen.append(work_scope.current.get())
            yield line({"done": True})

        hold = runs.hold_chat("u1", "c1", "t1")
        run = runs.start("u1", "c1", 1, scoped(), lambda *_: None, turn_id="t1", hold=hold)
        assert not runs._holds and work_scope.current.get() is None
        await run.task
        second = runs.hold_chat("u1", "c1", "t2")
        stopped = runs.start("u1", "c1", 1, scoped(), lambda _, completed: ended.append(completed), turn_id="t2", hold=second)
        runs.stop_turn("u1", "t2")
        await asyncio.gather(stopped.task, return_exceptions=True)
        await asyncio.sleep(0.01)
        return seen == [run.scope], ended, stopped.finished, runs.chat_is_busy("u1", "c1")

    assert asyncio.run(scenario()) == (True, [False], True, False)


async def slow_to_close(closing: asyncio.Event, let_go: asyncio.Event):
    try:
        yield line({"delta": "whole reply"})
        yield line({"done": True})
    finally:
        closing.set()
        await let_go.wait()


@pytest.mark.parametrize("ending", ["stop", "sign out", "shutdown"])
def test_a_reply_that_was_all_written_is_saved_whatever_happens_while_its_stream_closes(ending):
    async def scenario():
        runs, finished = ReplyRuns(), []
        closing, let_go = asyncio.Event(), asyncio.Event()
        reasons = ["signed out"] if ending == "sign out" else []
        run = runs.start("u1", "s1", 1, slow_to_close(closing, let_go), lambda r, completed: finished.append(completed),
                         reason_to_close=lambda: reasons[0] if reasons and closing.is_set() else "", recheck_seconds=0)
        await asyncio.wait_for(closing.wait(), WAIT_SECONDS)
        if ending == "stop":
            assert runs.stop("u1", run.id) is False
        elif ending == "shutdown":
            run.task.cancel()
        await asyncio.sleep(0.12)
        let_go.set()
        await asyncio.wait({run.task}, timeout=WAIT_SECONDS)
        await asyncio.sleep(0.02)
        return finished, finished_reply(run.chunks, MODEL), run.interrupted

    finished, saved, interrupted = asyncio.run(scenario())
    assert finished == [True] and interrupted is False
    assert saved["content"] == "whole reply"


def test_stop_does_not_replace_the_reason_a_reply_was_closed_for():
    async def scenario():
        runs = ReplyRuns()
        run = runs.start("u1", "s1", 1, held_stream(asyncio.Event(), ["Hel"]), lambda r, c: None)
        await asyncio.sleep(0)
        run.closed_because = "signed out"
        stopped = runs.stop("u1", run.id)
        run.task.cancel()
        await asyncio.wait({run.task}, timeout=WAIT_SECONDS)
        return stopped, run.stopped, [json.loads(chunk.decode()[len("data:"):]) for chunk in run.chunks]

    stopped, marked, events = asyncio.run(scenario())
    assert (stopped, marked) == (False, False)
    assert events[-1] == {"error": "signed out"}


def test_an_error_in_the_sign_in_check_does_not_end_the_watch():
    async def scenario():
        runs, answers = ReplyRuns(), [OSError("locked"), "signed out"]

        def reason():
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        run = runs.start("u1", "s1", 1, held_stream(asyncio.Event(), ["Hel"]), lambda r, c: None,
                         reason_to_close=reason, recheck_seconds=0)
        await asyncio.wait({run.task}, timeout=WAIT_SECONDS)
        return run.finished, run.closed_because

    assert asyncio.run(scenario()) == (True, "signed out")


def test_the_watch_ends_with_its_reply():
    async def scenario():
        runs = ReplyRuns()
        run = runs.start("u1", "s1", 1, one_part("done"), lambda r, c: None, reason_to_close=lambda: "",
                         recheck_seconds=WAIT_SECONDS)
        await asyncio.wait_for(run.task, WAIT_SECONDS)
        await asyncio.sleep(0.02)
        return run.watcher.cancelled()

    assert asyncio.run(scenario()) is True


def test_a_forgotten_chat_drops_its_finished_and_its_running_replies_only():
    async def scenario():
        runs, release = ReplyRuns(), asyncio.Event()
        done = runs.start("u1", "s1", 1, one_part("done"), lambda r, c: None)
        await asyncio.wait_for(done.task, WAIT_SECONDS)
        running = runs.start("u1", "s1", 1, held_stream(release, ["x"]), lambda r, c: None)
        other = runs.start("u1", "s2", 1, held_stream(release, ["x"]), lambda r, c: None)
        others = runs.start("u2", "s1", 1, held_stream(release, ["x"]), lambda r, c: None)
        await asyncio.sleep(0)
        runs.forget_session("u1", "s1")
        await asyncio.wait({running.task}, timeout=WAIT_SECONDS)
        kept = [runs._runs.get(run.id) is not None for run in (done, running, other, others)]
        release.set()
        await asyncio.wait({other.task, others.task}, timeout=WAIT_SECONDS)
        return kept, running.finished

    assert asyncio.run(scenario()) == ([False, False, True, True], True)


def test_a_finished_reply_takes_the_place_of_its_own_cut_short_note_only(tmp_path):
    store = ChatSessionStore(str(tmp_path))
    question, note = {"role": "user", "content": "q"}, {"role": "assistant", "content": "cut", "cutShort": True, "runId": "run-1"}
    reply, later = {"role": "assistant", "content": "whole"}, {"role": "user", "content": "go on"}
    cut = store.add(messages=[question, note, later])
    assert store.place_reply(cut.id, 1, reply, run_id="run-2") is False
    assert store.place_reply(cut.id, 1, reply) is False
    assert store.place_reply(cut.id, 1, reply, run_id="run-1") is True
    assert store.get(cut.id).messages == [question, reply, later]


async def never_closing(closes_in_the_end: bool):
    try:
        yield line({"delta": "whole reply"})
        yield line({"done": True})
        if not closes_in_the_end:
            await asyncio.Event().wait()
    finally:
        if closes_in_the_end:
            await asyncio.Event().wait()


@pytest.mark.parametrize("hangs_while_closing", [True, False])
@pytest.mark.parametrize("ending", ["stop", "sign out"])
def test_a_written_reply_whose_stream_never_closes_can_be_ended_and_is_kept(ending, hangs_while_closing):
    async def scenario():
        runs, finished, reasons = ReplyRuns(), [], []
        run = runs.start("u1", "s1", 1, never_closing(hangs_while_closing), lambda r, completed: finished.append(completed),
                         reason_to_close=lambda: "".join(reasons), recheck_seconds=0)
        while not run.completed:
            await asyncio.sleep(0)
        await asyncio.sleep(0.02)
        assert not run.finished
        if ending == "stop":
            runs.stop("u1", run.id)
        else:
            reasons.append("signed out")
        await asyncio.wait({run.task}, timeout=WAIT_SECONDS)
        await asyncio.sleep(0.02)
        ended = run.finished
        run.task.cancel()
        return ended, finished, [json.loads(chunk.decode()[len("data:"):]) for chunk in run.chunks]

    ended, finished, streamed = asyncio.run(scenario())
    assert ended is True and finished == [True]
    assert streamed == [{"delta": "whole reply"}, {"done": True}]


def test_a_forgotten_reply_cannot_be_replayed_while_it_is_still_closing():
    async def scenario():
        runs, closing, let_go = ReplyRuns(), asyncio.Event(), asyncio.Event()

        async def held_open():
            try:
                yield line({"delta": "private"})
                await asyncio.Event().wait()
            finally:
                closing.set()
                await let_go.wait()

        run = runs.start("u1", "s1", 1, held_open(), lambda r, c: None)
        await asyncio.sleep(0.02)
        before = runs.get("u1", run.id)
        runs.forget_session("u1", "s1")
        await asyncio.wait_for(closing.wait(), WAIT_SECONDS)
        during, still_closing = runs.get("u1", run.id), not run.finished
        let_go.set()
        await asyncio.wait({run.task}, timeout=WAIT_SECONDS)
        return before is run, during, still_closing

    assert asyncio.run(scenario()) == (True, None, True)
