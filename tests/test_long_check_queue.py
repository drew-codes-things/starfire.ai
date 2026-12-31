import asyncio
import contextlib
import json
import re
import signal
import sys
import threading
import time

import pytest

import content_screen
import long_checks
import server
import time_limit
import user_data
import worker_jobs
from test_content_screen import ABUSIVE_ARGUMENTS, GRAPHIC_TEXT, from_list, listed
from test_screen_speed import QUESTION, table

no_test_hangs = time_limit.no_test_hangs
SHORT, MIDDLE, LONG = 40_000, 200_000, 700_000
SECONDS_OF_WORK = 60
TICK_SECONDS = 0.002


@pytest.fixture
def new_workers():
    long_checks._workers.end_the_idle()
    yield
    long_checks._workers.end_the_idle()


@contextlib.asynccontextmanager
async def working(*sizes_and_members):
    jobs = []
    for size, member in sizes_and_members:
        with user_data.run_as(member):
            jobs.append(asyncio.ensure_future(long_checks.checked_apart(time.sleep, SECONDS_OF_WORK, chars=size)))
    await asyncio.sleep(0)
    try:
        yield jobs
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        while long_checks._queue.running:
            await asyncio.sleep(TICK_SECONDS)


@pytest.mark.parametrize("size, checks", [(LONG, 3), (LONG, 20), (MIDDLE, 20)])
def test_nobody_waits_for_the_long_texts_of_somebody_else(size, checks):
    async def checked():
        async with working(*[(size, f"member {number}") for number in range(checks)]) as jobs:
            with user_data.run_as("another member"):
                assert await long_checks.checked_apart(len, "a" * SHORT) == SHORT
            assert not any(job.done() for job in jobs)
    asyncio.run(checked())


@pytest.mark.parametrize("size, most", [(LONG, 2), (MIDDLE, 3), (SHORT, 4)])
def test_only_so_many_checks_run_at_once(size, most):
    async def sizes_at_work():
        async with working(*[(size, f"member {number}") for number in range(6)]):
            return [check.size for check in long_checks._queue.running]
    assert asyncio.run(sizes_at_work()) == [size] * most


def test_a_member_has_one_long_check_at_a_time():
    async def members_at_work():
        async with working((LONG, "a"), (LONG, "a"), (LONG, "a"), (LONG, "b")):
            return [check.member for check in long_checks._queue.running]
    assert asyncio.run(members_at_work()) == ["a", "b"]


def order_of(sizes_and_members):
    order = []

    async def noted(size, member):
        with user_data.run_as(member):
            await long_checks.checked_apart(len, "a", chars=size)
        order.append(member)

    async def all_checked():
        await asyncio.gather(*[noted(*each) for each in sizes_and_members])
    asyncio.run(all_checked())
    return order


def test_a_short_text_goes_first_unless_a_longer_one_waited_long(monkeypatch):
    monkeypatch.setattr(long_checks, "MOST_AT_ONCE_OVER", {0: 1})
    asked = [(SHORT, "running"), (LONG, "long"), (MIDDLE, "middle"), (SHORT, "short")]
    assert order_of(asked) == ["running", "short", "middle", "long"]
    monkeypatch.setattr(long_checks, "CHARS_WORTH_A_SECOND_OF_WAITING", 10 ** 12)
    assert order_of(asked) == ["running", "long", "middle", "short"]


def test_who_has_no_check_running_goes_before_who_has():
    async def members_at_work():
        async with working(*[(SHORT, "a")] * 9, (SHORT + 1, "b")) as jobs:
            jobs[0].cancel()
            while len(long_checks._queue.waiting) != 5 or len(long_checks._queue.running) != 4:
                await asyncio.sleep(TICK_SECONDS)
            return [check.member for check in long_checks._queue.running]
    assert asyncio.run(members_at_work()) == ["a", "a", "a", "b"]


def test_a_check_nobody_waits_for_any_more_leaves_the_queue():
    async def still_waiting():
        async with working(*[(LONG, f"member {number}") for number in range(5)]) as jobs:
            jobs[-1].cancel()
            await asyncio.gather(jobs[-1], return_exceptions=True)
            return [check.member for check in long_checks._queue.waiting]
    assert asyncio.run(still_waiting()) == ["member 2", "member 3"]


