import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

import auth_routes
import channel_routes
import server
import test_channels
from atomic_io import atomic_write_json, stores_that_could_not_be_opened
from channel_store import DAMAGED_DOCUMENT, REPAIR_CHANNEL, Channel, ChannelStore, Message
from config import config
from test_channel_owners import OWNERLESS, deleted, id_of, role
from test_channels import ANA, BEN, CAM, DEE, account, filled, listed, made, said, texts, upload

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
app, clients = test_channels.app, test_channels.clients
WRONG = [
    {"id": None}, {"id": "0" * 32}, {"name": None}, {"name": ""}, {"name": ["x"]}, {"owner": None}, {"owner": ""}, {"owner": 5},
    {"topic": None}, {"open": None}, {"open": "yes"}, {"moderators": None}, {"moderators": "ab"}, {"moderators": [1]},
    {"members": None}, {"members": []}, {"members": {"a": None}}, {"members": {"a": "1"}}, {"members": {"a": True}},
    {"roles": None}, {"roles": ["user"]}, {"roles": {"user": -1}}, {"out": None}, {"out": {"a": 1}}, {"endpoint_id": None},
    {"model": 1}, {"model_name": None}, {"instructions": {}}, {"created": 0}, {"last_id": None}, {"last_id": "7"},
    {"last_id": -1}, {"last_id": 1.5}, {"change": None}, {"changes": None}, {"changes": [1]}, {"changes": [[1]]},
    {"changes": [[1, None]]}, {"last_used": None}, {"last_id": 101}, {"last_id": 10 ** 12}, {"name": "a\ud800"},
    {"topic": "\udfff"}, {"moderators": ["\ud800"]}, {"members": {"\ud800": 1}}, {"unknown": [{"\ud800": 1}]},
]
SECONDS_A_DELETION_IS_WATCHED = 0.3
NOT_AN_OBJECT = ["", "{", "null", "[]", "7", '"text"', "[" * 100_000, "1" * 5000]


def state_of(channel):
    return Path(ChannelStore(config.data_dir)._state_path(id_of(channel)))


def damaged_by(channel, change):
    path = state_of(channel)
    text = change if isinstance(change, str) else json.dumps({**json.loads(path.read_text(encoding="utf-8")), **change})
    path.write_text(text, encoding="utf-8")


def everything_in(channel):
    return {str(path): path.read_bytes() for path in state_of(channel).parent.rglob("*") if path.is_file()}


@pytest.mark.parametrize("change", [*WRONG, *NOT_AN_OBJECT], ids=lambda change: json.dumps(change)[:30])
def test_a_channel_of_any_wrong_shape_is_reported_and_only_a_deletion_sets_it_aside(tmp_path, caplog, change):
    store = ChannelStore(str(tmp_path))
    broken, whole = (store.create(Channel(id="", name=name, owner="1" * 32)) for name in ("Broken", "Whole"))
    damaged_by(broken.id, change)
    before = everything_in(broken.id)
    server.tidy_channels()
    assert [channel.id for channel in store.readable()] == [whole.id]
    assert os.path.realpath(state_of(broken.id)) in stores_that_could_not_be_opened()
    assert [channel.id for channel in store.owned_by("1" * 32)] == [whole.id]
    assert everything_in(broken.id) == before
    assert store.forget_account("2" * 32, []) == []
    [(aside, kept)] = everything_in(broken.id).items()
    assert aside.startswith(f"{state_of(broken.id)}.unreadable-") and [kept] == list(before.values())
    assert any(record.levelno == logging.ERROR and aside in record.getMessage() for record in caplog.records)
    assert [channel.id for channel in store.readable()] == [whole.id]


