from __future__ import annotations

import logging
import os
import uuid
from dataclasses import asdict, dataclass, field

from atomic_io import UnreadableStoreKept, atomic_write_json, holds_file_lock, json_kept_in_place, read_json_store
from plugin_file import PluginError, PluginFile, checked_plugin
from server_events import now_text

logger = logging.getLogger(__name__)

PLUGINS_FILE = "plugins.json"
GOOD_COPY_FILE = "plugins.last-good.json"
PROBLEMS_FILE = "plugin_problems.json"
MAX_PLUGINS = 20
MAX_PROBLEM_CHARS = 300
UNREADABLE_LIST_ID = "unreadable-list"
UNREADABLE_LIST_NAME = "The list of plugins"
UNNAMED = "A damaged plugin"
NO_GOOD_COPY = (f"{PLUGINS_FILE} cannot be read and there is no good copy, so no message is sent. Repair the file, or "
                "remove this line and install the plugins again.")
GOOD_COPY_IN_USE = (f"{PLUGINS_FILE} cannot be read, so the last good copy is used. A plugin whose entry was damaged "
                    "before that is back as it was before the damage. Check the switches below: the next change you make "
                    "here saves this list again.")
DAMAGED_ENTRY = ("what is stored for this plugin is damaged, so it counts as a rule that blocks every message. Switch it "
                 "off, or remove it and install it again.")


class NoSuchPlugin(PluginError):
    pass


@dataclass
class InstalledPlugin:
    id: str
    content: dict
    enabled: bool = False
    everyone: bool = True
    account_ids: list[str] = field(default_factory=list)
    installed: str = field(default_factory=now_text)

    @property
    def name(self) -> str:
        name = self.content.get("name")
        return name if isinstance(name, str) and name else UNNAMED

    def file(self) -> PluginFile:
        return checked_plugin(self.content)

    def is_on_for(self, account_id: str | None) -> bool:
        return self.enabled is True and (self.everyone is True or account_id in self.account_ids)

    def entry(self):
        return asdict(self)


@dataclass
class DamagedPlugin(InstalledPlugin):
    problem: str = DAMAGED_ENTRY
    stored: object = None

    def file(self) -> PluginFile:
        raise PluginError(self.problem)

    def entry(self):
        return self.stored

    def repaired(self) -> InstalledPlugin:
        return InstalledPlugin(self.id, self.content, self.enabled, self.everyone, self.account_ids, self.installed)


@dataclass(frozen=True)
class HeldPlugins:
    plugins: list[InstalledPlugin]
    notice: str = ""


def _is_a_list_of_texts(value) -> bool:
    return isinstance(value, list) and all(isinstance(text, str) for text in value)


def _is_whole(entry: dict) -> bool:
    return (isinstance(entry.get("id"), str) and isinstance(entry.get("content"), dict)
            and isinstance(entry.get("enabled"), bool) and isinstance(entry.get("everyone"), bool)
            and _is_a_list_of_texts(entry.get("account_ids")))


def _may_hold_a_rule(content: dict) -> bool:
    try:
        return checked_plugin(content).has_a_rule
    except PluginError:
        return True


def _installed(item, position: int) -> InstalledPlugin:
    entry = item if isinstance(item, dict) else {}
    plugin_id = entry["id"] if isinstance(entry.get("id"), str) else f"damaged-{position}"
    content = entry["content"] if isinstance(entry.get("content"), dict) else {}
    account_ids = entry["account_ids"] if _is_a_list_of_texts(entry.get("account_ids")) else []
    installed = str(entry.get("installed") or "")
    if _is_whole(entry) or not _may_hold_a_rule(content):
        return InstalledPlugin(plugin_id, content, entry.get("enabled") is True, entry.get("everyone") is True,
                               account_ids, installed)
    is_for_some = entry.get("everyone") is False and _is_a_list_of_texts(entry.get("account_ids"))
    return DamagedPlugin(plugin_id, content, entry.get("enabled") is not False, not is_for_some, account_ids, installed,
                         stored=item)


def _unreadable_list() -> DamagedPlugin:
    waiting = InstalledPlugin(UNREADABLE_LIST_ID, {"name": UNREADABLE_LIST_NAME}, enabled=True)
    return DamagedPlugin(**asdict(waiting), problem=NO_GOOD_COPY, stored=asdict(waiting))


def _all_installed(entries: list) -> list[InstalledPlugin]:
    return [_installed(item, position) for position, item in enumerate(entries)]


