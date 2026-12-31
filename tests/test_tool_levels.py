import asyncio
import ipaddress
import json
import os
import sys
import time
from contextvars import ContextVar
from types import SimpleNamespace

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import agent_loop
import app_key_api
import builtin_tools
import chat_stream
import connection_health
import deed_claims
import desktop_control
import desktop_files
import model_check_routes
import model_checks
import permissions
import remote_rules
import routes
import test_app_keys
import test_desktop_control
import user_data
from config import config
from model_activity import ModelActivity
from model_checks import CheckResult, ModelCheckStore
from test_app_keys import TOOLS, WHOLE_TOOL_CALL, make_key
from test_desktop_control import chat, login

offered = test_desktop_control.replies_begun
local = test_desktop_control.local
cloud = test_desktop_control.cloud
servers = test_app_keys.servers
clock = test_app_keys.clock
app = test_app_keys.app
admin = test_app_keys.admin
remote_a = test_app_keys.remote_a
arty_rules = test_app_keys.arty_rules

HOUSE = "house-model"
ALL_ENABLED = ["search_web", "manage_notes", "run_shell", "manage_email", "manage_tasks"]
CAREFUL_ONES = {"search_web", "manage_notes"}
CLOUD_STAND_IN = {"name": "gpt-oss:cloud", "size": 384, "digest": "sha-cloud"}


@pytest.fixture
def listed(monkeypatch):
    known = [{"name": HOUSE, "size": 5_000_000_000, "digest": "sha-one"}, dict(CLOUD_STAND_IN)]

    async def lists(endpoint, api_key_fn):
        key, name = ("models", "name") if endpoint.provider == "ollama" else ("data", "id")
        return connection_health.models_in_answer(endpoint, {key: [{**entry, name: entry["name"]} for entry in known]}), ""
    monkeypatch.setattr(connection_health, "models_or_failure", lists)
    monkeypatch.setattr(routes, "models_or_failure", lists)
    return known


def read_lists():
    asyncio.run(routes.connection_health.check_all())


def pass_the_check(endpoint, model=HOUSE, tier="full", build="sha-one", age=0.0):
    ModelCheckStore(config.data_dir).save(endpoint.id, model, CheckResult(build, tier, time.time() - age), {endpoint.id})


@pytest.fixture
def boss(app):
    return login(app, "admin@example.com")


def test_a_local_model_nothing_is_known_about_only_looks_things_up_and_asks_whatever_the_setting(boss, offered, local, listed):
    changed = boss.put("/api/approval-policy", json={"require_shell_approval": False, "require_edit_approval": False})
    assert changed.status_code == 200
    chat(boss, local.id, model=HOUSE, tools=ALL_ENABLED, enabled_mcp_servers=["files"])
    [run] = offered
    assert run.tools == CAREFUL_ONES
    assert run.ctx.asks_before_changes and run.ctx.require_shell_approval and run.ctx.require_edit_approval


def test_a_model_on_an_address_added_by_hand_is_careful_too(boss, offered, cloud, listed):
    chat(boss, cloud.id, model=HOUSE, tools=ALL_ENABLED)
    assert offered[0].tools == CAREFUL_ONES and offered[0].ctx.asks_before_changes


@pytest.mark.parametrize("address", ["https://api.openai.com/v1", "https://api.anthropic.com"])
def test_the_official_hosted_connections_keep_everything_without_a_check(boss, offered, listed, address):
    hosted = routes.endpoints.add(address, kind="api-key")
    chat(boss, hosted.id, model=HOUSE, tools=ALL_ENABLED)
    assert offered[0].tools == set(ALL_ENABLED) and not offered[0].ctx.asks_before_changes
    assert routes.checks.state_of(hosted.id, HOUSE) == ""


@pytest.mark.parametrize("name, facts", [
    ("gpt-oss:cloud", {"size": 384}), ("x-cloud", {"size": 0}), ("Arty", {}), ("arty/x", {}), ("house-70b", {}),
    ("house", {"details": {"parameter_size": "70B"}}), ("house", {"meta": {"n_params": 70_000_000_000}}), ("gpt-4o", {}),
    ("claude-opus", {})])