@pytest.mark.parametrize("change", [{"members": None}, {"owner": ""}, {"name": "\ud800"}, "{"], ids=ascii)
def test_a_damaged_channel_is_left_out_named_to_the_admin_and_stops_no_deletion(clients, change):
    ana, ben, _, _ = clients
    broken, whole = made(ana, "Broken", members=[BEN]), made(ana, "Whole", members=[BEN])
    held = upload(ben, broken).json()["id"]
    said(ben, broken, "words", files=[held])
    for path in state_of(broken).parent.rglob(f"{held}.json"):
        path.write_text(json.dumps({**json.loads(path.read_text()), "created": time.time() - 90 * 24 * 3600}), encoding="utf-8")
    damaged_by(broken, change)
    before = everything_in(broken)
    server.tidy_channels()
    assert [shown["name"] for shown in ben.get("/api/channels").json()["channels"]] == ["Whole"]
    assert ben.get("/api/channels/search?q=words").status_code == 200 and texts(ben, whole) == []
    assert ana.get(OWNERLESS).status_code == 200
    problems = [problem["file"] for problem in ana.get("/api/admin/data-problems").json()["problems"]]
    assert problems == [os.path.join("channels", id_of(broken), "channel.json")]
    assert ana.patch(f"/api/auth/users/{account(BEN)}", json={"disabled": True}).status_code == 200
    assert everything_in(broken) == before
    gone = account(BEN)
    assert ana.delete(f"/api/auth/users/{gone}").status_code == 200
    left = everything_in(broken)
    assert not any(b"words" in held or gone in path for path, held in left.items())
    [problem] = ana.get("/api/admin/data-problems").json()["problems"]
    assert problem["file"] == os.path.join("channels", id_of(broken), "channel.json") and "was moved to" in problem["problem"]


def test_an_account_whose_words_the_disk_does_not_let_go_stays_until_it_does(clients):
    ana, ben, _, dee = clients
    broken, whole = made(ana, "Broken", members=[DEE]), made(dee, "Whole", members=[BEN])
    beside = made(ana, "Beside", members=[DEE])
    for channel in (broken, whole, beside):
        said(dee, channel, "words")
    text = messages_file(broken).read_text(encoding="utf-8")
    messages_file(broken).unlink()
    messages_file(broken).mkdir()
    chosen = {"channels": {id_of(whole): account(BEN)}}
    assert ana.request("DELETE", f"/api/auth/users/{account(DEE)}", json=chosen).status_code == 503
    assert texts(ana, beside) == [""]
    messages_file(broken).rmdir()
    messages_file(broken).write_text(text, encoding="utf-8")
    assert listed(ana, broken) and ana.get("/api/admin/data-problems").json() == {"problems": []}
    assert ana.request("DELETE", f"/api/auth/users/{account(DEE)}", json=chosen).status_code == 200
    assert auth_routes.users.find_by_email(DEE) is None and auth_routes.users.find_by_email(ANA)


def messages_file(channel, number=0):
    return state_of(channel).parent / "messages" / f"{number}.json"


def with_first_message(channel, **changed):
    path = messages_file(channel)
    first, *others = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps([{**first, **changed}, *others]), encoding="utf-8")


def posted(client, channel, **body):
    return client.post(f"{channel}/messages", content=json.dumps(body), headers={"Content-Type": "application/json"})


def problems_shown_to(admin):
    listed_problems = admin.get("/api/admin/data-problems").json()["problems"]
    return {problem["file"].replace(os.sep, "/"): problem["problem"] for problem in listed_problems}


def test_only_the_damaged_document_of_a_message_is_left_out_with_a_note(clients):
    ana, ben, _, _ = clients
    channel = made(ana, members=[BEN])
    whole = {"name": "b.txt", "text": "whole"}
    noted = [{"name": "a.txt", "text": DAMAGED_DOCUMENT}, {"name": "document", "text": DAMAGED_DOCUMENT}, whole]
    answer = posted(ana, channel, text="look", documents=[{"name": "a.txt", "text": "x\ud800"}, whole])
    assert answer.status_code == 200 and answer.json()["message"]["documents"] == [noted[0], whole]
    with_first_message(channel, documents=[{"name": "a.txt", "text": "\ud800"}, {"name": "\ud800", "text": "x"}, whole])
    [shown] = ben.get(f"{channel}/messages").json()["messages"]
    assert shown["text"] == "look" and shown["documents"] == noted
    assert problems_shown_to(ana) == {}


