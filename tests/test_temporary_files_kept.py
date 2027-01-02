import asyncio
import json
import os
import subprocess
import sys
import threading
import time

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_loop
import attachments
import channel_routes
import chat_stream
import deep_research
import documents_store
import routes
import temporary_files
import test_temporary_chats
import upload_limits
import user_data
import work_scope
from atomic_io import lock_for
from config import config
from test_steps_in_chats import GENERAL, events, login, says, sse
from test_temporary_chats import CHAT, DAY, OTHER_CHAT, SECRET, end, is_kept, make_a_document, upload

app = test_temporary_chats.app
client = test_temporary_chats.client
endpoint = test_temporary_chats.endpoint
every_tool = test_temporary_chats.every_tool
model_server = test_temporary_chats.model_server
model_answers = test_temporary_chats.model_answers
MONTH = 31 * DAY
BUSY = "it is still answering another request with different settings"
SERVER_START_SECONDS = 60


def stores_of(email="admin@example.com"):
    return routes.registry.for_user(routes.auth_routes.users.find_by_email(email).id)


def message_with(attachment_id, text="look"):
    return {"role": "user", "content": text, "attachments": [{"id": attachment_id, "kind": "image", "name": "holiday.png"}]}


def save(client, messages):
    session_id = client.post("/api/chat/sessions", json={"title": "t"}).json()["id"]
    assert client.put(f"/api/chat/sessions/{session_id}", json={"messages": messages}).status_code == 200
    return session_id


def make_new(client, messages):
    return client.post("/api/chat/sessions", json={"title": "t", "messages": messages}).json()["id"]


def ask(client, endpoint, model_answers, messages, **more):
    model_answers["answers"] = [sse(says("fine"))]
    return client.post("/api/chat_stream", json={"endpoint_id": endpoint.id, "model": GENERAL, "messages": messages, **more})


def a_made_file(client, endpoint, model_answers):
    return make_a_document(client, endpoint, model_answers, saved=False, temporary_chat=CHAT)[0]["id"]


def made_ids(client):
    return [made["id"] for made in client.get("/api/generated").json()["files"]]


@pytest.mark.parametrize("keep", [save, make_new])
def test_a_file_used_in_a_saved_chat_is_kept_like_any_other(client, endpoint, model_answers, every_tool, keep):
    picture, made = upload(client, CHAT), a_made_file(client, endpoint, model_answers)
    session_id = keep(client, [message_with(picture), {"role": "assistant", "content": f"[plan](/api/generated/{made})"}])
    assert client.delete(f"/api/chat/sessions/{session_id}").status_code == 200
    end(client, CHAT)
    routes.forget_old_temporary_files(time.time() + 2 * DAY)
    assert is_kept(client, picture) and made_ids(client) == [made]
    for address in (f"/api/attachments/{picture}", f"/api/generated/{made}"):
        assert "cache-control" not in client.get(address).headers


def test_a_question_in_a_saved_chat_wins_over_the_mark_the_page_sent(client, endpoint, model_answers, every_tool):
    picture = upload(client, CHAT)
    session_id = make_new(client, [{"role": "user", "content": "look"}])
    asked = [{"role": "user", "content": "look", "attachments": [picture]}]
    answer = ask(client, endpoint, model_answers, asked, session_id=session_id, reply_index=1,
                 temporary_chat=CHAT, temporary_attachments=[picture])
    assert answer.status_code == 200
    made = make_a_document(client, endpoint, model_answers, temporary_chat=CHAT)[0]["id"]
    end(client, CHAT)
    assert is_kept(client, picture) and made_ids(client) == [made]


def test_a_file_of_a_saved_chat_cannot_be_given_to_a_temporary_one(client, endpoint, model_answers):
    picture = upload(client)
    save(client, [message_with(picture)])
    ask(client, endpoint, model_answers, [{"role": "user", "content": "look", "attachments": [picture]}],
        temporary_chat=CHAT, temporary_attachments=[picture])
    end(client, CHAT)
    assert is_kept(client, picture)