@pytest.mark.parametrize("address, kind", [
    ("http://192.168.50.10:11434", "ollama"), ("http://localhost:11434", "ollama"), ("https://models.example.com/v1", "api-key"),
    ("http://api.openai.com/v1", "api-key"), ("https://api.openai.com.example.net/v1", "api-key")])
def test_nothing_a_server_says_about_its_models_gives_them_a_level(app, listed, address, kind, name, facts):
    added = routes.endpoints.add(address, kind=kind)
    listed[:] = [{"name": name, "digest": "sha", **facts}]
    read_lists()
    assert routes._tool_tier(added, name) == "careful"


def test_only_the_configured_address_of_arty_makes_a_model_arty(app, listed, monkeypatch):
    listed[:] = [{"name": "Arty"}]
    arty, other = [routes.endpoints.add(address, kind="api-key") for address in ("http://192.168.50.9:8000/v1",
                                                                                 "https://flips.example.com:8000/v1")]
    read_lists()
    assert routes._tool_tier(arty, "Arty") == "careful"
    monkeypatch.setattr(config, "arty_base_url", "http://192.168.50.9:8000/v1")
    monkeypatch.setattr(remote_rules, "resolved_addresses", lambda host: frozenset({"192.168.50.9"}))
    assert routes._tool_tier(arty, "Arty") == "full"
    assert routes._tool_tier(other, "Arty") == "careful"


def test_a_passed_check_gives_everything_and_a_new_build_is_careful_again(boss, offered, local, listed):
    pass_the_check(local)
    chat(boss, local.id, model=HOUSE, tools=ALL_ENABLED)
    listed[0]["digest"] = "sha-two"
    read_lists()
    chat(boss, local.id, model=HOUSE, tools=ALL_ENABLED)
    assert offered[0].tools == set(ALL_ENABLED) and not offered[0].ctx.asks_before_changes
    assert offered[1].tools == CAREFUL_ONES


def test_the_servers_parameter_count_lowers_a_model_whose_name_promises_more(boss, offered, local, listed):
    listed[0].update(name="house-70b", details={"parameter_size": "0.8B"})
    chat(boss, local.id, model="house-70b", tools=ALL_ENABLED)
    assert offered[0].tools is None


def test_a_bigger_model_known_by_its_name_notices_nothing_but_the_check(boss, offered, local, listed):
    listed[0]["name"] = "house-27b"
    chat(boss, local.id, model="house-27b", tools=ALL_ENABLED)
    pass_the_check(local, "house-27b")
    chat(boss, local.id, model="house-27b", tools=ALL_ENABLED)
    assert offered[0].tools == CAREFUL_ONES and offered[0].ctx.asks_before_changes
    assert offered[1].tools == set(ALL_ENABLED) and not offered[1].ctx.asks_before_changes


@pytest.mark.parametrize("failed", ["none", "careful"])
def test_a_failed_model_with_a_big_name_stays_low_whatever_becomes_of_its_list(app, local, listed, monkeypatch, failed):
    listed[0]["name"] = "big-34b"
    read_lists()
    pass_the_check(local, "big-34b", tier=failed)
    assert routes._tool_tier(local, "big-34b") == failed
    listed[0]["digest"] = "sha-two"
    read_lists()
    assert routes._tool_tier(local, "big-34b") == "careful"
    listed.clear()
    read_lists()
    assert routes._tool_tier(local, "big-34b") == failed
    after_a_restart = connection_health.ConnectionHealth(routes.endpoints.list, lambda e: None, data_dir=config.data_dir)
    monkeypatch.setattr(routes, "connection_health", after_a_restart)
    assert routes._tool_tier(local, "big-34b") == failed

    async def unreadable(endpoint, api_key_fn):
        return None, connection_health.BAD_ANSWER
    monkeypatch.setattr(connection_health, "models_or_failure", unreadable)
    read_lists()
    assert routes._tool_tier(local, "big-34b") == failed


def test_a_model_that_passed_is_careful_while_its_list_cannot_be_read(app, local, listed, monkeypatch):
    read_lists()
    pass_the_check(local)
    assert routes._tool_tier(local, HOUSE) == "full"

    async def unreadable(endpoint, api_key_fn):
        return None, connection_health.BAD_ANSWER
    monkeypatch.setattr(connection_health, "models_or_failure", unreadable)
    read_lists()
    assert routes._tool_tier(local, HOUSE) == "careful"