def test_a_message_with_half_a_character_counts_as_a_damaged_file_and_is_kept_aside(clients):
    ana, ben, _, _ = clients
    channel = made(ana, members=[BEN])
    said(ana, channel, "first")
    with_first_message(channel, text="\ud800")
    before = messages_file(channel).read_bytes()
    assert texts(ben, channel) == []
    [aside] = messages_file(channel).parent.glob("0.json.unreadable-*")
    assert aside.read_bytes() == before
    assert list(problems_shown_to(ana)) == [f"channels/{id_of(channel)}/messages/0.json"]


def test_half_a_character_in_an_answer_never_reaches_the_file():
    class Run:
        chunks = [b'data: {"delta": "a\\ud83d"}', b'data: {"delta": "\\ude00 b\\ud800"}']
        stopped, closed_because = False, ""

    assert channel_routes._text_and_note(Run, True) == ("a\U0001f600 b\ufffd", "")


def test_a_channel_stays_whole_when_its_newest_messages_were_set_aside_and_removed(clients):
    ana = clients[0]
    channel = made(ana)
    filled(channel, 130)
    messages_file(channel, 1).write_text("{", encoding="utf-8")
    assert len(ana.get(f"{channel}/export").json()["messages"]) == 100 and listed(ana, channel)
    for aside in messages_file(channel).parent.glob("1.json.unreadable-*"):
        aside.unlink()
    assert said(ana, channel, "going on")["id"] == 131 and problems_shown_to(ana) == {}


def test_a_deletion_reads_only_the_message_files_that_exist(tmp_path, monkeypatch):
    store = ChannelStore(str(tmp_path))
    channel = store.create(Channel(id="", name="Plans", owner="1" * 32))
    channel.last_id = 200
    store.write_messages(channel, 1, {})
    store.write_state(channel)
    read, messages_in = [], ChannelStore.messages_in
    monkeypatch.setattr(ChannelStore, "messages_in", lambda *args: read.append(args[2]) or messages_in(*args))
    store.forget_account("2" * 32, [])
    assert read == [1]


def test_exporting_every_channel_says_which_were_left_out(clients):
    ana, ben, _, _ = clients
    broken, headless, whole = (made(ana, name, members=[BEN]) for name in ("Broken", "Headless", "Whole"))
    said(ben, headless, "words")
    assert ben.get("/api/channels/export").json()["left_out"] == []
    damaged_by(broken, "{")
    state_of(headless).unlink()
    exported = ben.get("/api/channels/export").json()
    assert [held["id"] for held in exported["channels"]] == [id_of(whole)]
    assert exported["left_out"] == [{"id": channel_id, "problem": channel_routes.LEFT_OUT_OF_EXPORT}
                                    for channel_id in sorted((id_of(broken), id_of(headless)))]


def test_only_an_admin_is_told_which_file_stops_a_deletion_and_what_to_do(clients):
    ana, ben, _, _ = clients
    broken = made(ana, "Broken", members=[CAM])
    said(ana, broken, "words")
    messages_file(broken).unlink()
    messages_file(broken).mkdir()
    for email, held in ((CAM, ["channels.use"]), (BEN, ["channels.use", "accounts.manage"])):
        ana.patch(f"/api/auth/users/{account(email)}", json={"role": role(ana, *held)})
    name = f"channels/{id_of(broken)}/messages/0.json"
    told = deleted(ana, CAM)
    assert told.status_code == 503 and "make sure starfire can read and change it" in told.json()["detail"]
    assert name in told.json()["detail"].replace(os.sep, "/") and name in problems_shown_to(ana)
    untold = deleted(ben, CAM)
    assert untold.status_code == 503 and id_of(broken) not in untold.text and "json" not in untold.json()["detail"]


