import json
import os
import sys
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import analytics
import analytics_routes
import auth
import auth_routes
import permissions
import routes
import server_events
import test_reply_rejoin as rejoin
import user_data
from config import config
from connection_health import ConnectionState
from test_reply_rejoin import HEADERS
from usage_store import UsageStore

app = rejoin.app
SECRET_WORDS = "my private words"


def listing_models(monkeypatch, *names):
    state = ConnectionState(available=False, last_checked=0.0, last_change=0.0, models=[{"id": name} for name in names])
    monkeypatch.setattr(routes.connection_health, "_states", {"listed": state})


@pytest.fixture
def heard_by_analytics(monkeypatch):
    monkeypatch.setattr(server_events, "_listeners", [analytics_routes.count_model_error])
    listing_models(monkeypatch, "m", "broken")


def signed_in(app, email):
    client = TestClient(app, base_url="https://testserver", headers=HEADERS)
    user_id = auth_routes.users.find_by_email(email).id
    client.cookies.set(auth.SESSION_COOKIE, auth_routes.sessions.create(user_id, "testserver"))
    return client


@pytest.fixture
def admin(app, heard_by_analytics):
    app.include_router(analytics_routes.router)
    auth_routes.users.upsert("admin@example.com", "Admin", "admin", auth.UNUSED_HASH)
    return signed_in(app, "admin@example.com")


def usage_of(email):
    account_dir = user_data.registry.dir_for(auth_routes.users.find_by_email(email).id)
    os.makedirs(account_dir, exist_ok=True)
    return UsageStore(account_dir)


def model_error(model="m"):
    server_events.publish("model.error", {"provider": "openai", "model": model}, lambda: {"error": SECRET_WORDS})


def set_entry(store, index, **changes):
    with open(store.path, encoding="utf-8") as handle:
        entries = json.load(handle)
    entries[index].update(changes)
    with open(store.path, "w", encoding="utf-8") as handle:
        json.dump(entries, handle)


def test_analytics_are_for_full_admins_only(app, admin):
    assert admin.get("/api/analytics").status_code == 200
    assert signed_in(app, "sam@example.com").get("/api/analytics").status_code == 403
    assert permissions.SEE_ANALYTICS not in permissions.FOR_ROLES | permissions.FOR_KEYS | permissions.EVERYONE


def test_figures_of_every_account_are_added_up_per_model_and_day(admin):
    usage_of("sam@example.com").record("openai", "m", SECRET_WORDS, "word " * 40)
    usage_of("kim@example.com").record("openai", "m", SECRET_WORDS, "word " * 40)
    usage_of("kim@example.com").record("ollama", "small", SECRET_WORDS, "ok")
    model_error()
    model_error("broken")
    answer = admin.get("/api/analytics?days=7")
    report = answer.json()
    each = usage_of("sam@example.com").entries()[0]
    assert [(row["model"], row["replies"], row["errors"]) for row in report["by_model"]] == [
        ("openai/m", 2, 1), ("ollama/small", 1, 0), ("openai/broken", 0, 1)]
    assert report["by_model"][0]["output_tokens"] == 2 * each.output_tokens > 0
    assert report["by_model"][0]["input_tokens"] == 2 * each.input_tokens > 0
    assert (report["totals"]["replies"], report["totals"]["errors"]) == (3, 2)
    assert [row["day"] for row in report["by_day"]] == analytics.last_days(7)
    assert report["by_day"][0]["replies"] == 3 and report["by_day"][1]["replies"] == 0
    assert SECRET_WORDS not in answer.text and "example.com" not in answer.text


def test_only_the_days_asked_for_are_counted(admin):
    store = usage_of("sam@example.com")
    for _ in range(2):
        store.record("openai", "m", "a", "b")
    set_entry(store, 0, timestamp=(analytics.today() - timedelta(days=10)).isoformat() + "T10:00:00+00:00")
    assert admin.get("/api/analytics?days=7").json()["totals"]["replies"] == 1
    assert admin.get("/api/analytics?days=30").json()["totals"]["replies"] == 2


@pytest.mark.parametrize("days", ["0", "91", "x"])
def test_a_period_out_of_range_is_refused(admin, days):
    assert admin.get(f"/api/analytics?days={days}").status_code == 422


