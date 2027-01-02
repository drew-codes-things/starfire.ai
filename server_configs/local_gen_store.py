from __future__ import annotations

import logging
import os
import re
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from atomic_io import atomic_write_json, holds_file_lock, lock_for, make_folder, open_new_file, read_json_store
from temporary_files import GENERATED_INDEX, KEEP_TEMPORARY_SECONDS, is_a_number, remove_unless_kept

logger = logging.getLogger(__name__)

DEFAULT_COMFYUI_BASE_URL = "http://127.0.0.1:8188"

@dataclass
class ComfyUIConfig:
    base_url: str = DEFAULT_COMFYUI_BASE_URL
    checkpoints_dir: str = ""
    default_checkpoint: str = ""
    default_negative_prompt: str = ""

class ComfyUIConfigStore:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "comfyui_config.json")

    def get(self) -> ComfyUIConfig:
        raw = read_json_store(self.path, dict)
        if raw is None:
            return ComfyUIConfig()
        return ComfyUIConfig(
            base_url=raw.get("base_url", DEFAULT_COMFYUI_BASE_URL),
            checkpoints_dir=raw.get("checkpoints_dir", ""),
            default_checkpoint=raw.get("default_checkpoint", ""),
            default_negative_prompt=raw.get("default_negative_prompt", ""),
        )

    @holds_file_lock()
    def update(self, **fields) -> ComfyUIConfig:
        current = self.get()
        for k, v in fields.items():
            if v is not None and hasattr(current, k):
                setattr(current, k, v)
        atomic_write_json(self.path, asdict(current))
        return current

@dataclass
class PiperConfig:
    voice_model_path: str = ""
    voices_dir: str = ""

class PiperConfigStore:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "piper_config.json")

    def get(self) -> PiperConfig:
        raw = read_json_store(self.path, dict)
        if raw is None:
            return PiperConfig()
        return PiperConfig(voice_model_path=raw.get("voice_model_path", ""), voices_dir=raw.get("voices_dir", ""))

    @holds_file_lock()
    def update(self, **fields) -> PiperConfig:
        current = self.get()
        for k, v in fields.items():
            if v is not None and hasattr(current, k):
                setattr(current, k, v)
        atomic_write_json(self.path, asdict(current))
        return current

@dataclass
class CustomWorkflow:
    id: str
    name: str
    workflow: dict = field(default_factory=dict)
    prompt_node_id: str = ""
    prompt_input_key: str = "text"

class CustomWorkflowStore:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "custom_workflows.json")

    def _load(self) -> list[CustomWorkflow]:
        raw = read_json_store(self.path, list)
        if raw is None:
            return []
        workflows = []
        for item in raw:
            if not isinstance(item, dict) or "id" not in item or "name" not in item:
                continue
            workflows.append(CustomWorkflow(
                id=item["id"], name=item["name"], workflow=item.get("workflow") or {},
                prompt_node_id=item.get("prompt_node_id", ""),
                prompt_input_key=item.get("prompt_input_key", "text"),
            ))
        return workflows

    def _save(self, workflows: list[CustomWorkflow]) -> None:
        atomic_write_json(self.path, [asdict(w) for w in workflows])

    def list(self) -> list[CustomWorkflow]:
        return self._load()

    def get(self, workflow_id: str) -> CustomWorkflow | None:
        for w in self._load():
            if w.id == workflow_id:
                return w
        return None

    @holds_file_lock()
    def add(self, name: str, workflow: dict, prompt_node_id: str, prompt_input_key: str = "text") -> CustomWorkflow:
        workflows = self._load()
        entry = CustomWorkflow(id=uuid.uuid4().hex[:12], name=name, workflow=workflow,
                                prompt_node_id=prompt_node_id, prompt_input_key=prompt_input_key)
        workflows.append(entry)
        self._save(workflows)
        return entry

    @holds_file_lock()
    def delete(self, workflow_id: str) -> bool:
        workflows = self._load()
        remaining = [w for w in workflows if w.id != workflow_id]
        if len(remaining) == len(workflows):
            return False
        self._save(remaining)
        return True

@dataclass
class GeneratedFile:
    id: str
    kind: str
    filename: str
    content_type: str
    source: str = ""
    created: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    temporary_chat: str = ""
    used: float = 0

    def last_use(self) -> float | None:
        try:
            return max(datetime.fromisoformat(self.created).timestamp(), self.used)
        except (ValueError, OverflowError, OSError):
            return None

GENERATED_ID = re.compile(r"[0-9a-f]{12}")
TEXTS_OF_A_RECORD = ("kind", "filename", "content_type", "source", "created", "temporary_chat")