def test_words_and_files_go_from_a_channel_without_its_state_and_old_uploads_too(clients):
    ana, ben, _, dee = clients
    channel = made(ana, members=[BEN, DEE])
    filled(channel, 130)
    said(dee, channel, "my own words", files=[upload(dee, channel).json()["id"]])
    said(ben, channel, "still here")
    old = upload(ben, channel).json()["id"]
    [path] = state_of(channel).parent.rglob(f"{old}.json")
    path.write_text(json.dumps({**json.loads(path.read_text()), "created": 0}), encoding="utf-8")
    state_of(channel).unlink()
    server.tidy_channels()
    assert not path.exists()
    gone = account(DEE)
    assert deleted(ana, DEE).status_code == 200
    left = b"".join(everything_in(channel).values()).decode("utf-8", "ignore")
    assert "still here" in left and "my own words" not in left and gone not in left
    assert not [path for path in state_of(channel).parent.rglob("*") if gone in str(path)]
    assert not state_of(channel).exists()


def test_an_admin_is_told_how_to_repair_a_damaged_channel(clients):
    ana = clients[0]
    broken = made(ana, "Broken")
    damaged_by(broken, "{")
    assert listed(ana, broken) is None
    assert REPAIR_CHANNEL in problems_shown_to(ana)[f"channels/{id_of(broken)}/channel.json"]


@pytest.mark.parametrize("place", ["/etc/elsewhere.json", "{data_dir}-beside/a.json"])
def test_no_file_outside_the_data_folder_is_named_when_a_deletion_stops(clients, monkeypatch, place):
    path = place.format(data_dir=os.path.realpath(config.data_dir))

    def stopped(*_):
        raise PermissionError(13, "not allowed", path)

    monkeypatch.setattr(ChannelStore, "forget_account", stopped)
    told = deleted(clients[0], CAM)
    assert told.status_code == 503 and "try again" in told.json()["detail"]
    assert "elsewhere" not in told.text and "beside" not in told.text


@pytest.mark.parametrize("change", [{"model": "\ud800"}, {"name": ""}], ids=ascii)
@pytest.mark.parametrize("is_shared", [True, False])
def test_a_damaged_channel_goes_with_its_owner_only_when_nobody_else_is_in_it(clients, change, is_shared):
    ana, ben, _, dee = clients
    broken = made(dee, "Broken", topic="my own topic", members=[BEN] if is_shared else [])
    said(dee, broken, "my own words")
    if is_shared:
        said(ben, broken, "still here")
    damaged_by(broken, change)
    assert deleted(ana, DEE).status_code == 200
    left = b"".join(everything_in(broken).values())
    assert b"my own words" not in left and (b"still here" in left) == is_shared
    assert state_of(broken).parent.exists() == is_shared


DAMAGED_MESSAGES = {
    "half a character": lambda text: text.replace("still here", "still here \\ud800"),
    "cut off": lambda text: text[:-3],
    "bytes that are no text": lambda text: text.encode().replace(b"still here again", b"still here \xff"),
    "too deep": lambda text: text[:-2] + ", " + "[" * 100_000,
    "a number that is too long": lambda text: text[:-2] + ", " + "1" * 5000 + "]",
    "an id that is no number": lambda text: text.replace('"id": 1,', '"id": "1",'),
    "a list of files that is none": lambda text: text.replace('"files": []', '"files": 5'),
}