def test_damaged_figures_count_as_nothing(admin):
    store = usage_of("sam@example.com")
    store.record("openai", "m", "a", "b")
    set_entry(store, 0, input_tokens="many", output_tokens=None)
    totals = admin.get("/api/analytics").json()["totals"]
    assert totals == {"replies": 1, "input_tokens": 0, "output_tokens": 0, "errors": 0}


def test_an_account_that_cannot_be_read_is_named_as_missing_not_hidden(admin, monkeypatch):
    usage_of("sam@example.com").record("openai", "m", "a", "b")
    usage_of("kim@example.com")
    real = UsageStore.entries

    def entries(store):
        if auth_routes.users.find_by_email("kim@example.com").id in store.path:
            raise PermissionError("locked")
        return real(store)

    monkeypatch.setattr(UsageStore, "entries", entries)
    report = admin.get("/api/analytics").json()
    assert (report["unreadable_accounts"], report["totals"]["replies"]) == (1, 1)


def test_old_error_counts_are_dropped_and_no_error_text_is_kept(admin):
    store = analytics.ModelErrorStore(config.data_dir)
    store.count("openai", "m", "2001-01-01")
    model_error()
    assert list(store.by_day()) == analytics.last_days(1)
    with open(store.path, encoding="utf-8") as handle:
        assert SECRET_WORDS not in handle.read()


def test_an_error_of_a_model_no_connection_lists_is_counted_without_its_name(admin):
    invented = "invented" * 1000
    model_error()
    model_error(invented)
    model_error(invented + "again")
    report = admin.get("/api/analytics").json()
    assert {row["model"]: row["errors"] for row in report["by_model"]} == {"openai/m": 1, "openai/(other models)": 2}
    assert report["totals"]["errors"] == 3
    with open(analytics.ModelErrorStore(config.data_dir).path, encoding="utf-8") as handle:
        assert "invented" not in handle.read()


def test_a_model_from_the_last_known_list_is_named_after_a_restart(admin, monkeypatch):
    monkeypatch.setattr(routes.connection_health, "_states", {})
    monkeypatch.setattr(routes.connection_health, "_remembered", {"gone-quiet": {"models": [{"id": "m"}], "saved_at": 0.0}})
    model_error()
    assert [row["model"] for row in admin.get("/api/analytics").json()["by_model"]] == ["openai/m"]


def test_a_long_model_name_is_cut_before_it_is_stored():
    store = analytics.ModelErrorStore(config.data_dir)
    for ending in ("a", "b"):
        store.count("openai", "m" * 200 + ending * 5000, "2026-12-23")
    assert store.by_day()["2026-12-23"] == {"openai/" + "m" * 200: 2}


def test_more_models_in_a_day_than_are_kept_are_counted_together(monkeypatch):
    monkeypatch.setattr(analytics, "MAX_MODELS_PER_DAY", 2, raising=False)
    store = analytics.ModelErrorStore(config.data_dir)
    for model in ("a", "b", "c", "d", "a"):
        store.count("openai", model, "2026-12-23")
    assert store.by_day()["2026-12-23"] == {"openai/a": 2, "openai/b": 1, "openai/(other models)": 2}


def test_a_full_file_takes_no_new_names_but_keeps_counting(monkeypatch):
    monkeypatch.setattr(analytics, "MAX_FILE_BYTES", 100, raising=False)
    store = analytics.ModelErrorStore(config.data_dir)
    for number in range(8):
        store.count("openai", f"model-{number}", "2026-12-23")
    assert os.path.getsize(store.path) < 200
    counts = store.by_day()["2026-12-23"]
    assert sum(counts.values()) == 8 and counts["openai/model-0"] == 1 and counts["openai/(other models)"] > 1


def test_errors_are_shown_on_the_day_they_happened(admin):
    newest, before, earliest = analytics.last_days(3)
    store = analytics.ModelErrorStore(config.data_dir)
    for day in (newest, earliest, earliest):
        store.count("openai", "m", day)
    report = admin.get("/api/analytics?days=3").json()
    assert {row["day"]: row["errors"] for row in report["by_day"]} == {newest: 1, before: 0, earliest: 2}


def test_other_events_are_not_errors(admin):
    server_events.publish("chat.created", {"chat_id": "a"})
    server_events.publish("reply.finished", {"provider": "openai", "model": "m"})
    assert not os.path.exists(analytics.ModelErrorStore(config.data_dir).path)
