import ast
import asyncio
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import access
import account_work
import agent_loop
import auth_routes
import builtin_tools
import change_hooks
import change_watch
import chat_stream
import permissions
import reply_runs
import role_routes
import routes
import task_scheduler
import test_reply_rejoin as rejoin
import time_limit
import user_data
from auth import LoginLimiter
from generation_quota import GenerationQuota
from test_reply_keeps_going import account_id, client_for, connection
from test_reply_rejoin import MODEL, signed_in, wait_for

plain_app = rejoin.app
no_test_hangs = time_limit.no_test_hangs
pytestmark = pytest.mark.usefixtures("unreadable_model_lists")

SERVER_CONFIGS = os.path.dirname(os.path.abspath(routes.__file__))
WATCHED_PAGE = {"kind": "page", "url": "https://example.com/"}
WEBHOOK = {"kind": "webhook", "field": "value"}
AUTOMATOR = sorted(permissions.EVERYONE)
A_WHILE_SECONDS = 0.3


@pytest.fixture
def app(plain_app, monkeypatch):
    plain_app.include_router(role_routes.router)
    plain_app.include_router(change_hooks.router)
    monkeypatch.setattr(change_watch, "webhook_wakes", GenerationQuota())
    monkeypatch.setattr(change_hooks, "hook_calls", GenerationQuota())
    monkeypatch.setattr(change_hooks, "bad_secret_limiter", LoginLimiter(max_failures=3))
    hashed = auth_routes.users.find_by_email("sam@example.com").password_hash
    auth_routes.users.upsert("boss@example.com", "Boss", "admin", hashed)
    role = access.custom_roles().add("Automator", AUTOMATOR)
    auth_routes.users.update(account_id(), role=role.id)
    return plain_app


@pytest.fixture
def boss(app):
    with client_for(app) as client:
        yield signed_in(client, "boss@example.com")


@pytest.fixture
def sam(app):
    with client_for(app) as client:
        yield signed_in(client, "sam@example.com")


class SlowModel:

    def __init__(self):
        self.asked = 0
        self.cancelled = 0
        self.fails = False
        self.released = threading.Event()

    async def chat(self, *args, **options):
        if self.fails:
            raise RuntimeError("model down")
        try:
            while not self.released.is_set():
                self.asked += 1
                await asyncio.sleep(0.02)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        return "done"


@pytest.fixture
def model(monkeypatch):
    slow = SlowModel()
    monkeypatch.setattr(task_scheduler, "live_runs", {})
    monkeypatch.setattr(routes.scheduler, "chat_fn", slow.chat)
    yield slow
    slow.released.set()


def make_task(sam, watch=None, schedule="daily"):
    made = sam.post("/api/tasks", json={"name": "t", "prompt": "p", "endpoint_id": connection().id, "model": MODEL,
                                        "schedule": schedule, "scheduled_time": "09:00", "watch": watch})
    assert made.status_code == 200, made.text
    return made.json()


