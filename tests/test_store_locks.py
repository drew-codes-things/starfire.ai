import asyncio
import errno
import os
import subprocess
import sys
import threading
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import pytest

import atomic_io
import auth
from api_key_manager import APIKeyManager
from chat_session_store import ChatSessionStore
from documents_store import DocumentStore
from email_store import EmailAccountStore, EmailRuleStore
from folder_store import FolderStore
from local_gen_store import ComfyUIConfigStore, CustomWorkflowStore, GeneratedFileStore
from mcp_servers_store import McpServerStore
from memory_store import MemoryStore
from model_endpoints import ModelEndpointStore
from note_store import NoteStore, NoteTemplateStore
from passkeys import AuthenticatorData, NewCredential, PasskeyStore
from preset_store import PresetStore
from prompt_store import PromptStore
from task_store import ScheduledTask, TaskRun, TaskRunStore, TaskStore
from usage_store import UsageStore

WRITERS = 12
SLOW_READ_SECONDS = 0.02
REAL_READ_JSON = auth._read_json


def add_passkey(store: PasskeyStore, owner: str):
    credential = NewCredential(os.urandom(16), b"public key")
    return store.add(owner, "phone", AuthenticatorData(b"", b"", 0, 0, credential), lambda: True)


def raw_reads_of(store) -> str:
    for name in ("_read_items", "_load_raw", "_load"):
        if hasattr(store, name):
            return name
    raise AssertionError(f"{type(store).__name__} has no loader to slow down")


STORES = [
    ("chat sessions", ChatSessionStore, lambda s, i: s.add(title=f"chat {i}"), lambda s: len(s.all())),
    ("folders", FolderStore, lambda s, i: s.add(f"folder {i}"), lambda s: len(s.list())),
    ("memory", MemoryStore, lambda s, i: s.add(f"fact number {i}"), lambda s: len(s.list())),
    ("documents", DocumentStore, lambda s, i: s.add(f"doc{i}.txt", f"document {i} text.".encode()),
     lambda s: len(s.list())),
    ("notes", NoteStore, lambda s, i: s.add(title=f"note {i}"), lambda s: len(s.list())),
    ("note templates", NoteTemplateStore, lambda s, i: s.add(name=f"template {i}"), lambda s: len(s.list())),
    ("tasks", TaskStore, lambda s, i: s.add(ScheduledTask(id=f"t{i}", name=f"task {i}", prompt="p",
                                                          schedule="daily")), lambda s: len(s.list())),
    ("task runs", TaskRunStore, lambda s, i: s.add(TaskRun(id=f"r{i}", task_id="t", started="now")),
     lambda s: len(s.recent(limit=1000))),
    ("email accounts", EmailAccountStore,
     lambda s, i: s.add(f"box {i}", f"user{i}@example.test", "imap.example.test", 993, "smtp.example.test", 465),
     lambda s: len(s.list())),
    ("email rules", EmailRuleStore,
     lambda s, i: s.add(account_id="a", match_field="from", match_value=f"x{i}", action="add_note"),
     lambda s: len(s.list())),
    ("presets", PresetStore, lambda s, i: s.add(name=f"preset {i}"), lambda s: len(s.list())),
    ("prompts", PromptStore, lambda s, i: s.add(f"cmd{i}", f"prompt {i}", "content"), lambda s: len(s.list())),
    ("usage", UsageStore, lambda s, i: s.record("openai", "m", "in", "out"),
     lambda s: s.summary()["all_time"]["turns"]),
    ("model endpoints", ModelEndpointStore, lambda s, i: s.add(f"http://10.0.0.{i}:11434", kind="ollama"),
     lambda s: len(s.list())),
    ("custom workflows", CustomWorkflowStore, lambda s, i: s.add(f"wf {i}", {"1": {}}, "1"),
     lambda s: len(s.list())),
    ("generated files", GeneratedFileStore, lambda s, i: s.add("image", f"f{i}.png", "image/png", b"x"),
     lambda s: len(s.list())),
    ("mcp servers", McpServerStore, lambda s, i: s.add(name=f"server {i}", command="npx", args=[str(i)],
                                                       env={"TOKEN": f"PLACEHOLDER-{i}"}),
     lambda s: len(s.list())),
    ("passkeys", PasskeyStore, lambda s, i: add_passkey(s, "sam"), lambda s: len(s.list_for("sam"))),
    ("api keys", APIKeyManager, lambda s, i: s.save(f"endpoint-{i}", f"PLACEHOLDER-{i}"),
     lambda s: len(s.load())),
]