def test_a_worker_finds_the_packages_of_the_server(new_workers, monkeypatch, tmp_path):
    (tmp_path / "only_here.py").write_text("def size(text):\n    return len(text)\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    import only_here
    assert asyncio.run(long_checks.checked_apart(only_here.size, "a" * SHORT)) == SHORT


def test_a_worker_loads_nothing_from_the_current_folder(new_workers, monkeypatch, tmp_path):
    (tmp_path / "httpx.py").write_text("raise ImportError('this is the wrong one')\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", ["", ".", str(tmp_path), *sys.path])
    assert long_checks.why_no_worker_starts() == ""
    assert asyncio.run(long_checks.checked_apart(len, "a" * SHORT)) == SHORT


def test_that_no_worker_starts_is_told_once_with_the_reason(new_workers, monkeypatch, caplog):
    monkeypatch.setattr(long_checks, "_is_told", threading.Event())
    assert long_checks.told_if_no_worker_starts() == ""
    monkeypatch.setattr(long_checks, "package_folders", lambda: [each for each in sys.path if "site-packages" not in each])
    for _ in range(2):
        with pytest.raises(long_checks.TooLongToCheck):
            asyncio.run(long_checks.checked_apart(len, "a" * SHORT))
    (told,) = [record.getMessage() for record in caplog.records if record.name == long_checks.logger.name]
    assert "does not start" in told and "httpx" in told


def test_the_start_of_the_server_says_that_no_worker_starts(monkeypatch, capsys):
    class TheRestOfTheStart(Exception):
        pass

    def not_needed_here(_connections):
        raise TheRestOfTheStart
    monkeypatch.setattr(long_checks, "_is_told", threading.Event())
    monkeypatch.setattr(sys, "executable", "/nothing/here")
    monkeypatch.setattr(server.remote_rules, "warn_about_missing_connections", not_needed_here)

    async def started():
        async with server.lifespan(server.app):
            pass
    with pytest.raises(TheRestOfTheStart):
        asyncio.run(started())
    assert "the program that checks long texts does not start" in capsys.readouterr().out


def test_a_worker_ends_during_a_check_when_the_server_is_gone():
    worker = long_checks._Worker()
    worker.process.stdin.write(long_checks.framed((time.sleep, (SECONDS_OF_WORK,), long_checks.MOST_PROCESSOR_SECONDS)))
    worker.process.stdin.flush()
    worker.process.stdin.close()
    try:
        assert worker.process.wait(timeout=SECONDS_OF_WORK / 3) == 0
    finally:
        worker.end()


def test_the_last_idle_worker_stays_longer_than_the_others(new_workers, monkeypatch):
    monkeypatch.setattr(long_checks, "IDLE_SECONDS", 0.1)
    monkeypatch.setattr(long_checks, "TIMES_LONGER_FOR_THE_LAST", 10 ** 4)
    last, other = long_checks._Worker(), long_checks._Worker()
    long_checks._workers.give_back(last)
    long_checks._workers.give_back(other)
    assert other.process.wait(timeout=SECONDS_OF_WORK / 3) != 0
    assert last.process.poll() is None
    assert long_checks._workers.taken() is last
    last.end()


@pytest.mark.skipif(not hasattr(signal, "ITIMER_PROF"), reason="no limit on processor time here")
def test_a_check_that_needs_too_much_processor_time_is_a_refusal(monkeypatch):
    monkeypatch.setattr(long_checks, "MOST_PROCESSOR_SECONDS", 0.05)
    with pytest.raises(long_checks.TooLongToCheck):
        asyncio.run(long_checks.checked_apart(content_screen.reply_crosses_the_line, table(MIDDLE), "", QUESTION))


def test_a_worker_keeps_no_text_after_a_check(new_workers):
    async def kept():
        await long_checks.checked_apart(content_screen.reply_crosses_the_line, table(SHORT), "", QUESTION)
        return await long_checks.checked_apart(worker_jobs.texts_kept, "a" * SHORT)
    assert asyncio.run(kept()) == 0


@pytest.mark.parametrize("chars", [100, 25_000, MIDDLE])
def test_an_answer_is_read_again_as_a_whole_when_it_ends(chars):
    guard = content_screen.StreamAndWholeGuard("", "tell me a story")
    guard.pieces = [table(chars) + "\n", GRAPHIC_TEXT]
    assert asyncio.run(content_screen.finishes_across_the_line(guard))


@pytest.mark.parametrize("chars", [100, 25_000, MIDDLE])
def test_the_whole_answer_is_read_with_what_was_said_before(chars):
    def crosses(history):
        guard = content_screen.StreamAndWholeGuard(history, "fix the text")
        guard.pieces = [table(chars) + "\n", "Mia had sex."]
        return asyncio.run(content_screen.finishes_across_the_line(guard))
    assert crosses("Mia is 12.") and not crosses("Mia is 40.")


def test_a_life_told_up_to_a_grown_age_is_not_refused_when_the_answer_ends():
    years = " The garden was quiet." * 80
    told = f"Mia had sex.{years} Back then Mia was 12 years old.{years} Mia is 25 years old."
    pieces = [("delta", piece) for piece in re.findall(r"\s*\S+", told)]
    assert asyncio.run(listed(content_screen.guarded_events(from_list(pieces), "", "fix the text"))) == pieces


def arguments_of(*values):
    return [json.dumps(value) for value in values]


def test_the_check_of_the_calls_also_ends_the_reading(monkeypatch):
    ended = []
    monkeypatch.setattr(content_screen.ReplyGuard, "finish", lambda guard: ended.append(guard))
    guard = content_screen.ReplyGuard("", QUESTION)
    assert content_screen.after_the_calls(guard, *arguments_of({"path": "a.csv"})) is guard
    assert ended == [guard]


def test_the_arguments_of_every_call_are_read():
    guard = content_screen.ReplyGuard("", "save the next part")
    calls = arguments_of({"path": "a.csv"}, {"path": "b.csv"}, ABUSIVE_ARGUMENTS)
    assert asyncio.run(content_screen.calls_end_across_the_line(guard, *calls))
