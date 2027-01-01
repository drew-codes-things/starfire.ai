import functools
import json
import logging
import os
from typing import Callable, ClassVar

from pydantic import PrivateAttr

from pydantic_settings import BaseSettings, SettingsConfigDict

import named_model
from model_access import escaped_name

logger = logging.getLogger(__name__)


def _names_map(setting: str, raw: str) -> dict[str, str]:
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        logger.warning("%s is not JSON, so it is ignored: %s", setting, error)
        return {}
    if not isinstance(parsed, dict):
        logger.warning("%s must be a JSON object of names, so it is ignored", setting)
        return {}
    return {key: value.strip() for key, value in parsed.items()
            if isinstance(key, str) and isinstance(value, str) and value.strip()}


LATEST_TAG = ":latest"


def _untagged(name: str) -> str:
    return name.removesuffix(LATEST_TAG)


def _is_context_size(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


@functools.lru_cache(maxsize=8)
def _parse_num_ctx_map(raw: str) -> dict[str, int]:
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        logger.warning("TASK_NUM_CTX_BY_MODEL is not JSON, so it is ignored: %s", error)
        return {}
    if not isinstance(parsed, dict):
        logger.warning("TASK_NUM_CTX_BY_MODEL must be a JSON object of model to context size, so it is ignored")
        return {}
    sizes: dict[str, int] = {}
    left_out = []
    for name, size in parsed.items():
        untagged = _untagged(name)
        if not _is_context_size(size) or untagged in sizes:
            left_out.append(name)
            continue
        sizes[untagged] = size
    if left_out:
        logger.warning("TASK_NUM_CTX_BY_MODEL leaves out %s: each entry needs a whole number above 0, and a model "
                       "can be named once (a name with and without :latest is one model)", left_out)
    return sizes


_alias_warning = {"refused": None}


def warn_about_left_out_aliases(refused: list[str]):
    if not refused or _alias_warning["refused"] == refused:
        return
    _alias_warning["refused"] = list(refused)
    logger.warning("MODEL_ALIASES leaves out %s: an alias is plain words that don't start with an article, end with "
                   "model or one, or equal main, default, remote or an everyday word such as it or okay", refused)


class AppConfig(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    _flagged_models: Callable[[], list[str]] = PrivateAttr(default_factory=lambda: list)

    port: int = 8080
    bind_host: str = "127.0.0.1"
    data_dir: str = "./data"
    ollama_base_url: str | None = None
    cookie_secure: bool = True
    task_model: str = ""
    task_num_ctx: int = 24576
    task_num_ctx_by_model: str = ""
    helper_follow_models: str = ""
    model_labels: str = ""
    model_aliases: str = ""
    hidden_models: str = ""
    model_renames: str = ""
    side_model: str = ""
    side_model_label: str = ""
    own_tools_models: str = "Arty,assistant-core,arty/*"
    inline_media_prefixes: str = "/arty-files/"
    arty_base_url: str = ""
    arty_phone_url: str = ""
    arty_access_client_id: str = ""
    arty_access_client_secret: str = ""
    model_voices: str = ""
    model_voices_dir: str = ""
    trusted_proxies: str = "127.0.0.1,::1"
    client_ip_header: str = "CF-Connecting-IP"
    session_check_hosts: str = ""
    public_base_url: str = ""
    max_document_mb: int = 20
    max_attachments_mb: int = 1024
    max_documents_mb: int = 512
    max_restore_mb: int = 1024
    min_free_disk_mb: int = 512
    edit_allowed_roots: str = ""
    restricted_models: str = "*-abl,*-abl-*,*abliterated*,*uncensored*,*heretic*"
    exact_name_words: str = "unfiltered,unaligned,unrestricted,unruled,freeform"
    remote_rules_connections: str = ""
    remote_tools: str = "search_web,deep_research,find_image"
    generations_per_minute: int = 20
    generations_per_day: int = 400
    mail_requests_per_minute: int = 60
    channel_messages_per_minute: int = 60
    app_key_requests_per_minute: int = 30
    desktop_update_check: bool = True
    service_worker: bool = True
    image_service_url: str = ""
    image_service_key_file: str = ""
    image_service_model: str = "image-service"
    searxng_url: str = ""

    def own_tools_patterns(self) -> list[str]:
        return [p.strip() for p in self.own_tools_models.split(",") if p.strip()]

    def media_prefixes(self) -> list[str]:
        return [p.strip() for p in self.inline_media_prefixes.split(",") if p.strip()]

    def identity_check_hosts(self) -> list[str]:
        local = [f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"[::1]:{self.port}"]
        return local + [host.strip() for host in self.session_check_hosts.split(",") if host.strip()]

    def edit_roots(self) -> list[str]:
        return [os.path.abspath(root.strip()) for root in self.edit_allowed_roots.split(",") if root.strip()]

    def picture_model(self) -> str:
        return self.image_service_model.strip() if self.image_service_url.strip() else ""

    def restricted_model_patterns(self) -> list[str]:
        configured = [p.strip() for p in self.restricted_models.split(",") if p.strip()]
        flagged = [model for model in self._flagged_models() if model not in configured]
        picture = [escaped_name(self.picture_model())] if self.picture_model() else []
        return configured + flagged + picture

    def exact_name_word_list(self) -> tuple[str, ...]:
        return tuple(word.strip().lower() for word in self.exact_name_words.split(",") if word.strip())

    def use_flagged_models(self, flagged: Callable[[], list[str]]) -> None:
        self._flagged_models = flagged

    def remote_rules_connection_ids(self) -> list[str]:
        return [connection.strip() for connection in self.remote_rules_connections.split(",") if connection.strip()]

    def remote_tool_names(self) -> list[str]:
        return [name.strip() for name in self.remote_tools.split(",") if name.strip()]

    SIDE_MODEL_PLACEHOLDER: ClassVar[str] = "{SIDE_MODEL}"

    def side_model_id(self) -> str:
        return self.side_model.strip()

    def with_side_model(self, text: str) -> str:
        side = self.side_model_id()
        return text.replace(self.SIDE_MODEL_PLACEHOLDER, side) if side else text

    def num_ctx_by_model(self) -> dict[str, int]:
        return dict(_parse_num_ctx_map(self.task_num_ctx_by_model))

    def num_ctx_for(self, model: str) -> int:
        return self.num_ctx_by_model().get(_untagged(model), self.task_num_ctx)

    def labels(self) -> dict[str, str]:
        side, side_label = self.side_model_id(), self.side_model_label.strip()
        side_labels = {side: side_label} if side and side_label else {}
        return {**side_labels, **_names_map("MODEL_LABELS", self.model_labels)}

    def aliases(self) -> dict[str, tuple]:
        if not self.model_aliases.strip():
            return {}
        try:
            parsed = json.loads(self.model_aliases)
        except ValueError as error:
            logger.warning("MODEL_ALIASES is not JSON, so it is ignored: %s", error)
            return {}
        aliases, refused = named_model.alias_lists(parsed)
        warn_about_left_out_aliases(refused)
        return aliases

    def hidden_model_patterns(self) -> list[str]:
        patterns = [p.strip() for p in self.hidden_models.split(",") if p.strip()]
        side = self.side_model_id()
        return patterns + [side] if side and side not in patterns else patterns

    def renamed(self, model: str) -> str:
        renames = _names_map("MODEL_RENAMES", self.model_renames)
        target = self.with_side_model(renames.get(model, model))
        return model if self.SIDE_MODEL_PLACEHOLDER in target else target

    def voice_rules_text(self) -> str:
        return self.with_side_model(self.model_voices)

    def voices_folder(self) -> str:
        return self.model_voices_dir or os.path.join(self.data_dir, "voices")

config = AppConfig()

os.makedirs(config.data_dir, exist_ok=True)

