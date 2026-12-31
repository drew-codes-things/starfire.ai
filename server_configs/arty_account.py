import fnmatch
from urllib.parse import urlsplit

import access
import arty_devices
import auth_routes
import connection_health
import remote_rules
import user_data
from config import config

OTHER_ACCOUNT_HEADER = "X-Arty-Other-Account"
OTHER_ACCOUNT_MARK = "1"
DEFAULT_PORTS = {"http": 80, "https": 443}
OWNER_ONLY = ("Arty is the owner's own assistant, with their memory, email and past chats, so only an active admin "
              "account can use it. Pick another model, or ask an admin.")


def brings_own_tools(model: str) -> bool:
    return any(fnmatch.fnmatchcase(model or "", pattern) for pattern in config.own_tools_patterns())


def host_and_port(url: str) -> tuple[str, int | None]:
    try:
        parts = urlsplit(url.strip())
        return (parts.hostname or "").rstrip(".").lower(), parts.port or DEFAULT_PORTS.get(parts.scheme.lower())
    except ValueError:
        return "", None


def is_arty_address(base_url: str) -> bool:
    if not config.arty_base_url.strip():
        return False
    host, port = host_and_port(base_url)
    arty_host, arty_port = host_and_port(config.arty_base_url)
    return port == arty_port and remote_rules.same_server(host, arty_host)


def is_artys_own_address(base_url: str) -> bool:
    host, arty_host = host_and_port(base_url)[0], host_and_port(config.arty_base_url)[0]
    return (host == arty_host or remote_rules.is_home_host(host)) and is_arty_address(base_url)


def listed_on(base_url: str) -> list[str]:
    endpoint = arty_devices.endpoints.find_by_url(base_url)
    return connection_health.remembered_model_ids(config.data_dir, endpoint.id) if endpoint else []


def lists_only_arty_models(listed) -> bool:
    names = [model for model in listed if isinstance(model, str)]
    return bool(names) and all(brings_own_tools(model) for model in names)


def is_arty_connection(base_url: str, model: str = "") -> bool:
    return is_arty_address(base_url) or brings_own_tools(model) or lists_only_arty_models(listed_on(base_url))


def is_another_account(user_id: str | None) -> bool:
    if not user_id:
        return False
    account = auth_routes.users.find_by_id(user_id)
    return not access.is_full_admin(account)


def is_refused(base_url: str, model: str = "") -> bool:
    return is_another_account(user_data.current_user_id.get()) and is_arty_connection(base_url, model)


def may_be_a_brain(base_url: str, model: str = "") -> bool:
    host, _ = host_and_port(base_url)
    return is_arty_connection(base_url, model) or (bool(host) and remote_rules.is_home_host(host))


def account_headers(base_url: str, model: str = "") -> dict:
    if is_another_account(user_data.current_user_id.get()) and may_be_a_brain(base_url, model):
        return {OTHER_ACCOUNT_HEADER: OTHER_ACCOUNT_MARK}
    return {}