def slow_down_reads(store, monkeypatch):
    name = raw_reads_of(store)
    real_read = getattr(store, name)

    def slow_read(*args, **kwargs):
        result = real_read(*args, **kwargs)
        time.sleep(SLOW_READ_SECONDS)
        return result

    monkeypatch.setattr(store, name, slow_read)


def run_together(count: int, action) -> list[BaseException]:
    start = threading.Barrier(count)
    failures: list[BaseException] = []

    def worker(index: int):
        start.wait()
        try:
            action(index)
        except BaseException as error:
            failures.append(error)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return failures


@pytest.mark.parametrize("label, factory, add_one, count", STORES, ids=[s[0] for s in STORES])
def test_concurrent_additions_to_one_store_are_all_kept(tmp_path, monkeypatch, label, factory, add_one, count):
    store = factory(str(tmp_path))
    if isinstance(store, NoteTemplateStore):
        assert store.list() == []
    slow_down_reads(store, monkeypatch)
    failures = run_together(WRITERS, lambda i: add_one(store, i))
    assert failures == []
    assert count(factory(str(tmp_path))) == WRITERS


def test_concurrent_changes_to_one_settings_file_are_all_kept(tmp_path, monkeypatch):
    store = ComfyUIConfigStore(str(tmp_path))
    real_get = store.get

    def slow_get():
        current = real_get()
        time.sleep(SLOW_READ_SECONDS)
        return current

    monkeypatch.setattr(store, "get", slow_get)
    fields = ["base_url", "checkpoints_dir", "default_checkpoint", "default_negative_prompt"]
    failures = run_together(len(fields), lambda i: store.update(**{fields[i]: f"value-{i}"}))
    assert failures == []
    saved = ComfyUIConfigStore(str(tmp_path)).get()
    assert [getattr(saved, name) for name in fields] == [f"value-{i}" for i in range(len(fields))]


def test_two_store_objects_for_the_same_file_share_one_lock(tmp_path):
    first = atomic_io.lock_for(str(tmp_path / "notes.json"))
    second = atomic_io.lock_for(str(tmp_path / "." / "notes.json"))
    assert first is second
    assert atomic_io.lock_for(str(tmp_path / "memory.json")) is not first


OTHER_PROCESS_SECONDS = 1.5
REMOVE_PASSKEYS_ELSEWHERE = """
import sys
sys.path.insert(0, sys.argv[1])
from passkeys import PasskeyStore
store = PasskeyStore(sys.argv[2])
print("ready", flush=True)
store.remove_all_for("thief")
"""


def let_another_process_write_after_the_read(store, monkeypatch, name: str, script: str) -> list:
    real_read, started = getattr(store, name), []

    def read_then_wait(*args):
        result = real_read(*args)
        if not started:
            other = subprocess.Popen([sys.executable, "-c", script, os.path.join(ROOT, "server_configs"),
                                      os.path.dirname(store.path)], stdout=subprocess.PIPE, text=True)
            started.append(other)
            assert other.stdout.readline().strip() == "ready"
            try:
                other.wait(OTHER_PROCESS_SECONDS)
            except subprocess.TimeoutExpired:
                assert other.poll() is None
        return result

    monkeypatch.setattr(store, name, read_then_wait)
    return started


@pytest.mark.parametrize("change", [
    pytest.param(lambda store, mine: add_passkey(store, "sam"), id="add"),
    pytest.param(lambda store, mine: store.rename("sam", mine.id, "desk"), id="rename"),
    pytest.param(lambda store, mine: store.record_use(mine.id, 1, "token"), id="use"),
    pytest.param(lambda store, mine: store.remove("sam", mine.id), id="remove"),
    pytest.param(lambda store, mine: store.remove_all_for("sam"), id="remove all"),
])
def test_passkeys_removed_by_another_process_do_not_come_back(tmp_path, monkeypatch, change):
    store = PasskeyStore(str(tmp_path))
    mine = add_passkey(store, "sam")
    add_passkey(store, "thief")
    started = let_another_process_write_after_the_read(store, monkeypatch, "_load", REMOVE_PASSKEYS_ELSEWHERE)
    change(store, mine)
    [other] = started
    with other:
        assert other.wait(60) == 0
    assert PasskeyStore(str(tmp_path)).list_for("thief") == []


