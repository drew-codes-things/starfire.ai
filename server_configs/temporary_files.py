from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterator

from atomic_io import atomic_write_json, lock_for, read_json_store
from config import config

logger = logging.getLogger(__name__)

KEEP_TEMPORARY_SECONDS = 24 * 3600
GENERATED_INDEX = "generated_files.json"
FILE_ID = re.compile(r"(?:(?<![0-9a-f])|(?<=%[0-9a-f]{2}))(?:[0-9a-f]{32}|[0-9a-f]{12})(?![0-9a-f])")
OWN_FILES_OF_THE_STORES = frozenset({"attachments", "generated", GENERATED_INDEX})
CHANNELS = "channels"
UPLOADS_OF_A_CHANNEL = frozenset({"files"})
NAMED_IN_THE_SHARED_MEMORY = "files_named_in_shared_memory.json"
LOCK_OR_UNFINISHED = re.compile(r"\.lock$|^\..*\.tmp$")


def seconds_now() -> float:
    return time.time()


def is_a_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def file_ids_in(kept) -> set[str]:
    return set(FILE_ID.findall(kept if isinstance(kept, str) else json.dumps(kept, ensure_ascii=False)))


def _files_below(folder: str, left_out: frozenset[str] = frozenset()) -> Iterator[str]:
    for entry in os.scandir(folder):
        if entry.name in left_out or LOCK_OR_UNFINISHED.search(entry.name):
            continue
        if entry.is_dir() and not entry.name.endswith(".json"):
            yield from _files_below(entry.path)
        else:
            yield entry.path


def _files_that_can_name_a_file(data_dir: str) -> Iterator[str]:
    yield from _files_below(data_dir, OWN_FILES_OF_THE_STORES)
    channels = os.path.join(config.data_dir, CHANNELS)
    for channel in os.scandir(channels) if os.path.lexists(channels) else ():
        if channel.is_dir():
            yield from _files_below(channel.path, UPLOADS_OF_A_CHANNEL)
    if os.path.lexists(_named_in_the_shared_memory()):
        yield _named_in_the_shared_memory()


def ids_something_kept_names(data_dir: str, ids: set[str], searched: dict[str, tuple]) -> set[str]:
    named = set()
    for path in _files_that_can_name_a_file(data_dir) if ids else ():
        found = os.stat(path)
        version = (found.st_ino, found.st_mtime_ns, found.st_size)
        if searched.get(path) == version:
            continue
        searched[path] = version
        with open(path, "rb") as kept:
            content = kept.read()
        named |= {file_id for file_id in ids - named if file_id.encode() in content}
    return named


def remove_unless_kept(data_dir: str, lock, marked: Callable[[], list], keep: Callable[[set[str]], None],
                       remove: Callable[[list], int]) -> int:
    ids, searched = {file.id for file in marked()}, {}
    keep(ids_something_kept_names(data_dir, ids, searched))
    with lock:
        keep(ids_something_kept_names(data_dir, ids, searched))
        return remove([file for file in marked() if file.id in ids])


def _named_in_the_shared_memory() -> str:
    return os.path.join(config.data_dir, NAMED_IN_THE_SHARED_MEMORY)


def remember_for_the_shared_memory(saved) -> None:
    path, ids = _named_in_the_shared_memory(), file_ids_in(saved)
    with lock_for(path):
        known = set(read_json_store(path, list) or [])
        if ids - known:
            atomic_write_json(path, sorted(known | ids))


def keep_files_used_in(stores: tuple, kept) -> None:
    ids = file_ids_in(kept)
    for store in stores if ids else ():
        try:
            store.keep(ids)
        except OSError as error:
            logger.warning("the files of something that was saved could not be looked at: %s", error)