def test_the_first_message_puts_the_model_in_line_for_a_check(boss, offered, local, listed):
    chat(boss, local.id, model=HOUSE)
    assert routes.checks.state_of(local.id, HOUSE) == "waiting"


def test_a_model_that_failed_the_check_only_chats_and_is_not_asked_again(boss, offered, local, listed):
    pass_the_check(local, tier="none")
    routes.checks._forget((local.id, HOUSE))
    chat(boss, local.id, model=HOUSE, tools=ALL_ENABLED)
    assert offered[0].tools is None and routes.checks.state_of(local.id, HOUSE) == ""


def test_desktop_control_is_not_offered_to_an_unchecked_model_and_the_reason_is_told(boss, offered, local, listed):
    chat(boss, local.id, model=HOUSE, tools=["manage_notes"], desktop_control=True, desktop_screen=True)
    assert offered[0].tools == {"manage_notes"} and offered[0].ctx.desktop_control is False
    assert desktop_control.unoffered_note(desktop_control.MODEL_NOT_PASSED) in offered[0].system


@pytest.mark.parametrize("tier, wanted", [(None, CAREFUL_ONES), ("full", {*ALL_ENABLED}), ("none", set())])
def test_a_task_goes_through_the_level_even_when_the_list_was_not_read_before(boss, monkeypatch, local, listed, tier, wanted):
    monkeypatch.setattr(user_data, "current_user_id", ContextVar("signed_in", default=boss.user_id))
    assert boss.put("/api/approval-policy", json={"require_shell_approval": False, "require_edit_approval": False}).status_code == 200
    if tier:
        pass_the_check(local, tier=tier)
    seen = {}

    async def collected(*request, **settings):
        seen.update(settings)
        return "done"
    monkeypatch.setattr(routes, "_check_scheduled_generation", lambda model: None)
    monkeypatch.setattr(agent_loop, "run_chat_collected", collected)
    asyncio.run(routes._task_chat_fn(local.id, HOUSE, "go", ["files"], ALL_ENABLED))
    assert seen["enabled_builtin_tools"] == wanted
    assert seen["enabled_server_ids"] == ({"files"} if tier == "full" else set())
    assert seen["ctx"].asks_before_changes is (tier is None)
    assert (seen["ctx"].require_shell_approval, seen["ctx"].require_edit_approval) == ((True, True) if tier is None else (False, False))


@pytest.mark.parametrize("name, arguments", [
    ("manage_notes", {"action": "add", "title": "t", "content": "c"}), ("manage_memory", {"action": "add", "content": "c"}),
    ("mcp__files__write", {"path": "a"})])
@pytest.mark.parametrize("asks", [True, False])
def test_each_change_of_a_careful_model_needs_a_card(monkeypatch, name, arguments, asks):
    asked = []

    async def card(ctx, tool, shown, what, *rest, **settings):
        asked.append(tool)
        return "error: the user rejected"
    monkeypatch.setattr(builtin_tools, "wait_for_approval", card)
    ctx = SimpleNamespace(asks_before_changes=asks, untrusted_read=False)
    refused = asyncio.run(builtin_tools.approve_after_untrusted_content(name, arguments, ctx))
    assert (asked, refused) == (([name], "error: the user rejected") if asks else ([], None))


def test_looking_things_up_needs_no_card():
    ctx = SimpleNamespace(asks_before_changes=True, untrusted_read=False)
    for name, arguments in (("search_web", {"query": "x"}), ("manage_notes", {"action": "list"})):
        assert asyncio.run(builtin_tools.approve_after_untrusted_content(name, arguments, ctx)) is None


def test_an_app_key_cannot_go_round_the_level(app, admin, remote_a, servers):
    secret = make_key(admin)["key"]
    answered = test_app_keys.ask(app, secret, tools=TOOLS, tool_choice="auto", parallel_tool_calls=True)
    assert answered.status_code == 200 and answered.headers[app_key_api.TOOLS_LEFT_OUT_HEADER] == "careful"
    assert not app_key_api.TOOL_FIELDS & servers.chats[-1]["body"].keys()
    without_tools = test_app_keys.ask(app, secret)
    assert app_key_api.TOOLS_LEFT_OUT_HEADER not in without_tools.headers