@pytest.mark.parametrize("damage", DAMAGED_MESSAGES.values(), ids=DAMAGED_MESSAGES)
def test_the_words_of_a_deleted_account_go_from_a_damaged_message_file_too(clients, damage):
    ana, ben, cam, _ = clients
    channel = made(ana, members=[BEN, CAM])
    said(cam, channel, "first")
    said(ben, channel, "secret words", documents=[{"name": "secret.txt", "text": "secret text"}])
    said(ana, channel, "still here")
    said(ana, channel, "still here again")
    changed = damage(messages_file(channel).read_text(encoding="utf-8"))
    messages_file(channel).write_bytes(changed if isinstance(changed, bytes) else changed.encode())
    assert listed(ana, channel)
    gone = account(BEN)
    assert deleted(ana, BEN).status_code == 200
    left = b"".join(everything_in(channel).values())
    assert b"secret" not in left and gone.encode() not in left and b"still here" in left


UNREADABLE_AUTHORS = {
    "bytes that are no text": lambda text, gone: text.encode().replace(gone[:4].encode(), b"\xff\xff\xff\xff"),
    "no closing quote": lambda text, gone: text.replace(f'{gone}"', gone[:9]),
    "half of it": lambda text, gone: text.replace(gone, gone[:16]),
    "a number": lambda text, gone: text.replace(f'"{gone}"', "7"),
    "a list": lambda text, gone: text.replace(f'"{gone}"', "[]"),
    "nothing": lambda text, gone: text.replace(gone, ""),
    "no author at all": lambda text, gone: text.replace(f'"author": "{gone}",', ""),
}


DAMAGED_WHEN_WHOLE = ("a number", "a list", "no author at all")


@pytest.mark.parametrize("damage, is_cut", [*((name, True) for name in UNREADABLE_AUTHORS), *((name, False) for name in DAMAGED_WHEN_WHOLE)])
def test_words_nobody_can_be_named_for_go_from_a_damaged_file(clients, damage, is_cut):
    ana, ben, cam, _ = clients
    channel = made(ana, members=[BEN, CAM])
    said(ana, channel, "still here")
    said(cam, channel, "also here")
    said(ben, channel, "secret words", documents=[{"name": "secret.txt", "text": "secret text"}])
    said(cam, channel, "here too")
    before = messages_file(channel).read_text(encoding="utf-8")
    changed = UNREADABLE_AUTHORS[damage](before, account(BEN))
    changed = changed if isinstance(changed, bytes) else changed.encode()
    assert changed != before.encode()
    messages_file(channel).write_bytes(changed[:-1] if is_cut else changed)
    assert deleted(ana, BEN).status_code == 200
    left = b"".join(everything_in(channel).values())
    assert b"secret" not in left and all(words in left for words in (b"still here", b"also here", b"here too"))


def test_a_copy_that_was_cleaned_is_left_alone_by_the_next_deletion(clients):
    ana, ben, cam, _ = clients
    channel = made(ana, members=[BEN, CAM])
    said(ana, channel, "still here")
    said(ben, channel, "secret words")
    messages_file(channel).write_bytes(messages_file(channel).read_bytes()[:-1])
    assert deleted(ana, BEN).status_code == 200
    [aside] = messages_file(channel).parent.glob("0.json.unreadable-*")
    before = aside.stat().st_mtime_ns, aside.read_bytes()
    assert deleted(ana, CAM).status_code == 200
    assert (aside.stat().st_mtime_ns, aside.read_bytes()) == before


def with_an_old_copy_of_the_owner_alone(channel):
    state = json.loads(state_of(channel).read_text(encoding="utf-8"))
    alone = {**state, "members": {state["owner"]: 1}, "roles": {}, "out": {}, "moderators": []}
    Path(f"{state_of(channel)}.unreadable-20260101-000000-aaaa").write_text(json.dumps(alone), encoding="utf-8")


@pytest.fixture
def shared_with_an_old_copy(clients):
    _, ben, _, dee = clients
    channel = made(dee, "Plans", members=[BEN])
    with_an_old_copy_of_the_owner_alone(channel)
    said(dee, channel, "my own words")
    said(ben, channel, "still here", files=[upload(ben, channel).json()["id"]])
    return channel