def test_an_upload_to_the_model_server_does_not_bring_the_mark_back(client):
    picture = upload(client, CHAT)
    store = stores_of().attachment_store
    read_before = store.get(picture)
    save(client, [message_with(picture)])
    store.remember_remote_id(read_before, "http://127.0.0.1:1/v1", "r1")
    assert store.get(picture).temporary_chat == "" and store.get(picture).remote_ids


def keep_in_a_note(client, text):
    assert client.post("/api/notes", json={"title": "n", "content": text}).status_code == 200


def keep_in_memory(client, text):
    assert client.post("/api/memory", json={"text": text}).status_code == 200


def keep_in_knowledge(client, text):
    assert client.post("/api/documents", files={"file": ("n.txt", text.encode(), "text/plain")}).status_code == 200


def keep_in_a_project(client, text):
    project = client.post("/api/projects", json={"name": "p"}).json()["id"]
    assert client.post(f"/api/projects/{project}/memory", json={"text": text}).status_code == 200


@pytest.mark.parametrize("keep", [keep_in_a_note, keep_in_memory, keep_in_knowledge, keep_in_a_project])
@pytest.mark.parametrize("over", [lambda client: end(client, CHAT), lambda client: routes.forget_old_temporary_files(time.time() + 2 * DAY)])
def test_a_file_that_something_kept_points_to_stays(app, client, endpoint, model_answers, every_tool, keep, over):
    import project_routes
    app.include_router(project_routes.router)
    picture, made, other = upload(client, CHAT), a_made_file(client, endpoint, model_answers), upload(client, CHAT)
    keep(client, f"see /api/attachments/{picture} and /api/generated/{made}")
    over(client)
    assert is_kept(client, picture) and made_ids(client) == [made] and not is_kept(client, other)


def test_a_file_named_in_a_channel_stays(app, client, endpoint, model_answers, every_tool):
    app.include_router(channel_routes.router)
    made, later = a_made_file(client, endpoint, model_answers), upload(client, CHAT)
    channel = client.post("/api/channels", json={"name": "plans"}).json()["id"]
    posted = client.post(f"/api/channels/{channel}/messages", json={"text": f"see /api/generated/{made}", "key": "k1"})
    assert posted.status_code == 200, posted.text
    edited = client.patch(f"/api/channels/{channel}/messages/{posted.json()['message']['id']}", json={"text": f"/api/attachments/{later}"})
    assert edited.status_code == 200, edited.text
    end(client, CHAT)
    assert made_ids(client) == [made] and is_kept(client, later)


def test_nothing_is_removed_while_a_place_that_may_name_it_cannot_be_read(client, monkeypatch):
    picture = upload(client, CHAT)
    save(client, [{"role": "user", "content": "hi"}])
    chats = stores_of().chat_sessions.path
    os.remove(chats)
    os.mkdir(chats)
    routes.forget_old_temporary_files(time.time() + 2 * DAY)
    assert is_kept(client, picture)


def test_a_day_counts_from_the_last_use(client, endpoint, model_answers, every_tool):
    picture, made, left = upload(client, CHAT), a_made_file(client, endpoint, model_answers), upload(client, OTHER_CHAT)
    store, files = stores_of().attachment_store, stores_of().generated_files
    now = time.time()
    store.note_use(CHAT, set(), now + 20 * 3600)
    files.note_use(CHAT, set(), now + 20 * 3600)
    routes.forget_old_temporary_files(now + 30 * 3600)
    assert is_kept(client, picture) and made_ids(client) == [made] and not is_kept(client, left)
    routes.forget_old_temporary_files(now + 45 * 3600)
    assert not is_kept(client, picture) and made_ids(client) == []


def test_a_message_counts_as_use_of_every_file_of_the_chat(client, endpoint, model_answers, every_tool, monkeypatch):
    picture, made, outer = upload(client, CHAT), a_made_file(client, endpoint, model_answers), upload(client, OTHER_CHAT)
    later = time.time() + 20 * 3600
    monkeypatch.setattr(routes.temporary_files, "seconds_now", lambda: later)
    ask(client, endpoint, model_answers, [{"role": "user", "content": "q", "attachments": [outer]}], temporary_chat=CHAT)
    routes.forget_old_temporary_files(later + DAY - 60)
    assert [is_kept(client, kept) for kept in (picture, outer)] == [True, True] and made_ids(client) == [made]


