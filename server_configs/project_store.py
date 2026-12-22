from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shutil
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace

from atomic_io import (UnreadableStoreKept, atomic_write_json, holds_file_lock, lock_for, read_json_store, set_aside_copies,
                       stores_that_could_not_be_opened)
from documents_store import DocumentStore
from memory_store import MemoryStore

PROJECTS_SUBDIR = "projects"
PROJECT_ID_RE = re.compile(r"^[0-9a-f]{12}$")
MAX_PROJECT_NAME_LENGTH = 60
ACCOUNT_SCOPE = "account"
PROJECT_SCOPE = "project"
VERSION_CHARS = 16
UNNAMED_PROJECT = "Unnamed project"


class ProjectGone(ValueError):
    pass


class ProjectChanged(RuntimeError):
    pass


@dataclass
class Project:
    id: str
    name: str
    instructions: str = ""
    created: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def version(self) -> str:
        return hashlib.sha256(json.dumps([self.name, self.instructions]).encode()).hexdigest()[:VERSION_CHARS]


def _text_or(value, otherwise: str) -> str:
    return value if isinstance(value, str) else otherwise


class ProjectMemory(MemoryStore):

    def __init__(self, directory: str, writable):
        super().__init__(directory)
        self._writable = writable

    def _save(self, entries) -> None:
        with self._writable():
            super()._save(entries)


class ProjectFiles(DocumentStore):

    def __init__(self, directory: str, writable):
        super().__init__(directory)
        self._writable = writable

    def _keep_original(self, *args) -> None:
        with self._writable():
            super()._keep_original(*args)

    def _save_raw(self, data: dict) -> None:
        with self._writable():
            super()._save_raw(data)


class ProjectStore:

    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, "projects.json")
        self.root = os.path.join(data_dir, PROJECTS_SUBDIR)

    def _load(self) -> list[Project]:
        raw = read_json_store(self.path, list)
        if raw is None:
            return []
        return [Project(id=item["id"], name=_text_or(item["name"], UNNAMED_PROJECT),
                        instructions=_text_or(item.get("instructions"), ""), created=_text_or(item.get("created"), ""))
                for item in raw
                if isinstance(item, dict) and PROJECT_ID_RE.match(_text_or(item.get("id"), "")) and "name" in item]

    def _readable(self) -> list[Project]:
        try:
            return self._load()
        except UnreadableStoreKept:
            return []

    def _save(self, projects: list[Project]) -> None:
        atomic_write_json(self.path, [asdict(p) for p in projects])

    @staticmethod
    def clean_name(name: str) -> str:
        cleaned = " ".join(name.split())[:MAX_PROJECT_NAME_LENGTH]
        if not cleaned:
            raise ValueError("project name is empty")
        return cleaned

    def list(self) -> list[Project]:
        return sorted(self._readable(), key=lambda p: p.name.lower())

    def get(self, project_id: str) -> Project | None:
        return next((p for p in self._readable() if p.id == project_id), None)

    def list_was_damaged(self) -> bool:
        return os.path.realpath(self.path) in stores_that_could_not_be_opened() or any(original == self.path for _, original in set_aside_copies(self.data_dir))

    def _directory(self, project_id: str) -> str:
        if not PROJECT_ID_RE.match(project_id or ""):
            raise ValueError("not a project id")
        return os.path.join(self.root, project_id)

    @contextmanager
    def _writable(self, project_id: str):
        with lock_for(self.path):
            if not self.get(project_id):
                raise ProjectGone("this project was deleted or can't be found, so nothing was saved to it")
            os.makedirs(self._directory(project_id), exist_ok=True)
            yield

    def stores(self, project_id: str) -> SimpleNamespace:
        directory = self._directory(project_id)
        writable = functools.partial(self._writable, project_id)
        return SimpleNamespace(memory=ProjectMemory(directory, writable), documents=ProjectFiles(directory, writable))

    def stored_document_bytes(self) -> int:
        return sum(self.stores(p.id).documents.stored_bytes() for p in self._readable())

    @holds_file_lock()
    def add(self, name: str, instructions: str = "") -> Project:
        projects = self._load()
        project = Project(id=uuid.uuid4().hex[:12], name=self.clean_name(name), instructions=instructions.strip())
        os.makedirs(self._directory(project.id), exist_ok=True)
        projects.append(project)
        self._save(projects)
        return project

    @holds_file_lock()
    def update(self, project_id: str, name: str | None = None, instructions: str | None = None,
               based_on: str | None = None) -> Project | None:
        projects = self._load()
        project = next((p for p in projects if p.id == project_id), None)
        if not project:
            return None
        stored_version = project.version
        if name is not None:
            project.name = self.clean_name(name)
        if instructions is not None:
            project.instructions = instructions.strip()
        if based_on not in (None, stored_version) and project.version != stored_version:
            raise ProjectChanged("this project was changed somewhere else since you opened it, so nothing was saved. "
                                 "Copy what you typed, then open the project again")
        self._save(projects)
        return project

    @holds_file_lock()
    def delete(self, project_id: str) -> bool:
        projects = self._load()
        remaining = [p for p in projects if p.id != project_id]
        if len(remaining) == len(projects):
            return False
        directory = self._directory(project_id)
        if os.path.isdir(directory):
            shutil.rmtree(directory)
        self._save(remaining)
        return True


class ProjectDocuments:

    def __init__(self, project_id: str, project: DocumentStore, account: DocumentStore):
        self.project_id = project_id
        self.project = project
        self.account = account

    async def search(self, query: str, k: int = 5) -> list[dict]:
        found = []
        for origin, store in (({"scope": PROJECT_SCOPE, "project_id": self.project_id}, self.project),
                              ({"scope": ACCOUNT_SCOPE}, self.account)):
            found += [{**passage, **origin} for passage in await store.search(query, k)]
        return found

    def reading(self, document_id: str) -> dict | None:
        return self.project.reading(document_id) or self.account.reading(document_id)


def with_instructions(project: Project | None, system: str | None) -> str | None:
    if not project or not project.instructions:
        return system
    return f"{project.instructions}\n\n{system}" if system else project.instructions


def move_note(source: Project | None, target: Project | None, source_is_missing: bool = False) -> str:
    if source_is_missing:
        before = ("This chat's project can't be found. Its memory and files are left as they are, and this chat stops "
                  "using them.")
    elif source:
        before = (f"Memory already saved in \"{source.name}\" stays in that project, and this chat stops using "
                  "its memory, files and instructions.")
    else:
        before = ("Memory already saved from this chat stays in your account memory, where your other chats "
                  "can still use it.")
    if target:
        after = (f"From now on this chat uses the instructions and files of \"{target.name}\", and what it "
                 "remembers is saved to that project only.")
    else:
        after = "From now on what this chat remembers is saved to your account memory."
    return (f"{before} {after} The messages move with the chat, including anything they quote from files "
            "or memory.")