@pytest.mark.parametrize("is_empty", [True, False])
def test_an_old_copy_takes_no_channel_along_whose_file_cannot_be_opened(clients, shared_with_an_old_copy, is_empty):
    channel, gone = shared_with_an_old_copy, account(DEE)
    if is_empty:
        messages_file(channel).write_text("[]", encoding="utf-8")
        shutil.rmtree(state_of(channel).parent / "files")
    kept = state_of(channel).read_bytes()
    state_of(channel).unlink()
    state_of(channel).mkdir()
    assert ChannelStore(config.data_dir).forget_account(gone, auth_routes.users.list()) == []
    state_of(channel).rmdir()
    state_of(channel).write_bytes(kept)
    assert listed(clients[1], channel) and texts(clients[1], channel) == ([] if is_empty else ["", "still here"])
    assert b"my own words" not in b"".join(everything_in(channel).values())


@pytest.mark.parametrize("trace", ["a message", "a file", "a message in a damaged file"])
def test_a_channel_without_its_file_stays_while_something_of_others_is_in_it(clients, shared_with_an_old_copy, trace):
    channel = shared_with_an_old_copy
    folder = state_of(channel).parent
    state_of(channel).unlink()
    if trace == "a file":
        messages_file(channel).write_text("[]", encoding="utf-8")
    else:
        shutil.rmtree(folder / "files")
    if trace == "a message in a damaged file":
        messages_file(channel).write_bytes(messages_file(channel).read_bytes()[:-1])
    assert deleted(clients[0], DEE).status_code == 200
    assert folder.exists() and b"my own words" not in b"".join(everything_in(channel).values())
    assert trace == "a file" or b"still here" in b"".join(everything_in(channel).values())


def test_a_channel_without_its_file_goes_with_the_only_one_who_was_in_it(clients):
    ana, _, _, dee = clients
    channel = made(dee, "Plans")
    said(dee, channel, "my own words")
    with_an_old_copy_of_the_owner_alone(channel)
    state_of(channel).unlink()
    assert deleted(ana, DEE).status_code == 200 and not state_of(channel).parent.exists()


def test_a_deletion_waits_until_a_new_channel_is_whole(tmp_path, monkeypatch):
    store = ChannelStore(str(tmp_path))
    written, deletions, waited = store.write_state, [], []

    def written_late(channel):
        deletion = threading.Thread(target=store.forget_account, args=("2" * 32, []))
        deletion.start()
        deletion.join(SECONDS_A_DELETION_IS_WATCHED)
        deletions.append(deletion)
        waited.append(deletion.is_alive())
        written(channel)

    monkeypatch.setattr(store, "write_state", written_late)
    channel = store.create(Channel(id="", name="Plans", owner="1" * 32))
    deletions[0].join()
    assert waited == [True] and store.get(channel.id).name == "Plans"


def test_a_model_answer_in_a_damaged_file_stays_without_the_account_that_asked(tmp_path):
    store = ChannelStore(str(tmp_path))
    channel = store.create(Channel(id="", name="Plans", owner="1" * 32))
    with store.changing(channel.id) as opened:
        opened.add(Message(id=0, author="2" * 32, text="question"))
        opened.add(Message(id=0, author="2" * 32, text="the answer", kind="model"))
    path = messages_file(channel.id)
    path.write_text(path.read_text()[:-1])
    store.forget_account("2" * 32, [])
    [aside] = path.parent.glob("0.json.unreadable-*")
    assert [(item["text"], item["author"]) for item in json.loads(aside.read_text())] == [("the answer", "")]


def cut_by_a_crash(client, channel, text, monkeypatch, at="write_state"):
    def crash(*_):
        raise RuntimeError("the power went out")

    with monkeypatch.context() as patched:
        patched.setattr(ChannelStore, at, crash)
        with pytest.raises(RuntimeError):
            client.post(f"{channel}/messages", json={"text": text})