@pytest.mark.parametrize("saved", [True, False])
@pytest.mark.parametrize("missing", ["", ".json"])
def test_a_question_goes_on_without_a_file_that_is_gone(client, endpoint, model_answers, saved, missing):
    gone, there = upload(client), upload(client)
    os.remove(os.path.join(stores_of().attachment_store.root, gone + missing))
    messages = [{"role": "user", "content": "first", "attachments": [gone, there]}, {"role": "assistant", "content": "ok"},
                {"role": "user", "content": "and now"}]
    place = {"session_id": make_new(client, messages), "reply_index": 3} if saved else {"temporary_chat": CHAT}
    answer = ask(client, endpoint, model_answers, messages, **place)
    assert answer.status_code == 200, answer.text
    told = events(answer)
    assert [event["files_gone"] for event in told if "files_gone" in event] == [[gone]]
    assert "fine" in "".join(event.get("delta", "") for event in told)


def test_a_question_of_no_chat_is_refused_when_its_file_is_gone(client, endpoint, model_answers):
    gone = upload(client)
    stores_of().attachment_store.remove(gone)
    answer = ask(client, endpoint, model_answers, [{"role": "user", "content": "q", "attachments": [gone]}])
    assert answer.status_code == 400 and "expired" in answer.text


def test_a_file_of_another_account_counts_as_gone_and_is_not_sent(app, client, endpoint, model_answers, monkeypatch):
    private, handed_on, expand = upload(login(app, "sam@example.com")), [], routes.expand_attachments

    async def watched(messages, *rest):
        handed_on.extend(message["attachments"] for message in messages)
        return await expand(messages, *rest)

    monkeypatch.setattr(routes, "expand_attachments", watched)
    messages = [{"role": "user", "content": "q", "attachments": [private]}]
    answer = ask(client, endpoint, model_answers, messages, temporary_chat=CHAT)
    assert answer.status_code == 200 and handed_on == [[]]
    assert [event["files_gone"] for event in events(answer) if "files_gone" in event] == [[private]]


def test_a_question_whose_files_are_all_there_says_nothing_of_it(client, endpoint, model_answers):
    answer = ask(client, endpoint, model_answers, [{"role": "user", "content": "q", "attachments": [upload(client)]}])
    assert not any("files_gone" in event for event in events(answer))


def spoil(store, **fields):
    with open(store.index_path, encoding="utf-8") as index:
        items = json.load(index)
    items.append({"id": "c" * 12, "kind": "image", "filename": "x.png", "content_type": "image/png", "source": "",
                  "created": "2020-01-01T00:00:00+00:00", "temporary_chat": CHAT, **fields})
    with open(store.index_path, "w", encoding="utf-8") as index:
        json.dump(items, index)
    data = os.path.join(store.files_dir, "c" * 12 + ".png")
    with open(data, "w", encoding="utf-8") as made:
        made.write("x")
    return data


UNREADABLE = [{"created": 5}, {"created": None}, {"created": ""}, {"created": "soon"}, {"id": 7}, {"id": "../../users"}, {"filename": 3},
              {"temporary_chat": ["a"]}, {"used": "late"}]


@pytest.mark.parametrize("fields", UNREADABLE)
def test_a_record_that_cannot_be_read_is_kept_and_stops_nobody(app, client, endpoint, model_answers, every_tool, fields):
    login(app, "sam@example.com")
    accounts = sorted(("admin@example.com", "sam@example.com"), key=lambda email: routes.auth_routes.users.find_by_email(email).id)
    first, second = (stores_of(email) for email in accounts)
    first.generated_files.add("image", "a.png", "image/png", b"x", temporary_chat=CHAT)
    data = spoil(first.generated_files, **fields)
    second.generated_files.add("image", "a.png", "image/png", b"x", temporary_chat=CHAT)
    routes.forget_old_temporary_files(time.time() + 2 * DAY)
    assert second.generated_files.list() == []
    first.generated_files.add("image", "b.png", "image/png", b"x")
    with open(first.generated_files.index_path, encoding="utf-8") as index:
        held = json.load(index)
    assert any(all(item.get(name) == value for name, value in fields.items()) for item in held) and len(held) == 2
    assert os.path.exists(data)
    assert [made.filename for made in first.generated_files.list() if made.filename == "b.png"] == ["b.png"]