def make_due(task_id):
    with user_data.run_as(account_id()):
        routes.tasks.update(task_id, next_run=(datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())


def tick(sam):
    sam.portal.start_task_soon(routes.scheduler._tick)


def by_hand(sam, model, monkeypatch):
    task_id = make_task(sam)["id"]
    threading.Thread(target=lambda: sam.post(f"/api/tasks/{task_id}/run"), daemon=True).start()


def by_the_timer(sam, model, monkeypatch):
    make_due(make_task(sam)["id"])
    tick(sam)


def by_an_agent(sam, model, monkeypatch):
    task_id, user_id = make_task(sam)["id"], account_id()

    async def ask():
        with user_data.run_as(user_id):
            await builtin_tools.call_builtin_tool("manage_tasks", {"action": "run_now", "task_id": task_id},
                                                  routes._tool_context())

    sam.portal.start_task_soon(ask)


def by_a_watched_page(sam, model, monkeypatch):
    values = iter(["one", "two"])

    async def fetched(watch):
        return next(values)

    monkeypatch.setattr(change_watch, "fetched_value", fetched)
    task_id = make_task(sam, WATCHED_PAGE)["id"]
    assert sam.post(f"/api/tasks/{task_id}/run").status_code == 200
    make_due(task_id)
    tick(sam)


def send(sam, task, value):
    return sam.post(task["webhook"]["path"], json={"value": value},
                    headers={"Authorization": f"Bearer {task['webhook']['secret']}"})


def by_a_webhook(sam, model, monkeypatch):
    task = make_task(sam, WEBHOOK, "webhook")
    assert send(sam, task, "one").status_code == 200
    assert send(sam, task, "two").status_code == 202
    return task["id"]


def by_a_webhook_tried_again(sam, model, monkeypatch):
    model.fails = True
    task_id = by_a_webhook(sam, model, monkeypatch)
    assert wait_for(lambda: not change_hooks.running_wakes)
    model.fails = False
    make_due(task_id)
    tick(sam)


STARTERS = {
    "routes.run_task_now": by_hand,
    "routes._run_task_as_scheduled": by_an_agent,
    "task_scheduler._run_due_task": by_the_timer,
    "task_scheduler._check_then_wake": by_a_watched_page,
    "change_hooks._start_wake": by_a_webhook,
    "task_scheduler._retry_webhook": by_a_webhook_tried_again,
}
THE_ONE_WAY = {
    "_run_task": {"task_scheduler.run_now", "task_scheduler.wake"},
    "_registered_run": {"task_scheduler._run_task"},
    "chat_fn": {"task_scheduler.__init__", "task_scheduler.run_now", "task_scheduler.wake", "task_scheduler._run_task",
                "task_scheduler.work"},
    "_task_chat_fn": {"routes."},
}


def disable(boss):
    return boss.patch(f"/api/auth/users/{account_id()}", json={"disabled": True})


def delete(boss):
    return boss.delete(f"/api/auth/users/{account_id()}")


def role_without(right):
    def change(boss):
        role_id = auth_routes.users.find_by_id(account_id()).role
        return boss.patch(f"/api/roles/{role_id}", json={"permissions": sorted(set(AUTOMATOR) - {right})})
    return change


def give_a_smaller_role(boss):
    smaller = access.custom_roles().add("Reader", ["chats.read"])
    return boss.patch(f"/api/auth/users/{account_id()}", json={"role": smaller.id})


ENDINGS = {"disabled": disable, "deleted": delete, "no chat": role_without(permissions.CHAT),
           "no automations": role_without(permissions.AUTOMATE), "smaller role": give_a_smaller_role}


@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize("starter", STARTERS)
def test_every_way_to_start_a_run_ends_with_the_account_and_its_rights(app, sam, boss, model, monkeypatch, tmp_path,
                                                                        starter, ending):
    folder = tmp_path / "users" / account_id()
    STARTERS[starter](sam, model, monkeypatch)
    assert wait_for(lambda: model.asked)
    assert ENDINGS[ending](boss).status_code == 200
    asked = model.asked
    assert model.cancelled == 1
    time.sleep(A_WHILE_SECONDS)
    assert (model.asked, task_scheduler.live_runs) == (asked, {})
    assert folder.exists() == (ending != "deleted")


def rename_the_role(boss):
    return boss.patch(f"/api/roles/{auth_routes.users.find_by_id(account_id()).role}", json={"name": "Renamed"})


@pytest.mark.parametrize("change", [rename_the_role, role_without("memory.write")])
def test_a_change_that_leaves_the_right_to_run_leaves_the_run_alone(app, sam, boss, model, monkeypatch, change):
    by_a_webhook(sam, model, monkeypatch)
    assert wait_for(lambda: model.asked)
    assert change(boss).status_code == 200
    time.sleep(0.1)
    assert model.cancelled == 0 and len(task_scheduler.live_runs) == 1


def callers_in_the_server():
    found = {}
    for name in sorted(os.listdir(SERVER_CONFIGS)):
        if not name.endswith(".py"):
            continue
        with open(os.path.join(SERVER_CONFIGS, name), encoding="utf-8") as source:
            note_callers(ast.parse(source.read()), name[:-len(".py")], "", found)
    return found


def note_callers(node, module, function, found):
    for child in ast.iter_child_nodes(node):
        inside = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
        if isinstance(child, (ast.Name, ast.Attribute)) and isinstance(child.ctx, ast.Load):
            called = child.id if isinstance(child, ast.Name) else child.attr
            found.setdefault(called, set()).add(f"{module}.{inside}")
        note_callers(child, module, inside, found)


def test_a_new_way_to_start_a_run_has_to_be_listed_here_and_go_the_one_way():
    callers = callers_in_the_server()
    callers["chat_fn"] = {caller for caller in callers["chat_fn"] if caller.startswith("task_scheduler.")}
    assert callers["run_now"] | callers["wake"] == set(STARTERS)
    assert {name: callers.get(name) for name in THE_ONE_WAY} == THE_ONE_WAY


@pytest.fixture
def real_run(app, monkeypatch):
    async def nothing_to_check(endpoint, model):
        return None

    monkeypatch.setattr(routes, "_require_listed_model_for_a_job", nothing_to_check)

    def run(tools):
        endpoint = connection()
        with user_data.run_as(account_id()):
            task = routes.tasks.add(task_scheduler.ScheduledTask(
                id="", name="t", prompt="tidy up", schedule="daily", endpoint_id=endpoint.id, model=MODEL,
                enabled_builtin_tools=tools))
            asyncio.run(routes.scheduler.run_now(task))
            return routes.task_runs.recent()[0]
    return run


def lose(right):
    role_id = auth_routes.users.find_by_id(account_id()).role
    access.custom_roles().change(role_id, None, sorted(set(AUTOMATOR) - {right}))


@pytest.mark.parametrize("right", [permissions.CHAT, permissions.AUTOMATE])
def test_the_right_is_checked_before_every_tool_call_and_every_model_call(real_run, monkeypatch, right):
    asked, used = [], []

    async def two_tool_calls(*args, **details):
        asked.append(1)
        yield "tool_calls", [{"id": f"c{number}", "name": "manage_notes", "arguments": {"action": "list"}}
                             for number in range(2)]

    async def lose_the_right_in_a_tool(name, arguments, ctx):
        used.append(name)
        lose(right)
        return "[]"

    monkeypatch.setattr(agent_loop, "stream_chat_once", two_tool_calls)
    monkeypatch.setattr(builtin_tools, "call_builtin_tool", lose_the_right_in_a_tool)
    run = real_run(["manage_notes"])
    assert (len(asked), used) == (1, ["manage_notes"])
    assert run.status == "error" and "role no longer allows" in run.output


def test_the_right_is_checked_before_a_busy_model_is_asked_again(real_run, monkeypatch):
    asked = []

    async def busy(*args):
        asked.append(1)
        yield "error", "the card is busy"

    async def lose_the_right_while_waiting(seconds):
        lose(permissions.CHAT)

    monkeypatch.setattr(chat_stream, "_stream_from", busy)
    monkeypatch.setattr(chat_stream, "is_a_busy_card", lambda payload: True)
    monkeypatch.setattr(chat_stream, "wait_for_a_busy_card", lose_the_right_while_waiting)
    run = real_run([])
    assert len(asked) == 1
    assert run.status == "error" and "role no longer allows" in run.output


def test_ending_the_runs_of_one_account_leaves_those_of_another_alone(monkeypatch):
    stopped = []

    class Live:
        def __init__(self, owner):
            self.owner = owner

        def stop(self):
            stopped.append(self.owner)

    monkeypatch.setattr(task_scheduler, "live_runs", {name: Live(name) for name in ("sam", "kim")})
    task_scheduler._stop_runs_of("sam")
    assert stopped == ["sam"]


async def until(found):
    while not found():
        await asyncio.sleep(0)


async def ordered_to_end(times):
    entered = asyncio.Event()

    async def work():
        try:
            with account_work.ending_this_task("sam"):
                entered.set()
                await asyncio.sleep(time_limit.LIMIT_SECONDS)
        except account_work.Ended as ended:
            left = asyncio.current_task().cancelling()
            async with asyncio.timeout(time_limit.LIMIT_SECONDS):
                await asyncio.sleep(0)
            return ended.change, left

    task = asyncio.ensure_future(work())
    await entered.wait()
    [open_work] = [each for each in account_work._open if each.user_id == "sam"]
    for number in range(times):
        open_work.end(f"order {number}")
    return await task


@pytest.mark.parametrize("times", [1, 2])
def test_a_request_that_was_told_to_end_can_go_on_with_its_answer(times):
    assert asyncio.run(ordered_to_end(times)) == ("order 0", 0)


@pytest.mark.parametrize("times", [1, 2])
def test_a_stream_that_was_told_to_end_leaves_its_reader_uncancelled(times):
    async def silent(started):
        started.set()
        await asyncio.sleep(time_limit.LIMIT_SECONDS)
        yield b"never"

    async def read():
        started = asyncio.Event()

        async def follow():
            parts = [part async for part in account_work.ended_with_the_account(silent(started), "sam", str.encode)]
            return parts, asyncio.current_task().cancelling()

        following = asyncio.ensure_future(follow())
        await started.wait()
        [open_work] = [each for each in account_work._open if each.user_id == "sam"]
        for number in range(times):
            open_work.end(f"order {number}")
        return await following

    assert asyncio.run(read()) == ([b"order 0"], 0)


def test_work_that_took_the_first_order_to_end_for_something_else_is_told_again(monkeypatch, caplog):
    monkeypatch.setattr(account_work, "SECONDS_TO_END_CLEANLY", 0.1)
    orders = []

    async def scenario():
        def end(reason):
            orders.append(reason)
            if len(orders) == 2:
                account_work.finish(work)

        work = account_work.begin("sam", end)
        await asyncio.to_thread(account_work.end_everything_of, "sam", account_work.PASSWORD_CHANGED)
        account_work.finish(work)

    asyncio.run(scenario())
    assert orders == [account_work.PASSWORD_CHANGED] * 2 and "did not in time" not in caplog.text


async def a_reply_that(ends_itself, happens):
    release, finished = asyncio.Event(), []

    async def source():
        yield rejoin.line({"delta": "part"})
        if ends_itself:
            yield rejoin.line({"done": True})
        await release.wait()

    runs = reply_runs.ReplyRuns()
    run = runs.start("sam", "s1", 1, source(), lambda run, completed: finished.append(completed))
    await until(lambda: len(run.chunks) == 1 + ends_itself)
    happens(runs, run)
    await until(lambda: run.finished)
    return run, finished, rejoin.events(b"".join(run.chunks).decode())[1:]


def test_a_reply_the_person_stopped_does_not_say_that_the_account_closed():
    def stopped_then_closed(runs, run):
        assert runs.stop("sam", run.id)
        runs._close_because(run, "closed")

    run, finished, said = asyncio.run(a_reply_that(False, stopped_then_closed))
    assert (run.stopped, run.closed_because, finished, said) == (True, "", [False], [{"stopped": True}])
    assert run.scope.could_not_stop == []


def test_a_reply_that_is_closed_twice_says_the_first_reason_only():
    def closed_twice(runs, run):
        runs._close_because(run, "the first reason")
        runs._close_because(run, "the second reason")

    run, finished, said = asyncio.run(a_reply_that(False, closed_twice))
    assert (run.closed_because, finished, said) == ("the first reason", [False], [{"error": "the first reason"}])
    assert run.scope.could_not_stop == ["the first reason"]


def test_a_reply_that_was_complete_when_its_account_closed_stays_complete():
    run, finished, said = asyncio.run(a_reply_that(True, lambda runs, run: runs._close_because(run, "closed")))
    assert (run.closed_because, finished, said) == ("", [True], [{"done": True}])


@pytest.mark.parametrize("closed_because, said", [("the account closed", "the account closed"),
                                                  ("", routes.reply_keeping.SIGNED_OUT_STOPPED_REPLY)])
def test_a_follower_says_why_the_reply_it_follows_was_closed(closed_because, said):
    class EndedSignIn:
        def is_current(self):
            return False

    async def chunks():
        yield b"part"

    async def followed():
        run = reply_runs.ReplyRun("r1", "sam", "s1", 1, closed_because=closed_because)
        return [part async for part in routes._while_signed_in(chunks(), EndedSignIn(), run)]

    assert asyncio.run(followed()) == [rejoin.line({"error": said})]
