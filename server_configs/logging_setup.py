import logging
import os
import re
import sys
from urllib.parse import urlsplit

APP_LOG_LEVEL = logging.INFO
LOG_FORMAT = "%(levelname)s %(name)s: %(message)s"
APP_MODULES_DIR = os.path.dirname(os.path.abspath(__file__))
ENTRY_POINT_LOGGERS = ("__main__", "server")
LOGGERS_WITH_STRUCTURED_ARGS = ("uvicorn.access",)
UNREADABLE_ADDRESS = "(an address that could not be read)"
ADDRESS_START = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
AUTHORITY_END = re.compile(r"[/?#\n]|$")
HOST_AND_PATH = re.compile(r"[^\s'\"<>?#]*")
QUERY_OR_FRAGMENT = re.compile(r"[?#]\S*")
ILLEGAL_HEADER = re.compile(r"(illegal header (?:name|value|line)).*", re.IGNORECASE)


def logged_address(url) -> str:
    if not isinstance(url, str):
        return UNREADABLE_ADDRESS
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return UNREADABLE_ADDRESS
    if not parts.scheme or not host:
        return UNREADABLE_ADDRESS
    shown_host = f"[{host}]" if ":" in host else host
    shown_port = f":{port}" if port is not None else ""
    return f"{parts.scheme}://{shown_host}{shown_port}{parts.path}"


def _address_end(text: str, after_scheme: int) -> int:
    authority_end = AUTHORITY_END.search(text, after_scheme).start()
    userinfo_end = text.rfind("@", after_scheme, authority_end)
    host_start = after_scheme if userinfo_end == -1 else userinfo_end + 1
    path_end = HOST_AND_PATH.match(text, host_start).end()
    rest = QUERY_OR_FRAGMENT.match(text, path_end)
    return rest.end() if rest else path_end


def with_logged_addresses(text) -> str:
    text = str(text)
    shown, position = [], 0
    for start in ADDRESS_START.finditer(text):
        if start.start() < position:
            continue
        end = _address_end(text, start.end())
        shown += [text[position:start.start()], logged_address(text[start.start():end])]
        position = end
    shown.append(text[position:])
    return ILLEGAL_HEADER.sub(r"\1 (left out)", "".join(shown))


def _redact_addresses(record: logging.LogRecord) -> None:
    if record.name in LOGGERS_WITH_STRUCTURED_ARGS:
        return
    try:
        message = record.getMessage()
    except (TypeError, ValueError):
        return
    record.msg, record.args = with_logged_addresses(message), None
    if record.exc_info and not record.exc_text:
        record.exc_text = logging.Formatter().formatException(record.exc_info)
    if record.exc_text:
        record.exc_text = with_logged_addresses(record.exc_text)


def redact_addresses_in_every_log_record() -> None:
    make_plain_record = logging.getLogRecordFactory()
    if getattr(make_plain_record, "redacts_addresses", False):
        return

    def make_redacted_record(*args, **kwargs) -> logging.LogRecord:
        record = make_plain_record(*args, **kwargs)
        _redact_addresses(record)
        return record

    make_redacted_record.redacts_addresses = True
    logging.setLogRecordFactory(make_redacted_record)


def app_logger_names() -> list[str]:
    modules = sorted(name[:-len(".py")] for name in os.listdir(APP_MODULES_DIR) if name.endswith(".py"))
    return [*ENTRY_POINT_LOGGERS, *modules]


def configure_logging() -> None:
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter(LOG_FORMAT))
        root.addHandler(handler)
    for name in app_logger_names():
        logging.getLogger(name).setLevel(APP_LOG_LEVEL)
    redact_addresses_in_every_log_record()


ACCESS_LOGGER = "uvicorn.access"
ACCESS_PATH_ARG = 2


class AccessLogQueryFilter(logging.Filter):
    def __init__(self):
        super().__init__()
        self.paths: set[str] = set()

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not isinstance(args, tuple) or len(args) <= ACCESS_PATH_ARG or not isinstance(args[ACCESS_PATH_ARG], str):
            return True
        path, has_query, _query = args[ACCESS_PATH_ARG].partition("?")
        if has_query and path in self.paths:
            record.args = (*args[:ACCESS_PATH_ARG], path, *args[ACCESS_PATH_ARG + 1:])
        return True


def hide_access_log_query(path: str) -> None:
    access = logging.getLogger(ACCESS_LOGGER)
    installed = next((found for found in access.filters if isinstance(found, AccessLogQueryFilter)), None)
    if installed is None:
        installed = AccessLogQueryFilter()
        access.addFilter(installed)
    installed.paths.add(path)
