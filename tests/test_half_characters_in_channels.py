import json
from types import SimpleNamespace

import pytest
from starlette import formparsers

import channel_routes
import test_channels
import writable_text
from channel_store import DAMAGED_DOCUMENT, Channel, ChannelStore, Message
from config import config
from test_channels import BEN, MODEL, PNG, account, listed, made, said, texts
from test_damaged_channels import everything_in, posted

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
app, clients, endpoint = test_channels.app, test_channels.clients, test_channels.endpoint
HALF = "a\ud800"
JSON = {"Content-Type": "application/json"}


def sent(client, method, path, body):
    return client.request(method, path, content=json.dumps(body), headers=JSON)


def is_refused(answer):
    return answer.status_code == 400 and answer.json()["detail"] == writable_text.HALF_A_CHARACTER


@pytest.mark.parametrize("field", ["name", "topic", "instructions", "model_name", "owner", "endpoint_id"])
def test_a_channel_takes_no_half_character_in_any_text(clients, field):
    ana = clients[0]
    channel = made(ana)
    before = everything_in(channel)
    assert is_refused(sent(ana, "PATCH", channel, {field: HALF}))
    assert everything_in(channel) == before and listed(ana, channel)


def test_a_model_with_half_a_character_in_its_name_shuts_nobody_out(clients, endpoint):
    ana, ben, _, _ = clients
    channel = made(ana, members=[BEN])
    before = everything_in(channel)
    body = {"model": f"{MODEL}\ud800", "model_name": "helper", "endpoint_id": endpoint.id}
    assert is_refused(sent(ana, "PATCH", channel, body))
    assert everything_in(channel) == before and listed(ben, channel)
    assert ana.delete(f"/api/auth/users/{account(BEN)}").status_code == 200


@pytest.mark.parametrize("body", [{"name": HALF}, {"name": "Plans", "topic": HALF}])
def test_no_channel_is_made_of_half_a_character(clients, body):
    assert is_refused(sent(clients[0], "POST", "/api/channels", body))
    assert ChannelStore(config.data_dir).ids() == []


@pytest.mark.parametrize("body", [{"text": HALF}, {"text": "a", "key": HALF}, {"text": "a", "files": [HALF]}])
def test_a_message_takes_no_half_character(clients, body):
    ana = clients[0]
    channel = made(ana)
    assert is_refused(posted(ana, channel, **body)) and texts(ana, channel) == []


def test_a_changed_message_and_a_mark_take_no_half_character(clients):
    ana = clients[0]
    channel = made(ana)
    said(ana, channel, "whole")
    assert is_refused(sent(ana, "PATCH", f"{channel}/messages/1", {"text": HALF})) and texts(ana, channel) == ["whole"]
    assert is_refused(sent(ana, "PUT", f"{channel}/marks", {"read": HALF}))


def test_a_file_takes_no_half_character_in_its_name(clients, monkeypatch):
    ana = clients[0]
    channel = made(ana)
    before = everything_in(channel)
    monkeypatch.setattr(formparsers, "_user_safe_decode",
                        lambda held: HALF if held == b"half.png" else held.decode("utf-8"))
    assert is_refused(ana.post(f"{channel}/files", files={"file": ("half.png", PNG, "image/png")}))
    assert everything_in(channel) == before


def test_a_text_file_with_half_a_character_in_its_name_is_posted_with_a_note(clients):
    ana = clients[0]
    answer = posted(ana, made(ana), text="look", documents=[{"name": HALF, "text": "x"}])
    assert answer.json()["message"]["documents"] == [{"name": "document", "text": DAMAGED_DOCUMENT}]


@pytest.mark.parametrize("spoil", [
    lambda opened: setattr(opened.channel, "model", HALF), lambda opened: opened.add(Message(id=0, author="b", text=HALF))])
def test_the_store_itself_writes_no_half_character(tmp_path, spoil):
    store = ChannelStore(str(tmp_path))
    channel = store.create(Channel(id="", name="Plans", owner="1" * 32))
    with pytest.raises(writable_text.UnwritableText), store.changing(channel.id) as opened:
        opened.add(Message(id=0, author="b", text="whole"))
        spoil(opened)
    assert store.get(channel.id).last_id == 0 and store.messages_in(channel, 0) == []
    assert not any("ud800" in path.read_text() for path in tmp_path.rglob("*.json"))


def test_the_check_of_the_request_is_the_check_of_the_store(monkeypatch):
    checked = []
    monkeypatch.setattr(writable_text, "require_writable", checked.append)
    channel_routes.EditBody.model_validate({"text": "a"})
    writable_text.refuse_unwritable(SimpleNamespace)
    assert checked == [{"text": "a"}, SimpleNamespace]