@pytest.mark.parametrize("fields", [{"created": "x"}, {"created": None}, {"temporary_chat": 1}, {"used": "x"}, {"id": "other"}])
def test_an_upload_whose_record_cannot_be_read_is_kept_and_stops_nobody(client, fields):
    store = stores_of().attachment_store
    damaged, over, other = upload(client, CHAT), upload(client, CHAT), upload(client)
    path = os.path.join(store.root, damaged + ".json")
    with open(path, encoding="utf-8") as record:
        held = json.load(record)
    with open(path, "w", encoding="utf-8") as record:
        json.dump({**held, **{name: other if value == "other" else value for name, value in fields.items()}}, record)
    for remove in (lambda: store.prune(), lambda: routes.forget_old_temporary_files(time.time() + 2 * DAY)):
        remove()
        assert os.path.exists(path) and os.path.exists(store.data_path(damaged)) and is_kept(client, other)
    assert not is_kept(client, over)


def test_one_accounts_trouble_of_any_kind_does_not_stop_the_others(app, client, monkeypatch, caplog):
    login(app, "sam@example.com")
    asked = []

    def fail(store, now):
        asked.append(store.root)
        raise KeyError("odd")

    stores_of("sam@example.com")
    monkeypatch.setattr(attachments.AttachmentStore, "prune_temporary", fail)
    made = [stores_of(email).generated_files for email in ("admin@example.com", "sam@example.com")]
    for files in made:
        files.add("image", "a.png", "image/png", b"x", temporary_chat=CHAT)
    routes.forget_old_temporary_files(time.time() + 2 * DAY)
    assert len(asked) == 2 and [files.list() for files in made] == [[], []]


def test_the_hourly_round_never_touches_ordinary_files(client, endpoint, model_answers, every_tool):
    saved, made = upload(client), make_a_document(client, endpoint, model_answers)[0]["id"]
    routes.forget_old_temporary_files(time.time() + MONTH)
    assert is_kept(client, saved) and made_ids(client) == [made]
    with user_data.run_as(client.user_id):
        assert routes.attachment_store.prune(time.time() + MONTH) == 1
    assert not is_kept(client, saved) and made_ids(client) == [made]


START_AND_STOP_THE_SERVER = """
import asyncio, shutil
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
        for _ in range(100):
            if not server.routes.registry.for_user(USER).attachment_store.used_bytes():
                break
            await asyncio.sleep(0.05)

asyncio.run(start_and_stop())
"""


def test_a_started_server_runs_the_hourly_round(client, tmp_path):
    left = upload(client, CHAT)
    store = stores_of().attachment_store
    path = os.path.join(store.root, left + ".json")
    with open(path, encoding="utf-8") as record:
        held = json.load(record)
    with open(path, "w", encoding="utf-8") as record:
        json.dump({**held, "created": time.time() - 2 * DAY}, record)
    started = subprocess.run([sys.executable, "-c", START_AND_STOP_THE_SERVER.replace("USER", repr(client.user_id))], cwd=ROOT,
                             capture_output=True, text=True, env={**os.environ, "DATA_DIR": str(tmp_path)}, timeout=SERVER_START_SECONDS)
    assert started.returncode == 0, started.stderr
    assert not os.path.exists(path)


def test_a_pdf_to_read_is_held_to_the_limit_of_a_document(app, client, monkeypatch):
    monkeypatch.setattr(config, "max_document_mb", 1)
    allowed, too_much = b"x" * routes.MIB, b"x" * (routes.MIB + 1)
    sent = {size: client.post("/api/documents/read", files={"file": ("a.txt", size, "text/plain")}).status_code
            for size in (allowed, too_much)}
    assert sent == {allowed: 200, too_much: 413}
    caps = upload_limits.body_caps(config)
    assert caps["/api/documents/read"] == caps["/api/documents"] == 2 * routes.MIB


