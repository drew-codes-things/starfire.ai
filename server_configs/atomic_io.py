import errno
import functools
import glob
import json
import logging
import os
import tempfile
import threading
import time
from collections.abc import Callable

if os.name == "nt":
    import msvcrt

    def try_file_lock(descriptor: int) -> None:
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
else:
    import fcntl

    def try_file_lock(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)

logger = logging.getLogger(__name__)

_locks_by_path: dict[str, threading.RLock] = {}
_locks_by_path_guard = threading.Lock()
_unopenable_stores: dict[str, str] = {}
_unopenable_stores_guard = threading.Lock()
SET_ASIDE_PATTERNS = ("*.unreadable-*", os.path.join("users", "*", "*.unreadable-*"),
                      os.path.join("users", "*", "projects", "*", "*.unreadable-*"),
                      os.path.join("channels", "*", "*.unreadable-*"),
                      os.path.join("channels", "*", "messages", "*.unreadable-*"))
SET_ASIDE_MARK = ".unreadable-"
REPLACE_ATTEMPTS = 10
REPLACE_PAUSE_SECONDS = 0.05
LOCK_FILE_SUFFIX = ".lock"
LOCK_FILE_MODE = 0o600
PROCESS_LOCK_WAIT_SECONDS = 30
PROCESS_LOCK_RETRY_SECONDS = 0.01
NO_FILE_LOCKS_HERE = frozenset({errno.ENOLCK, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS})

class StoreBusy(TimeoutError):
    pass

class AccountIsClosed(OSError):
    pass

def _no_account_is_closed(path: str) -> bool:
    return False

_belongs_to_a_closed_account: Callable[[str], bool] = _no_account_is_closed

def refuse_new_files_where(belongs_to_a_closed_account: Callable[[str], bool]) -> None:
    global _belongs_to_a_closed_account
    _belongs_to_a_closed_account = belongs_to_a_closed_account

def _refuse_making_for_a_closed_account(path: str) -> None:
    if not os.path.lexists(path) and _belongs_to_a_closed_account(os.path.abspath(path)):
        raise AccountIsClosed("this account is disabled or removed, so nothing new is kept for it")

def make_folder(path: str) -> None:
    _refuse_making_for_a_closed_account(path)
    os.makedirs(path, exist_ok=True)

def open_new_file(path: str):
    _refuse_making_for_a_closed_account(path)
    return open(path, "wb")

def lock_for(path: str) -> threading.RLock:
    resolved = os.path.realpath(path)
    with _locks_by_path_guard:
        return _locks_by_path.setdefault(resolved, threading.RLock())

def lock_between_processes(descriptor: int, path: str) -> None:
    deadline = time.monotonic() + PROCESS_LOCK_WAIT_SECONDS
    while True:
        try:
            try_file_lock(descriptor)
            return
        except (BlockingIOError, PermissionError) as error:
            if time.monotonic() >= deadline:
                raise StoreBusy(f"another process kept {path} locked for {PROCESS_LOCK_WAIT_SECONDS} s") from error
        except OSError as error:
            if error.errno not in NO_FILE_LOCKS_HERE:
                raise
            logger.warning("%s is not guarded against other processes, its disk has no file locks: %s", path, error)
            return
        time.sleep(PROCESS_LOCK_RETRY_SECONDS)

class ProcessLock:
    def __init__(self, path: str):
        self.path = path
        self._thread_lock = lock_for(path)
        self._descriptor = -1

    def __enter__(self) -> None:
        self._thread_lock.acquire()
        try:
            descriptor = os.open(self.path + LOCK_FILE_SUFFIX, os.O_RDWR | os.O_CREAT, LOCK_FILE_MODE)
            try:
                lock_between_processes(descriptor, self.path)
            except BaseException:
                os.close(descriptor)
                raise
            self._descriptor = descriptor
        except BaseException:
            self._thread_lock.release()
            raise

    def __exit__(self, *_exception) -> None:
        try:
            os.close(self._descriptor)
        finally:
            self._thread_lock.release()

def holds_file_lock(path_attribute: str = "path", lock_of=lock_for):
    def decorate(method):
        @functools.wraps(method)
        def locked(self, *args, **kwargs):
            with lock_of(getattr(self, path_attribute)):
                return method(self, *args, **kwargs)
        return locked
    return decorate

