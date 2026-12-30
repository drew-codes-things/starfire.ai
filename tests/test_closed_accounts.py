import ast
import asyncio
import json
import os
import subprocess
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_loop
import auth_routes
import change_watch
import chat_context
import routes
import shell_tool
import test_reply_rejoin as rejoin
import time_limit
import user_data
from channel_store import Channel, ChannelStore
from host_sandbox import HostLimits
from test_reply_keeps_going import account_id, client_for, connection
from test_reply_rejoin import MODEL, WAIT_SECONDS, signed_in

plain_app = rejoin.app
no_test_hangs = time_limit.no_test_hangs
pytestmark = pytest.mark.usefixtures("unreadable_model_lists")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_CONFIGS = os.path.join(ROOT, "server_configs")
CLOSED = "this account was disabled or removed, so the reply was stopped"
PDF = b"%PDF-1.4 not a real one"


@pytest.fixture
def app(plain_app, monkeypatch):
    monkeypatch.setattr(routes.registry, "account_is_open", routes._is_active_account)
    hashed = auth_routes.users.find_by_email("sam@example.com").password_hash
    auth_routes.users.upsert("boss@example.com", "Boss", "admin", hashed)
    return plain_app


@pytest.fixture
def boss(app):
    with client_for(app) as client:
        yield signed_in(client, "boss@example.com")


@pytest.fixture
def sam(app):
    with client_for(app) as client:
        yield signed_in(client, "sam@example.com")


def disable(boss, user_id):
    return boss.patch(f"/api/auth/users/{user_id}", json={"disabled": True})


def delete(boss, user_id):
    return boss.delete(f"/api/auth/users/{user_id}")


both_ways_to_close = pytest.mark.parametrize("close", [disable, delete])


def files_in(folder):
    return {os.path.join(place, name) for place, folders, names in os.walk(folder) for name in [*folders, *names]}


def long_chat(sam):
    session_id = sam.post("/api/chat/sessions", json={"title": "q"}).json()["id"]
    messages = [{"role": role, "content": f"{role} {number}"}
                for number in range(chat_context.KEEP_RECENT_MESSAGES) for role in ("user", "assistant")]
    assert sam.put(f"/api/chat/sessions/{session_id}", json={"messages": messages}).status_code == 200
    return session_id


def compact(sam, endpoint):
    session_id = long_chat(sam)
    return lambda: sam.post(f"/api/chat/sessions/{session_id}/compact", json={"endpoint_id": endpoint.id, "model": MODEL})


def quick_complete(sam, endpoint):
    return lambda: sam.post("/api/quick-complete", json={"endpoint_id": endpoint.id, "model": MODEL, "prompt": "hi"})


@pytest.mark.parametrize("prepared", [compact, quick_complete])
@both_ways_to_close
def test_a_summary_or_quick_answer_ends_with_its_account_and_writes_nothing(app, sam, boss, monkeypatch, tmp_path,
                                                                            prepared, close):
    asked, release, answered = threading.Event(), threading.Event(), {}

    async def held(*args, **options):
        asked.set()
        while not release.is_set():
            await asyncio.sleep(0.02)
        return "a short text"

    monkeypatch.setattr(agent_loop, "run_chat_collected", held)
    ask, user_id = prepared(sam, connection()), account_id()
    folder = tmp_path / "users" / user_id
    asking = threading.Thread(target=lambda: answered.update(response=ask()), daemon=True)
    asking.start()
    assert asked.wait(WAIT_SECONDS)
    before = files_in(folder)
    assert close(boss, user_id).status_code == 200
    release.set()
    asking.join(WAIT_SECONDS)
    assert (answered["response"].status_code, answered["response"].json()["detail"]) == (409, CLOSED)
    assert files_in(folder) == (before if close is disable else set())


def upload(stores):
    async def chunks():
        yield b"picture"
    asyncio.run(stores.attachment_store.save("a.png", "image/png", chunks()))


def run_a_command(stores):
    workspace = os.path.join(os.path.dirname(stores.notes.path), "workspace")
    asyncio.run(shell_tool.run_shell("true", limits=HostLimits(workspace=workspace)))


WRITES = {
    "note": lambda stores: stores.notes.add(title="t", content="c"),
    "usage": lambda stores: stores.usage.record("p", MODEL, "in", "out"),
    "attachment": upload,
    "document": lambda stores: stores.documents._keep_original("d1", "a.pdf", PDF, "text", [0]),
    "generated file": lambda stores: stores.generated_files.add("image", "a.png", "image/png", b"picture"),
    "project": lambda stores: stores.projects.add("p"),
    "watch": lambda stores: change_watch.state_store(stores.tasks).update("t1", value="1"),
    "reply mark": lambda stores: routes._reply_marks(account_id_of(stores)).open("s1", "r1", 1, ""),
    "workspace": run_a_command,
}


def account_id_of(stores):
    return os.path.basename(os.path.dirname(stores.notes.path))


@pytest.mark.parametrize("write", WRITES)
@both_ways_to_close
def test_work_that_still_holds_the_stores_of_a_closed_account_makes_nothing(app, boss, tmp_path, write, close):
    user_id = account_id()
    folder, stores = tmp_path / "users" / user_id, routes.registry.for_user(user_id)
    before = files_in(folder)
    assert close(boss, user_id).status_code == 200
    with pytest.raises(OSError, match="disabled or removed"):
        WRITES[write](stores)
    assert files_in(folder) == (before if close is disable else set())