@pytest.fixture(params=[True, False])
def in_temporary_chat(request):
    token = work_scope.in_temporary_chat.set(request.param)
    yield request.param
    work_scope.in_temporary_chat.reset(token)


async def all_of(pieces):
    return [piece async for piece in pieces]


def only_an_ordinary_chat_is_quoted(caplog, in_temporary_chat):
    return (SECRET in caplog.text) is not in_temporary_chat and (work_scope.LEFT_OUT_OF_THE_LOG in caplog.text) is in_temporary_chat


def test_the_log_of_a_busy_card_leaves_out_a_temporary_chat(monkeypatch, caplog, in_temporary_chat):
    async def busy(*request):
        yield "error", f"Ollama 503: {BUSY} {SECRET}"

    async def no_wait(seconds):
        return None

    caplog.set_level("INFO")
    monkeypatch.setattr(chat_stream, "_stream_from", busy)
    monkeypatch.setattr(chat_stream, "wait_for_a_busy_card", no_wait)
    asyncio.run(all_of(chat_stream._stream_waiting_out_a_busy_card("http://127.0.0.1:1/v1", None, "m", [], None, None, None, None, None)))
    assert "the card was busy" in caplog.text and only_an_ordinary_chat_is_quoted(caplog, in_temporary_chat)


def test_the_log_of_a_main_model_that_is_down_leaves_out_a_temporary_chat(monkeypatch, caplog, in_temporary_chat):
    async def down(*request):
        yield "error", f"Ollama 500: {SECRET}"

    monkeypatch.setattr(chat_stream, "_stream_from", down)
    monkeypatch.setattr(chat_stream, "is_the_main_on_its_engine", lambda base_url, model: True)
    asyncio.run(all_of(chat_stream.stream_chat_once("http://127.0.0.1:1/v1", None, "m", [], None, None)))
    assert "before writing anything" in caplog.text and only_an_ordinary_chat_is_quoted(caplog, in_temporary_chat)


@pytest.mark.parametrize("read", ["source", "citation"])
def test_the_log_of_a_page_that_cannot_be_read_leaves_out_a_temporary_chat(monkeypatch, caplog, in_temporary_chat, read):
    async def unreadable(client, url):
        raise httpx.HTTPError(f"no answer from {url}")

    caplog.set_level("INFO")
    monkeypatch.setattr(deep_research, "_read_page", unreadable)
    address = f"https://pages.example/{SECRET}"
    if read == "citation":
        assert asyncio.run(deep_research.page_status(address, "x")) == "unreachable"
        assert "could not check a cited page: HTTPError" in caplog.text and SECRET not in caplog.text
        return
    assert asyncio.run(deep_research._fetch_page(None, address)) == ""
    assert only_an_ordinary_chat_is_quoted(caplog, in_temporary_chat)


def reply_of_the_server(chats, session_id, message):
    assert chats.place_reply(session_id, 1, message)


def answer_from_another_chat(chats, session_id, message):
    assert chats.append_message(session_id, message)


@pytest.mark.parametrize("add", [reply_of_the_server, answer_from_another_chat])
def test_a_file_named_in_a_reply_the_server_adds_to_a_saved_chat_loses_its_mark(client, endpoint, model_answers, every_tool, add):
    made, picture = a_made_file(client, endpoint, model_answers), upload(client, CHAT)
    session_id = make_new(client, [{"role": "user", "content": "hi"}])
    add(stores_of().chat_sessions, session_id, {"role": "assistant", "content": f"/api/generated/{made} /api/attachments/{picture}"})
    assert stores_of().generated_files.get(made).temporary_chat == ""
    assert stores_of().attachment_store.get(picture).temporary_chat == ""


def test_an_ordinary_file_is_written_as_the_version_before_reads_it(client):
    store, ordinary, marked = stores_of().attachment_store, upload(client), upload(client, CHAT)
    store.note_use(CHAT, set(), time.time())
    store.keep({marked})
    for kept in (ordinary, marked):
        with open(os.path.join(store.root, kept + ".json"), encoding="utf-8") as record:
            assert set(json.load(record)) == {"id", "name", "mime", "kind", "size", "created", "remote_ids"}


def account_folder():
    return stores_of().attachment_store.data_dir