def _with_the_last_good_entries(plugins: list[InstalledPlugin], entries: list, good_entries: list) -> list:
    good = {plugin.id: entry for plugin, entry in zip(_all_installed(good_entries), good_entries)
            if not isinstance(plugin, DamagedPlugin)}
    return [good.get(plugin.id, entry) if isinstance(plugin, DamagedPlugin) else entry
            for plugin, entry in zip(plugins, entries)]


class PluginStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, PLUGINS_FILE)
        self.good_copy = os.path.join(data_dir, GOOD_COPY_FILE)

    def list(self) -> list[InstalledPlugin]:
        return self.read().plugins

    @holds_file_lock()
    def read(self) -> HeldPlugins:
        try:
            entries = json_kept_in_place(self.path, list)
        except FileNotFoundError:
            if not os.path.exists(self.good_copy):
                return HeldPlugins([])
        except UnreadableStoreKept as error:
            logger.error("the list of plugins cannot be read: %s", error.detail)
        else:
            plugins = _all_installed(entries)
            self._keep_good_copy(plugins, entries)
            return HeldPlugins(plugins)
        entries = self._good_entries()
        return HeldPlugins([_unreadable_list()]) if entries is None else HeldPlugins(_all_installed(entries), GOOD_COPY_IN_USE)

    def _good_entries(self) -> list | None:
        try:
            return json_kept_in_place(self.good_copy, list)
        except OSError as error:
            logger.warning("there is no good copy of the list of plugins: %s", error)
            return None

    def _keep_good_copy(self, plugins: list[InstalledPlugin], entries: list) -> None:
        held = self._good_entries() if os.path.exists(self.good_copy) else None
        kept = _with_the_last_good_entries(plugins, entries, held or [])
        if kept == held:
            return
        try:
            atomic_write_json(self.good_copy, kept)
        except OSError as error:
            logger.warning("no good copy of the list of plugins could be kept: %s", error)

    def _save(self, plugins: list[InstalledPlugin]) -> None:
        read_json_store(self.path, list)
        entries = [plugin.entry() for plugin in plugins]
        atomic_write_json(self.path, entries)
        self._keep_good_copy(plugins, entries)

    @holds_file_lock()
    def add(self, plugin: PluginFile) -> InstalledPlugin:
        plugins = self.list()
        if len(plugins) >= MAX_PLUGINS:
            raise PluginError(f"at most {MAX_PLUGINS} plugins")
        if any(held.content.get("name") == plugin.name for held in plugins):
            raise PluginError(f"a plugin called {plugin.name} is installed already: remove it first")
        added = InstalledPlugin(id=uuid.uuid4().hex[:12], content=plugin.model_dump())
        self._save([*plugins, added])
        return added

    @holds_file_lock()
    def change(self, plugin_id: str, position: int | None = None, **changes) -> InstalledPlugin:
        plugins = self.list()
        plugin = _found(plugins, plugin_id)
        chosen = {name: value for name, value in changes.items() if value is not None}
        if chosen and isinstance(plugin, DamagedPlugin):
            plugins[plugins.index(plugin)] = plugin = plugin.repaired()
        for name, value in chosen.items():
            setattr(plugin, name, value)
        if position is not None:
            plugins.remove(plugin)
            plugins.insert(position, plugin)
        self._save(plugins)
        return plugin

    @holds_file_lock()
    def remove(self, plugin_id: str) -> None:
        plugins = self.list()
        plugins.remove(_found(plugins, plugin_id))
        self._save(plugins)


def _found(plugins: list[InstalledPlugin], plugin_id: str) -> InstalledPlugin:
    plugin = next((plugin for plugin in plugins if plugin.id == plugin_id), None)
    if plugin is None:
        raise NoSuchPlugin("no such plugin")
    return plugin


class PluginProblems:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, PROBLEMS_FILE)

    def all(self) -> dict:
        return read_json_store(self.path, dict) or {}

    @holds_file_lock()
    def add(self, plugin_id: str, text: str) -> None:
        problems = self.all()
        before = problems.get(plugin_id) or {}
        problems[plugin_id] = {"text": text[:MAX_PROBLEM_CHARS], "at": now_text(), "count": before.get("count", 0) + 1}
        atomic_write_json(self.path, problems)

    @holds_file_lock()
    def forget(self, plugin_id: str) -> None:
        problems = self.all()
        if problems.pop(plugin_id, None):
            atomic_write_json(self.path, problems)
