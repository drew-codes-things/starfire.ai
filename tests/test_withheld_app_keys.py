import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_app_keys
from config import config
from plugin_file import read_plugin
from plugin_store import PluginStore
from test_plugins import plugin
from test_withheld_messages import BLOCK, REFUSED, SECRET, reply, user

admin = test_app_keys.admin
app = test_app_keys.app
clock = test_app_keys.clock
remote_a = test_app_keys.remote_a
servers = test_app_keys.servers


@pytest.mark.parametrize("shape", [lambda text: text, lambda text: [{"type": "text", "text": text}]], ids=["text", "parts"])
def test_an_app_key_cannot_send_it_and_leaves_it_out_of_the_next_request(app, admin, remote_a, servers, shape):
    store = PluginStore(config.data_dir)
    held = store.add(read_plugin(json.dumps(plugin("Cards", request=[BLOCK]))))
    store.change(held.id, enabled=True)
    secret = test_app_keys.make_key(admin)["key"]

    def sent(*messages):
        return test_app_keys.outside(app).post("/v1/chat/completions", headers=test_app_keys.bearer(secret), json={
            "model": test_app_keys.model_id("remote-model-a"), "messages": list(messages)})

    blocked = sent(user(shape(SECRET)))
    assert blocked.json()["choices"][0]["message"]["content"] == REFUSED
    assert servers.chats == []
    called = {"role": "assistant", "content": None,
              "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]}
    rules = {"role": "system", "content": "Be kind."}
    assert sent(rules, user(shape(SECRET)), called, {"role": "tool", "tool_call_id": "c1", "content": "4111"},
                {"role": "system", "content": "Be brief."}, user("carry on")).status_code == 200
    (body,) = servers.chats
    received = json.dumps(body, default=str)
    assert "4111" not in received and "Be kind." in received and "Be brief." in received


KEPT = [user("good morning"), reply("hello")]
CARRY_ON = user("carry on")
CALL = {"id": "c1", "type": "function", "function": {"name": "find", "arguments": json.dumps({"for": "\u0034111"})}}
KEPT_OUT = {
    "a tool result": [user("find it"), {"role": "assistant", "content": None, "tool_calls": [{**CALL, "function": {
        "name": "find", "arguments": "{}"}}]}, {"role": "tool", "tool_call_id": "c1", "content": SECRET}, reply("found")],
    "words given to a tool": [user("find it"), {"role": "assistant", "content": None, "tool_calls": [CALL]},
                              {"role": "tool", "tool_call_id": "c1", "content": "nothing"}, reply("not found")],
    "parts of text": [user([{"type": "text", "text": SECRET}]), reply("fine")],
}


def rule_is_on(**changes):
    store = PluginStore(config.data_dir)
    store.change(store.add(read_plugin(json.dumps(plugin("Cards", request=[BLOCK])))).id, enabled=True, **changes)


def sends(app, secret, *messages, **fields):
    return test_app_keys.outside(app).post("/v1/chat/completions", headers=test_app_keys.bearer(secret), json={
        "model": test_app_keys.model_id("remote-model-a"), "messages": list(messages), **fields})


@pytest.mark.parametrize("old", KEPT_OUT.values(), ids=KEPT_OUT)
def test_old_turns_of_an_app_are_checked_again(app, admin, remote_a, servers, old):
    rule_is_on()
    secret = test_app_keys.make_key(admin)["key"]
    assert sends(app, secret, *KEPT, *old, CARRY_ON).status_code == 200
    (body,) = servers.chats
    assert "4111" not in json.dumps(body, default=str) and "good morning" in json.dumps(body, default=str)


@pytest.mark.parametrize("where", ["system", "tools", "after the newest message"])
def test_what_cannot_be_left_out_stops_the_request(app, admin, remote_a, servers, where, every_model_passed_the_check):
    rule_is_on()
    secret = test_app_keys.make_key(admin)["key"]
    tool = {"type": "function", "function": {"name": "f", "description": SECRET, "parameters": {"type": "object"}}}
    messages, fields = {"system": ([{"role": "system", "content": SECRET}, CARRY_ON], {}),
                        "tools": ([CARRY_ON], {"tools": [tool]}),
                        "after the newest message": (KEPT_OUT["a tool result"][:3], {})}[where]
    answered = sends(app, secret, *messages, **fields)
    assert answered.json()["choices"][0]["message"]["content"].startswith(REFUSED)
    assert servers.chats == []


def test_an_app_is_held_to_the_rules_of_the_account_of_its_key(app, admin, remote_a, servers):
    made = test_app_keys.make_key(admin)
    rule_is_on(everyone=False, account_ids=[made["user_id"]])
    answered = sends(app, made["key"], user(SECRET))
    assert (answered.json()["choices"][0]["message"]["content"], servers.chats) == (REFUSED, [])