def write_below(*place, text):
    path = os.path.join(routes.config.data_dir, *place)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as kept:
        kept.write(text)


def after_a_day():
    routes.forget_old_temporary_files(time.time() + 2 * DAY)


def test_a_file_named_across_two_pieces_of_a_document_stays(client, endpoint, model_answers, every_tool):
    picture, made = upload(client, CHAT), a_made_file(client, endpoint, model_answers)
    text = next(text for width in range(2000) if (text := "x" * width + f"/api/generated/{made}/api/attachments/{picture}" + "y" * 2000)
                and not any(picture in piece for piece in documents_store.split_into_chunks(text)))
    keep_in_knowledge(client, text)
    after_a_day()
    assert is_kept(client, picture) and made_ids(client) == [made]


@pytest.mark.parametrize("place", [
    ("workspace", "deep", "page.html"), (".hidden",), ("notes.json.unreadable-20270101-000000",),
    ("projects", "p1", "memory.json.unreadable-20270101-000000"), ("projects", "p1", "attachments", "x")])
def test_every_file_of_the_account_is_searched_as_bytes(client, place):
    picture, other = upload(client, CHAT), upload(client, CHAT)
    write_below(account_folder(), *place, text=b"\xff\xfe\x00" + picture.encode() + b"\x00")
    end(client, CHAT)
    assert is_kept(client, picture) and not is_kept(client, other)


def test_the_own_files_of_both_stores_locks_and_unfinished_writes_keep_nothing(client, endpoint, model_answers, every_tool):
    picture, made = upload(client, CHAT), a_made_file(client, endpoint, model_answers)
    named = f"{picture} {made}".encode()
    for place in (("attachments", "x"), ("generated", "x"), ("notes.json.lock",), (".notes.json.abc.tmp",)):
        write_below(account_folder(), *place, text=named)
    end(client, CHAT)
    assert not is_kept(client, picture) and made_ids(client) == []


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="the rights of a folder do not stop this account")
@pytest.mark.parametrize("closed", [("projects", "p1"), ("projects", "p1", "memory.json")])
def test_nothing_is_removed_while_a_folder_or_file_is_closed(client, endpoint, model_answers, every_tool, closed):
    picture, made = upload(client, CHAT), a_made_file(client, endpoint, model_answers)
    write_below(account_folder(), "projects", "p1", "memory.json", text=b"[]")
    path = os.path.join(account_folder(), *closed)
    rights = os.stat(path).st_mode
    os.chmod(path, 0)
    try:
        after_a_day()
    finally:
        os.chmod(path, rights)
    assert is_kept(client, picture) and made_ids(client) == [made]


def name_in_a_message(client, channel, text):
    return client.post(f"/api/channels/{channel}/messages", json={"text": text, "key": "k1"})


def name_in_the_topic(client, channel, text):
    return client.patch(f"/api/channels/{channel}", json={"topic": text})


def name_in_the_name(client, channel, text):
    return client.patch(f"/api/channels/{channel}", json={"name": text})


@pytest.mark.parametrize("name", [name_in_a_message, name_in_the_topic, name_in_the_name])
def test_a_file_named_in_a_channel_is_kept_and_cannot_be_marked(app, client, monkeypatch, name):
    app.include_router(channel_routes.router)
    monkeypatch.setattr(routes, "keep_files_used_in", lambda kept: None)
    picture, ordinary = upload(client, CHAT), upload(client)
    channels = [client.post("/api/channels", json={"name": made}).json()["id"] for made in ("plans", "pictures")]
    for channel, named in zip(channels, (picture, ordinary)):
        answer = name(client, channel, named)
        assert answer.status_code == 200, answer.text
    stores_of().attachment_store.give_to_temporary_chat(ordinary, CHAT)
    end(client, CHAT)
    assert is_kept(client, picture) and is_kept(client, ordinary)


def test_an_upload_to_a_channel_is_not_searched(client):
    picture = upload(client, CHAT)
    write_below("channels", "c1", "files", "u1", "x", text=picture.encode())
    end(client, CHAT)
    assert not is_kept(client, picture)


