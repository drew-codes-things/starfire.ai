import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server_configs"))

import arty_devices
import auth
import auth_routes
import auto_model
import connection_health
import routes
import tool_selection
import user_data
from api_key_manager import APIKeyManager
from auth import LOGIN_ATTEMPT_WINDOW_SECONDS, LOGIN_ATTEMPTS_PER_ADDRESS, LoginLimiter
from config import config
from connection_health import ConnectionHealth
from model_endpoints import ModelEndpointStore


@pytest.fixture(autouse=True)
def separate_data_folder(tmp_path, monkeypatch):
    data_dir = str(tmp_path)
    monkeypatch.setattr(config, "data_dir", data_dir)
    monkeypatch.setattr(routes, "auto_model_settings", auto_model.AutoModelSettings(data_dir))
    monkeypatch.setattr(routes, "server_tool_selection", tool_selection.ToolSelectionStore(data_dir))
    for line in ("_new", "_waiting", "_for_the_button", "_progress", "_problems", "_tries"):
        monkeypatch.setattr(routes.checks, line, {})
    for module in (routes, arty_devices):
        monkeypatch.setattr(module, "endpoints", ModelEndpointStore(data_dir))
        monkeypatch.setattr(module, "api_keys", APIKeyManager(data_dir))
    monkeypatch.setattr(routes, "connection_health", ConnectionHealth(lambda: routes.endpoints.list(),
                                                                      lambda e: routes._endpoint_key(e),
                                                                      data_dir=data_dir))


@pytest.fixture(autouse=True)
def separate_sign_in_attempt_counts(monkeypatch):
    monkeypatch.setattr(auth_routes, "address_attempts",
                        LoginLimiter(max_failures=LOGIN_ATTEMPTS_PER_ADDRESS, lockout_seconds=LOGIN_ATTEMPT_WINDOW_SECONDS))
    monkeypatch.setattr(auth_routes, "password_change_limiter", LoginLimiter())


@pytest.fixture
def unreadable_model_lists(monkeypatch):
    async def unreadable(endpoint, api_key_fn):
        return None, connection_health.BAD_ANSWER

    monkeypatch.setattr(connection_health, "models_or_failure", unreadable)
    monkeypatch.setattr(routes, "connection_health", ConnectionHealth(lambda: routes.endpoints.list(), lambda e: None))


@pytest.fixture
def every_model_passed_the_check(monkeypatch):
    monkeypatch.setattr(routes.model_checks, "measured_tier", lambda result, listed, now: "full")


@pytest.fixture
def no_model_was_checked(monkeypatch):
    monkeypatch.setattr(routes.model_checks, "measured_tier", lambda result, listed, now: None)


@pytest.fixture
def as_an_ordinary_account(tmp_path, monkeypatch):
    accounts = auth_routes.UserStore(str(tmp_path))
    monkeypatch.setattr(auth_routes, "users", accounts)
    account = accounts.upsert("sam@example.com", "Sam", "user", auth.UNUSED_HASH)
    with user_data.run_as(account.id):
        yield