def _is_readable(item) -> bool:
    return isinstance(item, dict) and isinstance(item.get("id"), str) and is_a_number(item.get("used", 0)) \
        and all(isinstance(item.get(name, ""), str) for name in TEXTS_OF_A_RECORD)

class GeneratedFileStore:
    def __init__(self, data_dir: str):
        self.index_path = os.path.join(data_dir, GENERATED_INDEX)
        self.data_dir = data_dir
        self.files_dir = os.path.join(data_dir, "generated")
        make_folder(self.files_dir)

    def _load(self) -> list[GeneratedFile]:
        raw = read_json_store(self.index_path, list)
        if raw is None:
            return []
        entries = []
        for item in raw:
            if not _is_readable(item):
                continue
            entries.append(GeneratedFile(
                id=item["id"], kind=item.get("kind", ""), filename=item.get("filename", ""),
                content_type=item.get("content_type", "application/octet-stream"),
                source=item.get("source", ""), created=item.get("created", ""),
                temporary_chat=item.get("temporary_chat", ""), used=item.get("used", 0),
            ))
        return entries

    def _save(self, entries: list[GeneratedFile]) -> None:
        unreadable = [item for item in read_json_store(self.index_path, list) or [] if not _is_readable(item)]
        atomic_write_json(self.index_path, [*unreadable, *(asdict(e) for e in entries)])

    def list(self) -> list[GeneratedFile]:
        return sorted(self._load(), key=lambda e: e.created, reverse=True)

    def get(self, file_id: str) -> GeneratedFile | None:
        for e in self._load():
            if e.id == file_id:
                return e
        return None

    def path_for(self, entry: GeneratedFile) -> str:
        return os.path.join(self.files_dir, entry.id + os.path.splitext(entry.filename)[1])

    @holds_file_lock("index_path")
    def add(self, kind: str, filename: str, content_type: str, data: bytes, source: str = "",
            temporary_chat: str = "") -> GeneratedFile:
        entries = self._load()
        entry = GeneratedFile(id=uuid.uuid4().hex[:12], kind=kind, filename=filename,
                               content_type=content_type, source=source, temporary_chat=temporary_chat)
        with open_new_file(self.path_for(entry)) as f:
            f.write(data)
        entries.append(entry)
        self._save(entries)
        return entry

    @holds_file_lock("index_path")
    def delete(self, file_id: str) -> bool:
        entries = self._load()
        target = next((e for e in entries if e.id == file_id), None)
        if not target:
            return False
        self._remove_data(target)
        self._save([e for e in entries if e.id != file_id])
        return True

    def _remove_data(self, entry: GeneratedFile) -> None:
        file_path = self.path_for(entry)
        try:
            os.remove(file_path)
        except FileNotFoundError:
            logger.debug("generated file %s was already gone", file_path)
        except OSError as error:
            logger.warning("could not remove generated file %s, so it stays on disk: %s", file_path, error)

    @holds_file_lock("index_path")
    def _change_marked(self, is_meant: Callable[[GeneratedFile], bool], **fields) -> None:
        entries = self._load()
        meant = [entry for entry in entries if entry.temporary_chat and is_meant(entry)]
        for entry in meant:
            for name, value in fields.items():
                setattr(entry, name, value)
        if meant:
            self._save(entries)

    def keep(self, ids: set[str]) -> None:
        self._change_marked(lambda entry: entry.id in ids, temporary_chat="")

    def note_use(self, chat: str, ids: set[str], now: float) -> None:
        self._change_marked(lambda entry: entry.temporary_chat == chat or entry.id in ids, used=now)

    def _remove_all(self, over: list[GeneratedFile]) -> int:
        for entry in over:
            self._remove_data(entry)
        if over:
            self._save([entry for entry in self._load() if entry not in over])
        return len(over)

    def _remove_temporary(self, is_over: Callable[[GeneratedFile], bool]) -> int:
        def marked():
            return [entry for entry in self._load()
                    if entry.temporary_chat and GENERATED_ID.fullmatch(entry.id) and is_over(entry)]
        return remove_unless_kept(self.data_dir, lock_for(self.index_path), marked, self.keep, self._remove_all)

    def end_temporary_chat(self, chat: str) -> int:
        return self._remove_temporary(lambda entry: entry.temporary_chat == chat)

    def prune_temporary(self, now: float) -> int:
        def was_left(entry: GeneratedFile) -> bool:
            last_use = entry.last_use()
            return last_use is not None and now - last_use >= KEEP_TEMPORARY_SECONDS
        return self._remove_temporary(was_left)