@pytest.mark.parametrize("server, tool, stays", [
    ("aa11", "add_observations", True), ("aa11", "search_nodes", False), ("bb22", "add_observations", False)])
def test_a_file_named_in_the_shared_memory_is_kept_and_cannot_be_marked(client, monkeypatch, server, tool, stays):
    picture, ordinary, told = upload(client, CHAT), upload(client), []

    async def saved(name, arguments):
        told.append(arguments)
        return "saved"

    async def allowed(*asked):
        return None

    monkeypatch.setattr(agent_loop.mcp_manager, "call_tool", saved)
    monkeypatch.setattr(agent_loop, "_refuse_mcp_call", lambda *asked: None)
    ctx = routes._tool_context()
    ctx.memory_servers = frozenset({"aa11"})
    call = {"name": f"mcp__{server}__{tool}", "arguments": {"text": [f"/api/attachments%2f{picture}", ordinary]}}
    monkeypatch.setattr(agent_loop.builtin_tools, "approve_after_untrusted_content", allowed)
    assert asyncio.run(agent_loop._call_tool(call, ctx, frozenset({server}))) == "saved" and told == [call["arguments"]]
    stores_of().attachment_store.give_to_temporary_chat(ordinary, CHAT)
    end(client, CHAT)
    assert [is_kept(client, kept) for kept in (picture, ordinary)] == [stays, stays]


def test_a_saved_chat_knows_the_shared_memory_server_too(client, endpoint, model_answers, monkeypatch, every_tool):
    monkeypatch.setattr(routes, "_keeps_memory_for_every_chat", lambda server_id: server_id == test_temporary_chats.MEMORY_SERVER)
    ctx = test_temporary_chats.context_of_a_turn(client, endpoint, monkeypatch)
    assert ctx.memory_servers == {test_temporary_chats.MEMORY_SERVER}


@pytest.mark.parametrize("before", ["/", "%2f", "%2F", "%3d", " "])
def test_an_id_is_seen_after_an_encoded_sign(before):
    assert temporary_files.file_ids_in([f"see{before}{'a1' * 16}", f"{before}{'b2' * 6}.png"]) == {"a1" * 16, "b2" * 6}


@pytest.mark.parametrize("ask_for", [
    lambda client, endpoint, answers, kept: ask(client, endpoint, answers, kept, session_id=make_new(client, kept), reply_index=1),
    lambda client, endpoint, answers, kept: name_in_a_message(
        client, client.post("/api/channels", json={"name": "plans"}).json()["id"], "hello")])
def test_files_of_something_saved_are_looked_at_beside_the_event_loop(app, client, endpoint, model_answers, monkeypatch, ask_for):
    app.include_router(channel_routes.router)
    looked, real = [], routes.keep_files_used_in

    def watched(kept):
        try:
            asyncio.get_running_loop()
            looked.append("on the loop")
        except RuntimeError:
            looked.append("beside it")
        real(kept)

    monkeypatch.setattr(routes, "keep_files_used_in", watched)
    assert ask_for(client, endpoint, model_answers, [{"role": "user", "content": "q"}]).status_code == 200
    assert looked == ["beside it"]


def both_marked(client, endpoint, model_answers):
    picture, made, stores = upload(client, CHAT), a_made_file(client, endpoint, model_answers), stores_of()
    return [(stores.attachment_store, picture, lambda: is_kept(client, picture)),
            (stores.generated_files, made, lambda: made in made_ids(client))]


@pytest.mark.parametrize("which", [0, 1])
def test_a_file_named_while_the_search_runs_is_kept(client, endpoint, model_answers, every_tool, monkeypatch, which):
    store, file_id, stays = both_marked(client, endpoint, model_answers)[which]
    keep_in_a_note(client, "first")
    real, rounds = temporary_files.ids_something_kept_names, []

    def searched(*asked):
        named = real(*asked)
        if not rounds:
            rounds.append(named)
            keep_in_a_note(client, f"see {file_id}")
        return named

    monkeypatch.setattr(temporary_files, "ids_something_kept_names", searched)
    store.end_temporary_chat(CHAT)
    assert rounds == [set()] and stays()