def discard_temp_file(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        logger.debug("temp file %s was already gone", path)
    except OSError as error:
        logger.warning("could not remove temp file %s: %s", path, error)

def _replace_once_nobody_holds_it(tmp_file: str, path: str) -> None:
    for _ in range(REPLACE_ATTEMPTS - 1):
        try:
            os.replace(tmp_file, path)
            return
        except PermissionError as error:
            logger.debug("%s is held by another program, trying again: %s", path, error)
            time.sleep(REPLACE_PAUSE_SECONDS)
    os.replace(tmp_file, path)

def atomic_write_json(path: str, data) -> None:
    _refuse_making_for_a_closed_account(path)
    directory, name = os.path.split(os.path.abspath(path))
    descriptor, tmp_file = tempfile.mkstemp(dir=directory, prefix=f".{name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        _replace_once_nobody_holds_it(tmp_file, path)
    except BaseException:
        discard_temp_file(tmp_file)
        raise

def set_aside_unreadable(path: str) -> str:
    first_choice = f"{path}.unreadable-{time.strftime('%Y%m%d-%H%M%S')}"
    aside, copy_number = first_choice, 1
    while os.path.lexists(aside):
        copy_number += 1
        aside = f"{first_choice}-{copy_number}"
    os.replace(path, aside)
    return aside

class StoreHasWrongShape(ValueError):
    pass

STORE_PROBLEM_FOR_USERS = "a data file could not be opened; an admin has been told"

class UnreadableStoreKept(OSError):
    def __init__(self, path: str, detail: str):
        super().__init__(STORE_PROBLEM_FOR_USERS)
        self.path = path
        self.detail = detail

UNPARSABLE_STORE_ERRORS = (ValueError, RecursionError)

def _report_store_kept(path: str, reason: str, detail: str) -> UnreadableStoreKept:
    logger.warning("%s; it was left where it is and the request failed", detail)
    with _unopenable_stores_guard:
        _unopenable_stores[os.path.realpath(path)] = reason
    return UnreadableStoreKept(path, detail)

def _store_could_not_be_opened(path: str, error: Exception) -> UnreadableStoreKept:
    return _report_store_kept(path, str(error), f"could not read {path} ({error})")

def json_kept_in_place(path: str, expected_type: type, made_from: Callable = lambda raw: raw):
    try:
        raw = made_from(_parsed_store(path, expected_type))
    except FileNotFoundError:
        raise
    except (OSError, ValueError, RecursionError) as error:
        raise _store_could_not_be_opened(path, error) from error
    _store_opened(path)
    return raw

def json_from_store(path: str):
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        raise
    except OSError as error:
        raise _store_could_not_be_opened(path, error) from error
    _store_opened(path)
    return raw

def _store_opened(path: str) -> None:
    if not _unopenable_stores:
        return
    with _unopenable_stores_guard:
        _unopenable_stores.pop(os.path.realpath(path), None)

def stores_that_could_not_be_opened() -> dict[str, str]:
    with _unopenable_stores_guard:
        return dict(_unopenable_stores)

def set_aside_copies(data_dir: str) -> list[tuple[str, str]]:
    found = []
    for pattern in SET_ASIDE_PATTERNS:
        for aside in sorted(glob.glob(os.path.join(glob.escape(data_dir), pattern))):
            found.append((aside, aside.rsplit(SET_ASIDE_MARK, 1)[0]))
    return found

def set_aside_copies_of(path: str) -> list[str]:
    return glob.glob(f"{glob.escape(path)}{SET_ASIDE_MARK}*")

def _parsed_store(path: str, expected_type: type):
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    if not isinstance(raw, expected_type):
        raise StoreHasWrongShape(f"it holds a {type(raw).__name__}, not a {expected_type.__name__}")
    return raw

def _set_aside_if_still_unreadable(path: str, expected_type: type, made_from: Callable):
    with lock_for(path):
        try:
            return made_from(_parsed_store(path, expected_type))
        except FileNotFoundError:
            return None
        except UNPARSABLE_STORE_ERRORS as error:
            reason = str(error)
        except OSError as error:
            raise _store_could_not_be_opened(path, error) from error
        try:
            aside = set_aside_unreadable(path)
        except OSError as move_error:
            raise _report_store_kept(path, f"{reason}; moving it aside failed too ({move_error})",
                                     f"could not read {path} ({reason}) and could not move it aside "
                                     f"({move_error})") from move_error
    logger.error("could not read %s (%s), so it was moved to %s and a new empty one is used", path, reason, aside)
    return None

def read_json_store(path: str, expected_type: type, made_from: Callable = lambda raw: raw):
    try:
        parsed = made_from(_parsed_store(path, expected_type))
    except FileNotFoundError:
        _store_opened(path)
        return None
    except UNPARSABLE_STORE_ERRORS:
        _store_opened(path)
        return _set_aside_if_still_unreadable(path, expected_type, made_from)
    except OSError as error:
        raise _store_could_not_be_opened(path, error) from error
    _store_opened(path)
    return parsed
