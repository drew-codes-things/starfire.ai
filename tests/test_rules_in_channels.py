import json

import pytest

import channel_routes
import plugin_store
import plugin_turn
import test_channels
import thread_routes
from channel_store import REMOVED, ChannelStore
from config import config
from plugin_file import read_plugin
from plugin_store import PluginStore
from test_channel_owners import id_of
from test_channels import (ANA, BEN, PNG, account, answers, listed, made, said, texts, upload, wait_for, with_model)
from test_damaged_channels import everything_in
from test_plugins import plugin

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
app, clients, endpoint, heard = (test_channels.app, test_channels.clients, test_channels.endpoint, test_channels.heard)
SECRET = "my card is 4111 2222"
BLOCK = {"do": "block", "pattern": "4111", "reason": "No card numbers."}
REFUSED = "Not sent. The plugin Cards stopped it: No card numbers."


def rule(*emails, name="Cards", request=(BLOCK,), reply=()):
    store = PluginStore(config.data_dir)
    held = store.add(read_plugin(json.dumps(plugin(name, request=request, reply=reply))))
    store.change(held.id, enabled=True, everyone=not emails, account_ids=[account(email) for email in emails])
    return held.id


def is_refused(answer, reason=REFUSED):
    return answer.status_code == 400 and answer.json()["detail"] == reason


def answering(monkeypatch, text):
    async def answer(*_, **__):
        return text

    monkeypatch.setattr(thread_routes, "run_chat_collected", answer)


@pytest.fixture
def shared(clients):
    return made(clients[0], members=[BEN])


@pytest.mark.parametrize("body", [
    {"text": SECRET}, {"text": f"look\n{SECRET}"}, {"text": "look", "documents": [{"name": "4111.txt", "text": "x"}]},
    {"text": "look", "documents": [{"name": "a.txt", "text": SECRET}]}])
def test_a_rule_for_everyone_stops_a_post_and_only_the_writer_hears_of_it(clients, shared, body):
    ana, ben, _, _ = clients
    said(ana, shared, "good morning")
    rule()
    before = everything_in(shared)
    assert is_refused(ben.post(f"{shared}/messages", json=body))
    assert everything_in(shared) == before and texts(ana, shared) == ["good morning"]
    assert listed(ana, shared)["unread"] == 0 and ana.get("/api/channels/search?q=4111").json()["found"] == []
    said(ben, shared, "no numbers here")


def test_a_quoted_line_is_also_read_without_its_sign(clients, shared):
    rule(request=[{**BLOCK, "pattern": "^4111"}])
    assert is_refused(clients[1].post(f"{shared}/messages", json={"text": "> 4111"}))


def test_a_rule_for_everyone_stops_a_changed_post(clients, shared):
    ana, ben, _, _ = clients
    message = said(ben, shared, "good morning")
    rule()
    assert is_refused(ben.patch(f"{shared}/messages/{message['id']}", json={"text": SECRET}))
    assert texts(ana, shared) == ["good morning"]
    assert ben.patch(f"{shared}/messages/{message['id']}", json={"text": "good evening"}).status_code == 200
    assert texts(ana, shared) == ["good evening"]


def test_a_rule_for_everyone_stops_the_name_of_a_file(clients, shared):
    ben = clients[1]
    file = {"file": ("folder/4111.png", PNG, "image/png")}
    held = ben.post(f"{shared}/files", files=file).json()["id"]
    rule(request=[{**BLOCK, "pattern": "^4111"}])
    before = everything_in(shared)
    assert is_refused(ben.post(f"{shared}/files", files=file))
    assert is_refused(ben.post(f"{shared}/messages", json={"text": "look", "files": [held]}))
    assert everything_in(shared) == before
    assert said(ben, shared, "look", files=[upload(ben, shared).json()["id"]])["files"]


def test_a_rule_for_one_account_holds_for_what_that_account_writes(clients, shared, endpoint, monkeypatch):
    ana, ben, _, _ = clients
    rule(BEN)
    with_model(ana, shared, endpoint)
    answering(monkeypatch, SECRET)
    assert is_refused(ben.post(f"{shared}/messages", json={"text": SECRET}))
    said(ana, shared, SECRET)
    said(ben, shared, "@helper what is it?")
    assert wait_for(lambda: answers(ben, shared))[0]["text"] == SECRET