@pytest.mark.parametrize("write", WRITES)
def test_an_open_account_can_write_everywhere(app, tmp_path, write):
    user_id = account_id()
    folder, stores = tmp_path / "users" / user_id, routes.registry.for_user(user_id)
    before = files_in(folder)
    WRITES[write](stores)
    assert files_in(folder) > before


def test_a_deleted_account_cannot_open_its_stores_again(app, boss, tmp_path):
    user_id = account_id()
    routes.registry.for_user(user_id)
    assert delete(boss, user_id).status_code == 200
    with user_data.run_as(user_id), pytest.raises(OSError, match="disabled or removed"):
        routes.notes.list()
    assert not (tmp_path / "users" / user_id).exists()


def test_a_disabled_account_keeps_what_it_has_up_to_date(app, boss):
    user_id = account_id()
    stores = routes.registry.for_user(user_id)
    stores.notes.add(title="before", content="c")
    assert disable(boss, user_id).status_code == 200
    stores.notes.add(title="after", content="c")
    assert {note.title for note in stores.notes.list()} == {"before", "after"}


@pytest.mark.parametrize("login_can_be_removed", [True, False])
def test_nothing_is_made_between_removing_the_folder_and_the_login(app, boss, monkeypatch, tmp_path, login_can_be_removed):
    user_id, tried = account_id(), []
    remove_login = auth_routes.users.delete

    def write_first(deleted_id):
        with user_data.run_as(user_id), pytest.raises(OSError, match="disabled or removed"):
            routes.notes.list()
        tried.append(files_in(tmp_path / "users"))
        if not login_can_be_removed:
            raise OSError("the disk is full")
        return remove_login(deleted_id)

    routes.registry.for_user(user_id)
    monkeypatch.setattr(auth_routes.users, "delete", write_first)
    assert delete(boss, user_id).status_code == (200 if login_can_be_removed else 503)
    assert not any(user_id in path for path in tried[0])
    if not login_can_be_removed:
        routes.registry.for_user(user_id).notes.add(title="still here", content="c")


def names_called(path):
    with open(path, encoding="utf-8") as source:
        for node in ast.walk(ast.parse(source.read())):
            if isinstance(node, ast.Call):
                yield ast.unparse(node)


def test_the_stores_of_an_account_make_files_and_folders_in_one_place():
    with open(os.path.join(SERVER_CONFIGS, "user_data.py"), encoding="utf-8") as source:
        imported = [node.module for node in ast.walk(ast.parse(source.read())) if isinstance(node, ast.ImportFrom)]
    modules = [name for name in imported if os.path.isfile(os.path.join(SERVER_CONFIGS, f"{name}.py"))]
    assert len(modules) > 10
    for name in [*modules, "watch_state", "shell_tool"]:
        for call in names_called(os.path.join(SERVER_CONFIGS, f"{name}.py")):
            assert not call.startswith(("os.makedirs(", "os.mkdir(", "os.open(", "tempfile.")), (name, call)
            assert not (call.startswith("open(") and any(mode in call for mode in ("'w", "'a", "'x"))), (name, call)


START_THE_SERVER = """
import asyncio, shutil, sys
shutil.which = lambda name: name
import server

async def nothing(*args, **kwargs):
    return None

server.DEFAULT_MCP_PRESETS = []
server.settle_local_backend = nothing
for loop in (server.routes.scheduler, server.routes.email_rule_checker, server.routes.connection_health):
    loop.run_loop = nothing

async def start_and_stop():
    async with server.lifespan(server.app):
        try:
            server.routes.registry.for_user(sys.argv[1])
        except OSError as error:
            print("refused:", error)

asyncio.run(start_and_stop())
"""


def test_a_start_gives_a_channel_no_new_owner_and_clears_what_is_left_of_a_deleted_one(app, tmp_path):
    user_id = account_id()
    store = ChannelStore(str(tmp_path))
    channel = store.create(Channel(id="", name="Plans", owner="gone", members={user_id: 0}))
    store.close(store.create(Channel(id="", name="Ended", owner=user_id)).id)
    started = subprocess.run([sys.executable, "-c", START_THE_SERVER, user_id], cwd=ROOT, capture_output=True, text=True,
                             env={**os.environ, "DATA_DIR": str(tmp_path)}, timeout=time_limit.LIMIT_SECONDS)
    assert started.returncode == 0, started.stderr
    assert store.get(channel.id).owner == "gone" and os.listdir(store.root) == [channel.id]


def test_the_server_starts_with_a_disabled_account_and_makes_nothing_for_it(app, tmp_path):
    user_id = account_id()
    folder = tmp_path / "users" / user_id
    folder.mkdir(parents=True)
    (folder / "notes.json").write_text(json.dumps([]))
    auth_routes.users.update(user_id, disabled=True)
    started = subprocess.run([sys.executable, "-c", START_THE_SERVER, user_id], cwd=ROOT, capture_output=True, text=True,
                             env={**os.environ, "DATA_DIR": str(tmp_path)}, timeout=time_limit.LIMIT_SECONDS)
    assert started.returncode == 0, started.stderr
    assert "refused: this account is disabled or removed" in started.stdout
    assert files_in(folder) == {str(folder / "notes.json")}
