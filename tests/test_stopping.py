import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_loop
import auth_routes
import chat_stream
import file_edit_tool
import host_sandbox
import reply_keeping
import routes
import time_limit
import work_scope

WAIT_SECONDS = 10
no_test_hangs = time_limit.no_test_hangs


def test_cancelling_a_command_kills_its_process_group(monkeypatch):
    killed = []

    class Silent:
        async def read(self, size):
            await asyncio.sleep(WAIT_SECONDS)

    class Process:
        stdout = Silent()

    async def spawn(*argv, **kwargs):
        return Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(host_sandbox, "_stop_group", killed.append)

    async def go():
        running = asyncio.ensure_future(host_sandbox.run_capped(["x"], None, {}, WAIT_SECONDS, 10))
        await asyncio.sleep(0.05)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running

    asyncio.run(go())
    assert len(killed) == 1


def is_running(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as stat:
            return stat.read().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


def test_cancelling_a_command_while_it_starts_ends_its_child(monkeypatch, tmp_path):
    written = tmp_path / "child"
    spawn = asyncio.create_subprocess_exec

    async def slow_to_hand_over(*argv, **settings):
        proc = await spawn(*argv, **settings)
        while not (written.exists() and written.read_text().strip()):
            await asyncio.sleep(0.01)
        handed_over.set()
        await asyncio.sleep(0.2)
        return proc

    async def go():
        running = asyncio.ensure_future(host_sandbox.run_capped(
            ["/bin/sh", "-c", f"sleep {WAIT_SECONDS} & echo $! > {written}; wait"], None, host_sandbox.scrubbed_env(),
            WAIT_SECONDS, 10))
        await handed_over.wait()
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running

    handed_over = asyncio.Event()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", slow_to_hand_over)
    asyncio.run(go())
    assert not is_running(int(written.read_text()))


@pytest.mark.parametrize("tool, waiting, warned", [
    ("manage_email", False, True), ("mcp__files__write", False, True), ("manage_email", True, False),
    ("run_shell", False, False),
])
def test_stop_says_when_a_started_tool_may_still_finish(tool, waiting, warned):
    scope = work_scope.WorkScope("w")
    scope.start_step(tool)
    scope.waiting_for_approval = waiting
    scope.stop()
    assert bool(scope.could_not_stop) is warned


def test_a_tool_that_ignores_the_stop_is_reported(monkeypatch):
    monkeypatch.setattr(agent_loop, "STOP_CONFIRM_SECONDS", 0.05)

    async def stubborn(call, ctx, usable_server_ids):
        await ctx.events.put({"working": True})
        try:
            await asyncio.sleep(WAIT_SECONDS)
        except asyncio.CancelledError:
            await asyncio.sleep(0.3)
        return "done"

    monkeypatch.setattr(agent_loop, "_call_tool", stubborn)

    class Context:
        events = asyncio.Queue()

    async def go():
        scope = work_scope.WorkScope("w")
        with work_scope.entered(scope):
            running = agent_loop._execute_tool({"name": "search_web", "arguments": {}}, Context())
            await running.__anext__()
            scope.stop()
            await running.aclose()
        return scope.could_not_stop

    assert asyncio.run(go()) == ["search_web did not stop and may still be running"]


def test_stopping_discards_an_edit_the_work_proposed(tmp_path):
    scope = work_scope.WorkScope("w")
    with work_scope.entered(scope):
        edit_id = file_edit_tool.stage(str(tmp_path / "a.txt"), "new", "diff", "owner")
    scope.stop()
    assert file_edit_tool.get_pending(edit_id, "owner") is None


def test_a_change_to_a_file_that_is_not_utf8_is_noticed(tmp_path):
    target = tmp_path / "old.txt"
    target.write_bytes("caf\u00e9".encode("latin-1"))
    edit_id = file_edit_tool.stage(str(target), "new", "diff", "owner")
    edit = file_edit_tool.get_pending(edit_id, "owner")
    assert file_edit_tool.changed_since_staged(edit) is False
    target.write_bytes("th\u00e9".encode("latin-1"))
    assert file_edit_tool.changed_since_staged(edit) is True


def test_a_file_that_appears_empty_after_the_edit_was_proposed_is_noticed(tmp_path):
    target = tmp_path / "new.txt"
    edit = file_edit_tool.get_pending(file_edit_tool.stage(str(target), "new", "diff", "owner"), "owner")
    assert file_edit_tool.changed_since_staged(edit) is False
    target.write_bytes(b"")
    assert file_edit_tool.changed_since_staged(edit) is True


def test_a_temporary_chat_ends_its_tool_when_its_page_stops_reading(monkeypatch):
    happened = []

    async def slow(call, ctx, usable_server_ids):
        happened.append("started")
        try:
            await asyncio.sleep(WAIT_SECONDS)
        except asyncio.CancelledError:
            happened.append("cancelled")
            raise

    class Context:
        events = asyncio.Queue()

    async def fake_chat(*args, **kwargs):
        async for _ in agent_loop._execute_tool({"name": "run_shell", "arguments": {}}, Context()):
            yield chat_stream._sse_line({"delta": "never"})

    monkeypatch.setattr(agent_loop, "_call_tool", slow)
    monkeypatch.setattr(routes, "stream_chat", fake_chat)
    monkeypatch.setattr(routes, "_account_may", lambda user_id, permission: True)
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    body = routes.ChatBody(endpoint_id=endpoint.id, model="general:14b", messages=[{"role": "user", "content": "hi"}])

    async def go():
        response = await routes._answer_after_the_checks(body, None, endpoint, body.model, body.messages, None, None, "",
                                                         False, reply_keeping.SignIn(auth_routes.sessions, None, None))

        async def read():
            async for _ in response.body_iterator:
                pass
        reader = asyncio.ensure_future(read())
        await asyncio.sleep(0.05)
        reader.cancel()
        await asyncio.wait({reader})
        await asyncio.sleep(0.05)
        return list(happened)

    assert asyncio.run(go()) == ["started", "cancelled"]


class FakeProcesses:
    def __init__(self, folder, monkeypatch, stubborn=()):
        self.folder = folder
        self.stubborn = stubborn
        self.killed = []
        self.mark = ""
        monkeypatch.setattr(host_sandbox, "PROC_DIR", str(folder), raising=False)
        monkeypatch.setattr(host_sandbox, "KILL_PAUSE_SECONDS", 0, raising=False)
        monkeypatch.setattr(host_sandbox.signal, "SIGKILL", 9, raising=False)
        monkeypatch.setattr(host_sandbox.os, "kill", self.kill)
        monkeypatch.setattr(host_sandbox, "_stop_group", lambda proc: None)
        monkeypatch.setattr(asyncio, "create_subprocess_exec", self.spawn)

    def add(self, pid, environ):
        (self.folder / str(pid)).mkdir(parents=True)
        (self.folder / str(pid) / "environ").write_bytes(environ)

    def kill(self, pid, sent):
        self.killed.append((pid, sent))
        if pid not in self.stubborn:
            (self.folder / str(pid) / "environ").unlink()

    async def spawn(self, *argv, env, **kwargs):
        carried = b"\0".join(f"{name}={value}".encode() for name, value in env.items())
        self.add(41, carried)
        self.add(42, b"PATH=/bin\0")

        class Quiet:
            async def read(self, size):
                await asyncio.sleep(0 if argv[0] == "leaves-one-behind" else WAIT_SECONDS)
                return b""

        class Process:
            stdout = Quiet()

            async def wait(self):
                return 0
        return Process()


def stop_command(program):
    async def go():
        scope = work_scope.WorkScope("w")
        with work_scope.entered(scope):
            running = asyncio.ensure_future(host_sandbox.run_capped([program], None, {"PATH": "/bin"}, WAIT_SECONDS, 10))
        await asyncio.sleep(0.05)
        scope.stop()
        running.cancel()
        await asyncio.wait({running})
        return scope.could_not_stop

    return asyncio.run(go())


def test_stopping_ends_a_program_the_command_moved_out_of_its_process_group(tmp_path, monkeypatch):
    processes = FakeProcesses(tmp_path / "proc", monkeypatch)
    assert stop_command("slow") == []
    assert processes.killed == [(41, 9)]


def test_stop_says_so_when_a_detached_program_will_not_end(tmp_path, monkeypatch):
    FakeProcesses(tmp_path / "proc", monkeypatch, stubborn=(41,))
    assert stop_command("slow") == [host_sandbox.MAY_STILL_RUN]


def test_stop_says_so_where_running_programs_cannot_be_listed(tmp_path, monkeypatch):
    FakeProcesses(tmp_path / "proc", monkeypatch)
    monkeypatch.setattr(host_sandbox, "PROC_DIR", str(tmp_path / "no-such-folder"))
    assert stop_command("slow") == [host_sandbox.MAY_STILL_RUN]


def test_a_program_left_behind_by_a_finished_command_is_named_when_the_work_is_stopped(tmp_path, monkeypatch):
    processes = FakeProcesses(tmp_path / "proc", monkeypatch)
    assert stop_command("leaves-one-behind") == [host_sandbox.MAY_STILL_RUN]
    assert processes.killed == []


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="needs Linux process information")
def test_a_real_detached_program_is_ended(tmp_path):
    marker = tmp_path / "made-later"

    async def go():
        scope = work_scope.WorkScope("w")
        with work_scope.entered(scope):
            running = asyncio.ensure_future(host_sandbox.run_capped(
                ["/bin/sh", "-c", f"setsid sh -c 'sleep 2; touch {marker}' & sleep 30"], None,
                host_sandbox.scrubbed_env(), WAIT_SECONDS, 10))
        await asyncio.sleep(0.5)
        scope.stop()
        running.cancel()
        await asyncio.wait({running})
        await asyncio.sleep(2.5)
        return scope.could_not_stop

    assert asyncio.run(go()) == []
    assert not marker.exists()