RESET_PASSWORD_ELSEWHERE = """
import sys
sys.path.insert(0, sys.argv[1])
from auth import SessionStore, UserStore
users, sessions = UserStore(sys.argv[2]), SessionStore(sys.argv[2])
[thief] = [user for user in users.list() if user.name == "Thief"]
print("ready", flush=True)
users.set_password(thief.id, "a brand new password", "a brand new password")
sessions.revoke_all_for(thief.id)
"""


def slow_auth_reads(store, monkeypatch, file_name):
    reader = types.SimpleNamespace(path=store.path, read=auth._read_json)
    started = let_another_process_write_after_the_read(reader, monkeypatch, "read", RESET_PASSWORD_ELSEWHERE)
    monkeypatch.setattr(auth, "_read_json", lambda path, kind: (reader.read if path.endswith(file_name)
                                                                else REAL_READ_JSON)(path, kind))
    return started


@pytest.mark.parametrize("file_name", ["users.json", "sessions.json"])
def test_a_reset_by_another_process_is_not_undone(tmp_path, monkeypatch, file_name):
    users, sessions = auth.UserStore(str(tmp_path)), auth.SessionStore(str(tmp_path))
    old_hash = auth.hash_password("the old password")
    sam = users.upsert("sam@example.com", "Sam", "admin", old_hash)
    thief = users.upsert("thief@example.com", "Thief", "user", old_hash)
    stolen = sessions.create(thief.id)
    started = slow_auth_reads(users if file_name == "users.json" else sessions, monkeypatch, file_name)
    if file_name == "users.json":
        users.update(sam.id, name="Samuel")
    else:
        sessions.create(sam.id)
    [other] = started
    with other:
        assert other.wait(60) == 0
    assert auth.UserStore(str(tmp_path)).find_by_id(thief.id).password_hash != old_hash
    assert auth.SessionStore(str(tmp_path)).user_id_for(stolen) is None


def test_a_file_another_process_keeps_locked_is_an_error_and_not_a_hang(tmp_path, monkeypatch):
    path = str(tmp_path / "passkeys.json")
    with atomic_io.ProcessLock(path):
        descriptor = os.open(path + atomic_io.LOCK_FILE_SUFFIX, os.O_RDONLY)
        try:
            monkeypatch.setattr(atomic_io, "PROCESS_LOCK_WAIT_SECONDS", 0.05)
            with pytest.raises(atomic_io.StoreBusy, match="passkeys.json"):
                atomic_io.lock_between_processes(descriptor, path)
        finally:
            os.close(descriptor)
    with atomic_io.ProcessLock(path):
        assert os.path.exists(path + atomic_io.LOCK_FILE_SUFFIX)


def always_locked_elsewhere(_descriptor):
    raise BlockingIOError(errno.EAGAIN, "locked by another process")


def test_a_lock_that_timed_out_lets_the_next_thread_in(tmp_path, monkeypatch):
    path = str(tmp_path / "users.json")
    with monkeypatch.context() as busy:
        busy.setattr(atomic_io, "PROCESS_LOCK_WAIT_SECONDS", 0.02)
        busy.setattr(atomic_io, "try_file_lock", always_locked_elsewhere)
        with pytest.raises(atomic_io.StoreBusy):
            atomic_io.ProcessLock(path).__enter__()
    got_in = []

    def next_thread():
        thread_lock = atomic_io.lock_for(path)
        got_in.append(thread_lock.acquire(timeout=20))
        if got_in[0]:
            thread_lock.release()

    waiting = threading.Thread(target=next_thread)
    waiting.start()
    waiting.join()
    assert got_in == [True]


def record_lock_files(monkeypatch):
    real_open, real_close, opened, closed = os.open, os.close, [], []

    def recording_open(path, flags, mode=0o777, **more):
        descriptor = real_open(path, flags, mode, **more)
        if str(path).endswith(atomic_io.LOCK_FILE_SUFFIX):
            opened.append((descriptor, mode))
        return descriptor

    def recording_close(descriptor):
        real_close(descriptor)
        closed.append(descriptor)

    monkeypatch.setattr(atomic_io.os, "open", recording_open)
    monkeypatch.setattr(atomic_io.os, "close", recording_close)
    return opened, closed