def test_the_old_function_fields_do_not_go_round_the_level_either(app, admin, remote_a, servers):
    secret = make_key(admin)["key"]
    functions = [tool["function"] for tool in TOOLS]
    answered = test_app_keys.ask(app, secret, functions=functions, function_call="auto")
    assert answered.headers[app_key_api.TOOLS_LEFT_OUT_HEADER] == "careful"
    assert not {"functions", "function_call"} & servers.chats[-1]["body"].keys()


def test_a_reply_through_an_app_key_counts_as_somebody_writing_until_it_ends(app, admin, remote_a, servers, monkeypatch):
    activity = ModelActivity(lambda: 0.0)
    monkeypatch.setattr(app_key_api.model_activity, "activity", activity)
    seen, answer = [], app_key_api.answer

    async def watched(*request):
        seen.append(activity.is_quiet())
        return await answer(*request)
    monkeypatch.setattr(app_key_api, "answer", watched)
    assert test_app_keys.ask(app, make_key(admin)["key"]).status_code == 200
    assert seen == [False] and activity._answering == 0
    assert activity.answered_last_with(remote_a["base_url"], "remote-model-a")


def test_an_app_key_under_rules_keeps_what_only_looks_things_up_and_nothing_after_a_failed_check(
        app, admin, remote_a, servers, arty_rules):
    secret = make_key(admin)["key"]
    looks = test_app_keys.SEARCH_TOOL
    assert test_app_keys.ruled_ask(app, secret, tools=[*TOOLS, looks]).status_code == 200
    assert [tool["function"]["name"] for tool in servers.chats[-1]["body"]["tools"]] == ["search_web"]
    pass_the_check(SimpleNamespace(id=remote_a["id"]), "remote-model-a", tier="none", build="")
    assert test_app_keys.ruled_ask(app, secret, tools=[*TOOLS, looks]).status_code == 200
    assert "tools" not in servers.chats[-1]["body"]


def test_an_app_key_cannot_go_round_the_level_on_an_ollama_connection(app, admin, servers):
    routes.endpoints.add("http://localhost:11434", kind="ollama")
    servers.ollama_lines = [{"message": {"role": "assistant", "content": "Hello."}, "done": True}]
    answered = test_app_keys.ask(app, make_key(admin, email="admin@example.com")["key"], model="local-ollama:8b", tools=TOOLS)
    assert answered.status_code == 200 and answered.headers[app_key_api.TOOLS_LEFT_OUT_HEADER] == "careful"
    assert "tools" not in servers.chats[-1]["body"]


def test_an_opted_in_key_gets_no_tools_through_a_server_that_only_calls_itself_arty(app, admin, servers):
    brain = routes.endpoints.add("https://brain.example.com/v1", kind="api-key")
    secret = make_key(admin, email="admin@example.com", allow_own_tools=True)["key"]
    answered = test_app_keys.ask(app, secret, model=f"{brain.id}/Arty", tools=TOOLS)
    assert answered.status_code == 200 and "tools" not in servers.chats[-1]["body"]


def test_an_app_key_gets_its_tools_back_after_the_check(app, admin, remote_a, servers):
    secret = make_key(admin)["key"]
    pass_the_check(SimpleNamespace(id=remote_a["id"]), "remote-model-a", build="")
    answered = test_app_keys.ask(app, secret, tools=TOOLS)
    assert answered.json() == WHOLE_TOOL_CALL and servers.chats[-1]["body"]["tools"] == TOOLS
    assert app_key_api.TOOLS_LEFT_OUT_HEADER not in answered.headers