@pytest.mark.parametrize("earlier", [0, 1, 100])
def test_a_post_cut_by_a_crash_goes_with_its_author(clients, monkeypatch, earlier):
    ana, ben, _, _ = clients
    channel = made(ana, members=[BEN])
    if earlier:
        filled(channel, earlier)
    cut_by_a_crash(ben, channel, "secret words", monkeypatch)
    assert b"secret words" in b"".join(everything_in(channel).values())
    before = texts(ana, channel)
    gone = account(BEN)
    assert deleted(ana, BEN).status_code == 200
    left = b"".join(everything_in(channel).values())
    assert b"secret words" not in left and gone.encode() not in left and texts(ana, channel) == before
    assert said(ana, channel, "going on")["id"] == earlier + 1


def test_a_file_a_crash_left_half_written_goes_with_the_next_deletion(clients):
    ana, ben, _, _ = clients
    channel = made(ana, members=[BEN])
    said(ana, channel, "still here")
    folder = state_of(channel).parent
    for half_written in (folder / ".channel.json.ab12.tmp", folder / "messages" / ".0.json.ab12.tmp"):
        half_written.write_text("secret words")
    assert deleted(ana, BEN).status_code == 200
    assert b"secret words" not in b"".join(everything_in(channel).values()) and texts(ana, channel) == ["still here"]


def test_the_newest_messages_are_written_first_and_the_channel_last(tmp_path, monkeypatch):
    store = ChannelStore(str(tmp_path))
    channel = store.create(Channel(id="", name="Plans", owner="1" * 32))
    with store.changing(channel.id) as opened:
        for _ in range(100):
            opened.add(Message(id=0, author="1" * 32, text="early"))
    written = []
    monkeypatch.setattr("channel_store.atomic_write_json",
                        lambda path, data: written.append(os.path.basename(path)) or atomic_write_json(path, data))
    with store.changing(channel.id) as opened:
        opened.add(Message(id=0, author="1" * 32, text="late", thread=1))
    assert written == ["1.json", "0.json", "channel.json"]


@pytest.fixture
def a_file_that_cannot_be_opened(clients):
    ana, ben, _, _ = clients
    broken, whole = made(ana, "Broken", members=[BEN]), made(ana, "Whole", members=[BEN])
    filled(broken, 130)
    said(ana, whole, "words in it")
    messages_file(broken).unlink()
    messages_file(broken).mkdir()
    return broken, whole


def test_one_file_that_cannot_be_opened_leaves_the_list_and_the_search_whole(clients, a_file_that_cannot_be_opened, caplog):
    broken, whole = a_file_that_cannot_be_opened
    ben = clients[1]
    assert {listed(ben, broken)["name"], listed(ben, whole)["name"]} == {"Broken", "Whole"}
    assert listed(ben, whole)["unread"] == 1 and id_of(broken) in caplog.text
    found = ben.get("/api/channels/search?q=words").json()
    assert [message["channel"] for message in found["found"]] == [id_of(whole)] and found["more"]


def test_an_export_says_which_channel_lacks_messages_that_could_not_be_read(clients, a_file_that_cannot_be_opened):
    broken, whole = a_file_that_cannot_be_opened
    exported = {held["id"]: held for held in clients[1].get("/api/channels/export").json()["channels"]}
    assert len(exported[id_of(broken)]["messages"]) == 30
    assert exported[id_of(broken)]["problem"] == channel_routes.MESSAGES_LEFT_OUT
    assert len(exported[id_of(whole)]["messages"]) == 1 and "problem" not in exported[id_of(whole)]


def test_news_go_on_when_a_channel_becomes_unreadable(clients):
    ana = clients[0]
    broken, whole = made(ana, "Broken"), made(ana, "Whole")
    damaged_by(broken, "{")
    known = {id_of(broken), id_of(whole)}
    told = b"".join(channel_routes._notices(set(known), known, auth_routes.users.find_by_email(ANA)))
    assert json.dumps({"gone": id_of(broken)}).encode() in told and id_of(whole).encode() in told