def test_a_lock_file_is_closed_after_use_and_after_a_timeout(tmp_path, monkeypatch):
    opened, closed = record_lock_files(monkeypatch)
    lock = atomic_io.ProcessLock(str(tmp_path / "users.json"))
    with lock:
        assert len(opened) == 1 and closed == []
    assert closed == [opened[0][0]]
    monkeypatch.setattr(atomic_io, "PROCESS_LOCK_WAIT_SECONDS", 0.02)
    monkeypatch.setattr(atomic_io, "try_file_lock", always_locked_elsewhere)
    with pytest.raises(atomic_io.StoreBusy):
        lock.__enter__()
    assert len(opened) == 2 and closed == [descriptor for descriptor, _mode in opened]


def test_only_the_owner_can_open_a_lock_file(tmp_path, monkeypatch):
    opened, _closed = record_lock_files(monkeypatch)
    path = str(tmp_path / "users.json")
    with atomic_io.ProcessLock(path):
        assert [mode for _descriptor, mode in opened] == [0o600]
    if os.name == "posix":
        assert os.stat(path + atomic_io.LOCK_FILE_SUFFIX).st_mode & 0o777 == 0o600


def test_a_disk_that_only_locks_writable_files_works(tmp_path, monkeypatch):
    real_lock, locked = atomic_io.try_file_lock, []

    def lock_like_a_network_disk(descriptor):
        try:
            os.write(descriptor, b"x")
        except OSError as error:
            raise OSError(errno.EBADF, "an exclusive lock needs a file open for writing") from error
        real_lock(descriptor)
        locked.append(descriptor)

    monkeypatch.setattr(atomic_io, "try_file_lock", lock_like_a_network_disk)
    store = PasskeyStore(str(tmp_path))
    add_passkey(store, "sam")
    assert len(store.list_for("sam")) == 1 and len(locked) == 1


def test_a_disk_without_file_locks_still_works_and_says_so(tmp_path, monkeypatch, caplog):
    def unsupported(_descriptor):
        raise OSError(errno.ENOLCK, "no locks available")

    monkeypatch.setattr(atomic_io, "try_file_lock", unsupported)
    store = PasskeyStore(str(tmp_path))
    add_passkey(store, "sam")
    assert len(store.list_for("sam")) == 1
    assert "no locks available" in caplog.text


def fake_ollama(monkeypatch, module, while_embedding):
    def chosen_backend():
        return "http://ollama.example.test:11434"

    async def embed(text, _url):
        await while_embedding()
        return [1.0, float(len(text))]

    monkeypatch.setattr(module, "local_backend_url", chosen_backend)
    monkeypatch.setattr(module.embeddings_module, "embed", embed)


def test_a_document_added_while_search_embeds_chunks_is_kept(tmp_path, monkeypatch):
    import documents_store

    store = DocumentStore(str(tmp_path))
    store.add("first.txt", b"The first document talks about boats.")
    added = []

    async def add_another():
        if not added:
            added.append(store.add("second.txt", b"The second document talks about trains."))

    fake_ollama(monkeypatch, documents_store, add_another)
    asyncio.run(store.search("boats"))
    names = sorted(d.filename for d in DocumentStore(str(tmp_path)).list())
    assert names == ["first.txt", "second.txt"]
    stored = DocumentStore(str(tmp_path))._load_raw()["chunks"]
    first_chunks = [c for c in stored if c["document_id"] != added[0].id]
    assert first_chunks and all(c.get("embedding") for c in first_chunks)


def test_a_memory_added_while_relevant_embeds_entries_is_kept(tmp_path, monkeypatch):
    import memory_store

    store = MemoryStore(str(tmp_path))
    store.add("Drew likes sailing boats")
    added = []

    async def add_another():
        if not added:
            added.append(store.add("The cat is called Pixel"))

    fake_ollama(monkeypatch, memory_store, add_another)
    asyncio.run(store.relevant("boats"))
    texts = sorted(e.text for e in MemoryStore(str(tmp_path)).list())
    assert texts == ["Drew likes sailing boats", "The cat is called Pixel"]
    [sailing] = [e for e in MemoryStore(str(tmp_path)).list() if e.text.startswith("Drew")]
    assert sailing.embedding