@pytest.mark.parametrize("which", [0, 1])
def test_a_mark_taken_off_while_the_search_runs_keeps_the_file(client, endpoint, model_answers, every_tool, monkeypatch, which):
    store, file_id, stays = both_marked(client, endpoint, model_answers)[which]
    real = temporary_files.ids_something_kept_names

    def searched(*asked):
        named = real(*asked)
        other = threading.Thread(target=store.keep, args=({file_id},), daemon=True)
        other.start()
        other.join(1)
        return named

    monkeypatch.setattr(temporary_files, "ids_something_kept_names", searched)
    store.end_temporary_chat(CHAT)
    assert stays()


def is_held(lock):
    taken = []

    def try_it():
        taken.append(lock.acquire(blocking=False))
        if taken[0]:
            lock.release()

    other = threading.Thread(target=try_it)
    other.start()
    other.join()
    return not taken[0]


@pytest.mark.parametrize("which", [0, 1])
def test_only_the_last_look_and_the_removal_hold_the_store(client, endpoint, model_answers, every_tool, monkeypatch, which):
    store, _, stays = both_marked(client, endpoint, model_answers)[which]
    lock, held = lock_for(store.root if which == 0 else store.index_path), []

    def watched(name, real):
        def noted(*asked):
            held.append((name, is_held(lock)))
            return real(*asked)
        return noted

    monkeypatch.setattr(temporary_files, "ids_something_kept_names", watched("look", temporary_files.ids_something_kept_names))
    monkeypatch.setattr(store, "_remove_all", watched("remove", store._remove_all))
    store.end_temporary_chat(CHAT)
    assert held == [("look", False), ("look", True), ("remove", True)] and not stays()


@pytest.mark.parametrize("which", [0, 1])
def test_a_file_found_in_something_kept_loses_its_mark(client, endpoint, model_answers, every_tool, which):
    store, file_id, stays = both_marked(client, endpoint, model_answers)[which]
    keep_in_a_note(client, f"see {file_id}")
    store.end_temporary_chat(CHAT)
    assert stays() and store.get(file_id).temporary_chat == ""


def test_the_start_of_the_server_spares_marked_files(client):
    picture, ordinary = upload(client, CHAT), upload(client)
    assert stores_of().attachment_store.prune(time.time() + MONTH) == 1
    assert is_kept(client, picture) and not is_kept(client, ordinary)


def test_a_file_named_while_it_is_being_marked_stays_ordinary(client, monkeypatch):
    ordinary, rounds, real = upload(client), [], attachments.ids_something_kept_names

    def searched(*asked):
        named = real(*asked)
        if not rounds:
            rounds.append(named)
            keep_in_a_note(client, f"see {ordinary}")
        return named

    monkeypatch.setattr(attachments, "ids_something_kept_names", searched)
    stores_of().attachment_store.give_to_temporary_chat(ordinary, CHAT)
    assert rounds == [set()] and stores_of().attachment_store.get(ordinary).temporary_chat == ""


def test_a_file_that_has_the_mark_already_is_not_searched_for_again(client, monkeypatch):
    picture = upload(client, CHAT)
    monkeypatch.setattr(attachments, "ids_something_kept_names", lambda *asked: pytest.fail("searched again"))
    stores_of().attachment_store.give_to_temporary_chat(picture, CHAT)
    assert stores_of().attachment_store.get(picture).temporary_chat == CHAT


def test_a_scheduled_task_knows_the_shared_memory_server_too(client, endpoint, monkeypatch, every_tool):
    handed_on = []

    async def collected(*asked, ctx, **more):
        handed_on.append(ctx.memory_servers)
        return "done"

    async def listed(*asked):
        return None

    monkeypatch.setattr(agent_loop, "run_chat_collected", collected)
    monkeypatch.setattr(routes, "_require_listed_model_for_a_job", listed)
    monkeypatch.setattr(routes, "_keeps_memory_for_every_chat", lambda server_id: server_id == "aa11")
    with user_data.run_as(routes.auth_routes.users.find_by_email("admin@example.com").id):
        asyncio.run(routes._task_chat_fn(endpoint.id, GENERAL, "hi", ["aa11", "bb22"], []))
    assert handed_on == [{"aa11"}]