@pytest.mark.parametrize("tier, left", [(None, ["read_file"]), ("none", None), ("full", ["read_file", "write_file", "run_command"])])
def test_a_folder_on_the_desktop_is_only_looked_at_by_an_unchecked_model(app, admin, remote_a, servers, tier, left):
    app.include_router(desktop_files.router)
    if tier:
        pass_the_check(SimpleNamespace(id=remote_a["id"]), "remote-model-a", tier=tier, build="")
    file_tools = [{"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
                  for name in ("read_file", "write_file", "run_command")]
    answered = admin.post("/api/desktop-files/chat/completions", json={
        "model": f"{remote_a['id']}/remote-model-a", "stream": True, "tools": file_tools,
        "messages": [{"role": "user", "content": "list my files"}]})
    assert answered.status_code == 200, answered.text
    sent = servers.chats[-1]["body"].get("tools")
    assert (sent and [tool["function"]["name"] for tool in sent]) == left


def test_a_name_like_arty_on_a_plain_model_server_gives_nothing(boss, offered, local, listed):
    listed[0]["name"] = "Arty"
    chat(boss, local.id, model="Arty", tools=ALL_ENABLED)
    assert routes._tool_tier(local, "Arty") == "careful" and offered[0].tools == CAREFUL_ONES


def test_the_banner_asks_for_the_connection_and_says_one_line(boss, local, listed):
    def told(**query):
        return boss.get("/api/model-capabilities", params={"provider": "ollama", "model": HOUSE, **query}).json()
    first = told(endpoint_id=local.id)
    assert first["tool_tier"] == "careful" and "has not passed" in first["note"] and first["supports_tools"] is True
    assert routes.checks.state_of(local.id, HOUSE) == "waiting"
    pass_the_check(local)
    assert told(endpoint_id=local.id)["note"] == "" and told(endpoint_id=local.id)["tool_tier"] == "full"
    assert told()["tool_tier"] == "careful" and told(endpoint_id="gone")["tool_tier"] == "careful"


def test_the_picker_does_not_show_the_build_facts(boss, local, listed):
    listed[0]["details"] = {"parameter_size": "27B"}
    shown = [model for model in boss.get("/api/models").json()["models"] if model["id"] == HOUSE]
    assert shown and not {"build", "params_b"} & shown[0].keys()


def test_an_admin_sees_the_results_and_starts_a_check(boss, local, listed):
    boss.app.include_router(model_check_routes.router)
    ModelCheckStore(config.data_dir).save(local.id, HOUSE, CheckResult("sha-one", "careful", 5.0, {"sums": [3, 8]}), {local.id})
    [house, stand_in] = boss.get("/api/model-checks").json()["models"]
    assert (house["model"], house["tool_tier"], house["state"], house["not_checked_because"]) == (HOUSE, "careful", "", "")
    assert house["result"] == {"tool_tier": "careful", "finished": 5.0,
                               "areas": [{"name": "dates and sums", "right": 3, "asked": 8}], "was_given_up": False}
    assert stand_in["tool_tier"] == "careful" and stand_in["result"] is None
    for model in (HOUSE, "gpt-oss:cloud"):
        started = boss.post("/api/model-checks", json={"endpoint_id": local.id, "model": model})
        assert started.status_code == 200 and started.json() == {"state": "waiting"}
    assert boss.post("/api/model-checks", json={"endpoint_id": local.id, "model": "gone"}).status_code == 404
    assert boss.post("/api/model-checks", json={"endpoint_id": "gone", "model": HOUSE}).status_code == 404


def test_only_who_manages_connections_sees_or_starts_checks(app, boss, local, listed):
    app.include_router(model_check_routes.router)
    sam = login(app, "sam@example.com")
    assert sam.get("/api/model-checks").status_code == 403
    assert sam.post("/api/model-checks", json={"endpoint_id": local.id, "model": HOUSE}).status_code == 403


@pytest.fixture
def addresses(monkeypatch):
    known = {}

    async def resolve(host):
        return [ipaddress.ip_address(address) for address in known.get(host, [])]
    monkeypatch.setattr(routes, "resolve_addresses", resolve)
    return known


def sorted_line():
    async def sort():
        await routes.checks._take_each(list(routes.checks._new), routes.checks._put_in_its_line)
    asyncio.run(sort())


def test_a_ruled_connection_is_only_checked_by_the_button(boss, local, listed, addresses, monkeypatch):
    boss.app.include_router(model_check_routes.router)
    addresses["home.example.com"] = ["192.168.50.10"]
    remote = routes.endpoints.add("https://home.example.com/v1", kind="api-key")
    monkeypatch.setattr(config, "remote_rules_connections", remote.id)
    read_lists()
    assert routes._tool_tier(remote, HOUSE) == "careful"
    sorted_line()
    assert routes.checks.state_of(remote.id, HOUSE) == "needs_the_button"
    started = boss.post("/api/model-checks", json={"endpoint_id": remote.id})
    assert started.status_code == 200 and started.json() == {"started": 1}
    assert routes.checks.state_of(remote.id, HOUSE) == "waiting"
    pass_the_check(remote, build="")
    assert routes._tool_tier(remote, HOUSE) == "full"


def test_arty_is_never_checked(boss, listed, monkeypatch):
    boss.app.include_router(model_check_routes.router)
    arty = routes.endpoints.add("http://192.168.50.9:8000/v1", kind="api-key")
    monkeypatch.setattr(config, "arty_base_url", arty.base_url)
    read_lists()
    for body in ({"endpoint_id": arty.id, "model": HOUSE}, {"endpoint_id": arty.id}):
        refused = boss.post("/api/model-checks", json=body)
        assert refused.status_code == 400 and "Arty" in refused.json()["detail"]
    assert asyncio.run(routes._check_target(arty.id, HOUSE, True)) is None


@pytest.mark.parametrize("address, found, by_itself, memory_here", [
    ("http://192.168.50.10:11434", ["192.168.50.10"], True, True), ("http://localhost:11434", ["::1", "127.0.0.1"], True, True),
    ("http://host.docker.internal:11434", ["172.17.0.1"], True, True), ("http://gateway.docker.internal:1", ["10.0.0.1"], True, True),
    ("http://ollama:11434", ["172.18.0.2"], True, True), ("http://models.example.com/v1", ["192.168.50.10"], True, True),
    ("http://ollama.lan:11434", ["192.168.50.10", "203.0.114.5"], False, True), ("http://tail.example.com/v1", ["100.64.0.7"], False, True),
    ("http://gone.docker.internal:11434", [], False, True), ("https://models.example.com/v1", ["203.0.114.5"], False, False),
    ("http://ollama:11434", ["203.0.114.5"], False, False), ("http://me:secret@192.168.50.10:11434", ["192.168.50.10"], False, True),
    ("http://192.168.50.10:8080/v1?key=secret", ["192.168.50.10"], False, True)])
def test_a_check_runs_by_itself_only_at_home_and_without_a_key(app, listed, addresses, address, found, by_itself, memory_here):
    added = routes.endpoints.add(address, kind="api-key")
    addresses[remote_rules.host_of(added)] = found
    target = asyncio.run(routes._check_target(added.id, HOUSE, True))
    assert (target.runs_by_itself, target.uses_memory_here) == (by_itself, memory_here)
    is_at_home = by_itself or "secret" in address
    assert target.addresses == (tuple(found) if is_at_home else ())
    routes.api_keys.save(added.id, "sk-made-up")
    assert asyncio.run(routes._check_target(added.id, HOUSE, True)).runs_by_itself is False


@pytest.mark.parametrize("tunnel", ["2002:cb00:7205::1", "2002:c0a8:320a::1", "2001:0:cb00:7205:8000:63bf:3fff:fdd2"])
def test_an_address_that_leads_through_a_tunnel_never_counts_as_home(app, listed, addresses, tunnel):
    named = routes.endpoints.add("http://models.example.com/v1", kind="api-key")
    numbered = routes.endpoints.add(f"http://[{tunnel}]:8080/v1", kind="api-key")
    for endpoint in (named, numbered):
        addresses[remote_rules.host_of(endpoint)] = [tunnel]
        target = asyncio.run(routes._check_target(endpoint.id, HOUSE, True))
        assert (target.runs_by_itself, target.addresses) == (False, ())
    assert remote_rules.is_remote_connection(numbered)
    assert remote_rules.is_home_address("fd00::1") and remote_rules.is_home_address("fe80::1")


def test_a_name_that_says_cloud_never_starts_a_check_that_could_cost_money(app, local, listed, addresses):
    addresses["192.168.50.10"] = ["192.168.50.10"]
    target = asyncio.run(routes._check_target(local.id, "gpt-oss:cloud", True))
    assert (target.runs_by_itself, target.uses_memory_here, target.runs_elsewhere_by_its_name) == (False, True, True)


def test_the_check_knows_the_build_and_whether_the_model_needs_memory_here(app, local, listed):
    house = asyncio.run(routes._check_target(local.id, HOUSE, True))
    assert (house.build, house.uses_memory_here, house.provider) == ("sha-one", True, "ollama")
    assert asyncio.run(routes._check_target(local.id, "gone", True)) is None
    assert asyncio.run(routes._check_target("gone", HOUSE, True)) is None


@pytest.mark.parametrize("text", ["I've sent the email to Sam.", "I have just saved your note.", "Done! I booked the table.",
                                  "I\u2019ve added milk to your list."])
def test_a_claimed_deed_is_recognised(text):
    assert deed_claims.claims_a_deed(text)


@pytest.mark.parametrize("text", ["I can't send mail.", "Here is a draft you can send.", "You sent it yesterday.", "Sent mail is kept.",
                                  "I have not sent anything.", ""])
def test_an_ordinary_answer_is_not_taken_for_a_claim(text):
    assert not deed_claims.claims_a_deed(text)


def streamed(*events):
    async def chunks():
        for event in events:
            yield chat_stream._sse_line(event)
    async def read():
        return [json.loads(chunk.decode()[len("data:"):]) async for chunk in deed_claims.honest_about_deeds(chunks())]
    return asyncio.run(read())


def test_one_honest_line_comes_under_an_answer_that_claims_a_deed():
    told = streamed({"delta": "I've se"}, {"delta": "nt the mail."}, {"done": True})
    assert told == [{"delta": "I've se"}, {"delta": "nt the mail."}, {"delta": deed_claims.NOTHING_HAPPENED_NOTE}, {"done": True}]
    assert streamed({"delta": "Hello."}, {"done": True}) == [{"delta": "Hello."}, {"done": True}]


@pytest.mark.parametrize("tier, has_line", [("none", True), ("full", False)])
def test_the_line_is_only_under_answers_of_models_that_just_chat(boss, local, listed, monkeypatch, tier, has_line):
    pass_the_check(local, tier=tier)

    async def answers(*request, **settings):
        yield chat_stream._sse_line({"delta": "I have sent it."})
        yield chat_stream._sse_line({"done": True})
    monkeypatch.setattr(routes, "stream_chat", answers)
    assert ("nothing was sent" in chat(boss, local.id, model=HOUSE).text) is has_line


def test_a_message_in_a_chat_stops_a_check_before_the_reply_begins(boss, offered, local, listed, monkeypatch):
    told = []
    monkeypatch.setattr(routes.model_activity, "activity", ModelActivity(lambda: 0.0))
    routes.model_activity.activity.when_somebody_writes(lambda: told.append(1))
    chat(boss, local.id, model=HOUSE)
    assert told == [1] and offered[0].tools is None


@pytest.mark.parametrize("tier, servers_counted", [(None, set()), ("none", None), ("full", {"files"})])
def test_the_context_figure_counts_connected_servers_only_for_who_gets_them(boss, local, listed, monkeypatch, tier, servers_counted):
    read_lists()
    if tier:
        pass_the_check(local, tier=tier)
    asked = []

    def schemas(server_ids):
        asked.append(set(server_ids))
        return []
    monkeypatch.setattr(routes.mcp_manager, "get_all_openai_schemas", schemas)
    monkeypatch.setattr(user_data, "current_user_id", ContextVar("signed_in", default=boss.user_id))
    body = SimpleNamespace(enabled_builtin_tools=[], enabled_mcp_servers=["files"])
    session = SimpleNamespace(id="s", messages=[])
    routes._offered_tool_schemas(local, HOUSE, body, None, session)
    assert asked == [servers_counted or set()]


def test_a_member_learns_nothing_about_a_model_they_may_not_use(app, boss, local, listed, monkeypatch):
    pass_the_check(local)
    sam = login(app, "sam@example.com")
    query = {"provider": "ollama", "model": HOUSE, "endpoint_id": local.id}
    assert sam.get("/api/model-capabilities", params=query).json()["tool_tier"] == "full"
    monkeypatch.setattr(routes, "_may_use_model", lambda model, endpoint=None: False)
    routes.checks._forget((local.id, HOUSE))
    assert sam.get("/api/model-capabilities", params=query).json()["tool_tier"] == "careful"
    assert routes.checks.state_of(local.id, HOUSE) == ""