def test_a_rule_for_one_account_keeps_no_words_of_others_from_the_model(clients, shared, endpoint, heard):
    ana, ben, _, _ = clients
    rule(BEN)
    with_model(ana, shared, endpoint)
    said(ana, shared, SECRET)
    said(ben, shared, "@helper what is it?")
    wait_for(lambda: answers(ben, shared))
    assert SECRET in heard[0]["messages"][0]["content"]


def test_an_answer_a_rule_stops_is_kept_from_all_and_only_who_asked_hears_why(clients, shared, endpoint, monkeypatch):
    ana, ben, _, _ = clients
    rule()
    with_model(ana, shared, endpoint)
    answering(monkeypatch, SECRET)
    said(ben, shared, "@helper what is it?")
    [told] = wait_for(lambda: answers(ben, shared))
    [seen] = answers(ana, shared)
    assert (told["state"], told["text"], told["note"]) == ("failed", "", REFUSED.rstrip("."))
    assert (seen["state"], seen["text"], seen["note"]) == ("failed", "", channel_routes.COULD_NOT_ANSWER)
    assert b"4111" not in b"".join(everything_in(shared).values())
    assert "Cards" not in ana.get(f"{shared}/export").text


def test_words_a_rule_hides_are_hidden_in_an_answer_too(clients, shared, endpoint, monkeypatch):
    ana, ben, _, _ = clients
    rule(name="Hides", request=(), reply=[{"do": "hide", "pattern": "4111"}, {"do": "add_footer", "text": "Checked."}])
    rule(BEN, name="Bens own", request=(), reply=[{"do": "hide", "pattern": "2222"}])
    with_model(ana, shared, endpoint)
    answering(monkeypatch, f"yes\n{SECRET}")
    said(ben, shared, "@helper what is it?")
    assert wait_for(lambda: answers(ana, shared))[0]["text"] == "yes\nmy card is ••• 2222"


def test_words_from_before_the_rule_do_not_go_to_the_model(clients, shared, endpoint, heard):
    ana, ben, _, _ = clients
    said(ana, shared, SECRET)
    said(ana, shared, "good morning")
    with_model(ana, shared, endpoint)
    rule()
    said(ben, shared, "@helper hello")
    wait_for(lambda: answers(ben, shared))
    [asked] = heard
    assert "4111" not in json.dumps(asked["messages"]) and "good morning" in json.dumps(asked["messages"])


def test_no_model_is_asked_when_a_rule_stops_the_instructions(clients, shared, endpoint, heard):
    ana, ben, _, _ = clients
    with_model(ana, shared, endpoint, instructions=SECRET)
    rule()
    answer = ben.post(f"{shared}/messages", json={"text": "@helper hello"}).json()
    assert (answer["model_refused"], texts(ana, shared), heard) == (REFUSED, ["@helper hello"], [])


def test_somebody_removed_while_the_rules_are_checked_does_not_ask_the_model(clients, shared, endpoint, heard, monkeypatch):
    ana, ben, _, _ = clients
    with_model(ana, shared, endpoint)
    rule()
    checked = plugin_turn.PluginRun.refusals_of

    async def checked_late(self, said_texts):
        if len(said_texts) > 1:
            with ChannelStore(config.data_dir).changing(id_of(shared)) as opened:
                opened.channel.drop_member(account(BEN), REMOVED)
                opened.channel.note_change()
        return await checked(self, said_texts)

    monkeypatch.setattr(plugin_turn.PluginRun, "refusals_of", checked_late)
    ben.post(f"{shared}/messages", json={"text": "@helper hello"})
    assert heard == []


@pytest.mark.parametrize("emails, is_held", [((), True), ((BEN,), True), ((ANA,), False)])
def test_a_rule_that_cannot_be_used_stops_what_it_would_have_checked(clients, shared, emails, is_held):
    ben = clients[1]
    held_id = rule(*emails)
    path = PluginStore(config.data_dir).path
    with open(path, encoding="utf-8") as handle:
        stored = json.load(handle)
    stored[0]["content"]["request"] = [{"do": "block", "pattern": 5}]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(stored, handle)
    answer = ben.post(f"{shared}/messages", json={"text": "good morning"})
    assert is_refused(answer, plugin_turn.UNCHECKED_MESSAGE) == is_held and (answer.status_code == 200) != is_held
    assert (held_id in plugin_store.PluginProblems(config.data_dir).all()) == is_held
