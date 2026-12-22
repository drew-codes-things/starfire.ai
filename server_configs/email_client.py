from __future__ import annotations

import base64
import email as email_pkg
import imaplib
import ipaddress
import logging
import re
import smtplib
import socket
import ssl
import threading
from dataclasses import dataclass
from email.header import decode_header
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid

from email_store import EmailAccount
from mcp_oauth import is_public_address
from remote_text import decoded_text

logger = logging.getLogger(__name__)

def _decode(value: str | None) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded = []
    for text, enc in parts:
        if isinstance(text, bytes):
            decoded.append(decoded_text(text, enc))
        else:
            decoded.append(text)
    return "".join(decoded)

MAIL_TIMEOUT_SECONDS = 20
MEBIBYTE = 1024 * 1024
MAX_MESSAGE_BYTES = 25 * MEBIBYTE
MAX_BYTES_PER_MAIL_CONNECTION = 32 * MEBIBYTE
MEMORY_COST_PER_RESPONSE_LINE = 256
MAX_SMTP_REPLY_BYTES = 64 * 1024
MAX_SMTP_REPLY_LINE_BYTES = 2048
MESSAGE_CUT_NOTE = f"\n\n(the rest of this message is over {MAX_MESSAGE_BYTES // MEBIBYTE} MB and was not fetched)"
SIZE_IN_FETCH = re.compile(rb"RFC822\.SIZE (\d+)")
MAIL_DEADLINE_SECONDS = 60
MAIL_SERVER_UNREACHABLE = "could not reach the mail server"
SERVER_ANSWERS = (imaplib.IMAP4.error, smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused, RuntimeError)
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")
MESSAGE_UID = re.compile(r"[1-9][0-9]{0,9}")
LIST_LINE = re.compile(r'\([^)]*\)\s+(?:"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.+)', re.IGNORECASE | re.DOTALL)
QUOTED_NAME = re.compile(r'"(?P<text>(?:[^"\\]|\\.)*)"', re.DOTALL)
ESCAPED_CHARACTER = re.compile(r"\\(.)", re.DOTALL)
LOGGED_LINE_CHARS = 200
MAX_MAIL_TEXT_CHARS = 1000
PRINTABLE_ASCII = re.compile(r"[ -~]")
MODIFIED_UTF7_SHIFT = re.compile(r"&([A-Za-z0-9+,]*)-")
RULE_SEARCH_KEYS = {"from": "FROM", "subject": "SUBJECT"}


class MailHostRefused(ValueError):
    pass


class MailDeadlinePassed(TimeoutError):
    pass


class UnsafeMailValue(ValueError):
    pass


@dataclass(frozen=True)
class FolderState:
    uid_validity: int | None
    highest_uid: int
    checked_up_to: int


class MailTooLarge(imaplib.IMAP4.error):
    pass


class SmtpReplyTooLarge(RuntimeError):
    pass


class MailDeadline:

    def __init__(self, seconds: float):
        self.seconds = seconds
        self.expired = False
        self._lock = threading.Lock()
        self._copies: list[socket.socket] = []
        self._timer = threading.Timer(seconds, self.expire)
        self._timer.daemon = True

    def start(self) -> None:
        self._timer.start()

    def watch(self, sock: socket.socket) -> None:
        copy = sock.dup()
        with self._lock:
            self._copies.append(copy)
            expired = self.expired
        if expired:
            _cut(copy)
            raise MailDeadlinePassed(f"the mail server took longer than {self.seconds:g}s")

    def expire(self) -> None:
        with self._lock:
            self.expired = True
            copies = list(self._copies)
        for copy in copies:
            _cut(copy)

    def finish(self) -> None:
        self._timer.cancel()
        with self._lock:
            copies, self._copies = self._copies, []
        for copy in copies:
            copy.close()


def _cut(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError as error:
        logger.debug("mail socket was already closed when its deadline passed: %s", error)


_operation = threading.local()


def _watched(sock: socket.socket) -> socket.socket:
    deadline = getattr(_operation, "deadline", None)
    if deadline is not None:
        deadline.watch(sock)
    return sock


def call_with_deadline(seconds: float, action, *args, **kwargs):
    deadline = MailDeadline(seconds)
    _operation.deadline = deadline
    deadline.start()
    try:
        return action(*args, **kwargs)
    except Exception as error:
        if deadline.expired:
            raise MailDeadlinePassed(f"the mail server took longer than {seconds:g}s") from error
        raise
    finally:
        deadline.finish()
        _operation.deadline = None


def mail_server_address(host: str, port: int, allow_private_hosts: bool) -> str:
    try:
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise MailHostRefused(f"could not find the mail server {host}") from error
    addresses = [ipaddress.ip_address(str(answer[4][0]).split("%", 1)[0]) for answer in answers]
    if not addresses:
        raise MailHostRefused(f"could not find the mail server {host}")
    if not allow_private_hosts and not all(is_public_address(address) for address in addresses):
        raise MailHostRefused(f"{host} is not a public mail server; only an admin can use a private address")
    return str(addresses[0])


def describe_failure(error: Exception, show_details: bool) -> str:
    is_server_answer = isinstance(error, SERVER_ANSWERS) and not isinstance(error, imaplib.IMAP4.abort)
    if show_details or is_server_answer or isinstance(error, (MailHostRefused, UnsafeMailValue)):
        return str(error)
    logger.info("mail server connection failed: %s", error)
    return MAIL_SERVER_UNREACHABLE


class PinnedIMAP4SSL(imaplib.IMAP4_SSL):
    def __init__(self, host: str, port: int, *, address: str, ssl_context: ssl.SSLContext, timeout: float):
        self.pinned_address = address
        self.bytes_left = MAX_BYTES_PER_MAIL_CONNECTION
        self.stopped_for_size = False
        super().__init__(host, port, ssl_context=ssl_context, timeout=timeout)

    def _create_socket(self, timeout):
        sock = _watched(socket.create_connection((self.pinned_address, self.port), timeout))
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)

    def _spend(self, size: int) -> None:
        if self.stopped_for_size or size > self.bytes_left:
            self.stopped_for_size = True
            raise MailTooLarge(f"the mail server sent more than {MAX_BYTES_PER_MAIL_CONNECTION // MEBIBYTE} MB "
                               "for one mail request (each line counted with what it costs to keep), so it was stopped")
        self.bytes_left -= size

    def read(self, size):
        self._spend(size)
        return super().read(size)

    def readline(self):
        line = super().readline()
        self._spend(len(line) + MEMORY_COST_PER_RESPONSE_LINE)
        return line

    def logout(self):
        if not self.stopped_for_size:
            return super().logout()
        self.untagged_responses.clear()
        self.shutdown()
        return "BYE", [b"stopped after the mail server sent too much"]


class BoundedSmtpReplyFile:
    def __init__(self, file):
        self.file = file
        self.bytes_left = MAX_SMTP_REPLY_BYTES

    def start_reply(self) -> None:
        self.bytes_left = MAX_SMTP_REPLY_BYTES

    def readline(self, limit: int = -1) -> bytes:
        line = self.file.readline(MAX_SMTP_REPLY_LINE_BYTES + 1)
        if len(line) > MAX_SMTP_REPLY_LINE_BYTES:
            raise SmtpReplyTooLarge(f"the mail server sent a reply line over {MAX_SMTP_REPLY_LINE_BYTES} bytes, "
                                    "so it was stopped")
        self.bytes_left -= len(line)
        if self.bytes_left < 0:
            raise SmtpReplyTooLarge(f"the mail server sent more than {MAX_SMTP_REPLY_BYTES // 1024} KB "
                                    "in one reply, so it was stopped")
        return line

    def close(self) -> None:
        self.file.close()


class _PinnedSmtpSocket:
    def __init__(self, host: str, port: int, *, address: str, timeout: float, **options):
        self.pinned_address = address
        super().__init__(host, port, timeout=timeout, **options)

    def _connect_pinned(self, port, timeout) -> socket.socket:
        return _watched(socket.create_connection((self.pinned_address, port), timeout, self.source_address))

    def getreply(self):
        if self.file is None and self.sock is not None:
            self.file = BoundedSmtpReplyFile(self.sock.makefile("rb"))
        if isinstance(self.file, BoundedSmtpReplyFile):
            self.file.start_reply()
        try:
            return super().getreply()
        except SmtpReplyTooLarge:
            self.close()
            raise


class PinnedSMTP(_PinnedSmtpSocket, smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return self._connect_pinned(port, timeout)


class PinnedSMTPSSL(_PinnedSmtpSocket, smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        return self.context.wrap_socket(self._connect_pinned(port, timeout), server_hostname=self._host)


def _one_line(value, what: str) -> str:
    if not isinstance(value, str) or CONTROL_CHARACTERS.search(value):
        raise UnsafeMailValue(f"the {what} must be one line of text with no control characters, "
                             "so nothing was sent to the mail server")
    return value


def _mail_text(value, what: str) -> str:
    text = _one_line(value, what)
    if len(text) > MAX_MAIL_TEXT_CHARS:
        raise UnsafeMailValue(f"the {what} must be at most {MAX_MAIL_TEXT_CHARS} characters, "
                             "so nothing was sent to the mail server")
    return text


def _quoted(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _imap_quoted(value, what: str) -> str:
    return _quoted(_mail_text(value, what))


def _utf7_shift(characters: str) -> str:
    encoded = base64.b64encode(characters.encode("utf-16-be")).decode("ascii")
    return "&" + encoded.rstrip("=").replace("/", ",") + "-"


def modified_utf7(name: str) -> str:
    spelled, pending = [], ""
    for character in name:
        if not PRINTABLE_ASCII.fullmatch(character):
            pending += character
            continue
        if pending:
            spelled.append(_utf7_shift(pending))
            pending = ""
        spelled.append("&-" if character == "&" else character)
    if pending:
        spelled.append(_utf7_shift(pending))
    return "".join(spelled)


def _shifted_text(encoded: str) -> str:
    if not encoded:
        return "&"
    padded = encoded.replace(",", "/") + "=" * (-len(encoded) % 4)
    return base64.b64decode(padded, validate=True).decode("utf-16-be")


def from_modified_utf7(name: str) -> str:
    decoded, position = [], 0
    for shift in MODIFIED_UTF7_SHIFT.finditer(name):
        plain = name[position:shift.start()]
        if "&" in plain:
            raise ValueError(f"{name!r} has an & that does not start a modified UTF-7 run")
        decoded += [plain, _shifted_text(shift.group(1))]
        position = shift.end()
    if "&" in name[position:]:
        raise ValueError(f"{name!r} has an & that does not start a modified UTF-7 run")
    decoded.append(name[position:])
    return "".join(decoded)


def _is_modified_utf7_already(name: str) -> bool:
    if not name.isascii() or "&" not in name:
        return False
    try:
        return modified_utf7(from_modified_utf7(name)) == name
    except ValueError:
        return False


def _mailbox(folder) -> str:
    name = _mail_text(folder, "folder name")
    return _quoted(name if _is_modified_utf7_already(name) else modified_utf7(name))


def _message_uid(uid) -> str:
    spelled = str(uid) if isinstance(uid, (str, int)) and not isinstance(uid, bool) else ""
    if not MESSAGE_UID.fullmatch(spelled):
        raise UnsafeMailValue(f"{uid!r} is not a message uid; a uid is a whole number from the message list")
    return spelled


def _connect_imap(account: EmailAccount, password: str, allow_private_hosts: bool = False) -> imaplib.IMAP4_SSL:
    username = _imap_quoted(account.username or account.email_address, "mail username")
    _one_line(password, "mail password")
    address = mail_server_address(account.imap_host, account.imap_port, allow_private_hosts)
    conn = PinnedIMAP4SSL(account.imap_host, account.imap_port, address=address,
                          ssl_context=ssl.create_default_context(), timeout=MAIL_TIMEOUT_SECONDS)
    conn.login(username, password)
    return conn

def _strip_html(html: str) -> str:
    from html.parser import HTMLParser

    class _Stripper(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts: list[str] = []

        def handle_data(self, data):
            self.parts.append(data)

    stripper = _Stripper()
    stripper.feed(html)
    return "".join(stripper.parts)

def _named_charset(part: "email_pkg.message.Message") -> str:
    named = part.get_param("charset", "")
    return named[-1] if isinstance(named, tuple) else named

def _body_text(msg: "email_pkg.message.Message") -> str:
    if not msg.is_multipart():
        payload = msg.get_payload(decode=True)
        if payload is None:
            return msg.get_payload() or ""
        text = decoded_text(payload, _named_charset(msg))
        return _strip_html(text) if msg.get_content_type() == "text/html" else text

    plain = html = None
    for part in msg.walk():
        if "attachment" in str(part.get("Content-Disposition", "")):
            continue
        ctype = part.get_content_type()
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        text = decoded_text(payload, _named_charset(part))
        if ctype == "text/plain" and plain is None:
            plain = text
        elif ctype == "text/html" and html is None:
            html = text
    if plain is not None:
        return plain
    if html is not None:
        return _strip_html(html)
    return ""

def list_folders(account: EmailAccount, password: str, *, allow_private_hosts: bool = False) -> list[str]:
    conn = _connect_imap(account, password, allow_private_hosts)
    try:
        typ, data = conn.list()
        if typ != "OK":
            raise RuntimeError(f"LIST failed: {typ}")
        names = (_listed_folder_name(line) for line in data if line)
        return [name for name in names if name is not None]
    finally:
        conn.logout()

def _wire_folder_name(line: bytes | tuple) -> str | None:
    if isinstance(line, tuple):
        return line[1].decode("utf-8", errors="replace")
    decoded = line.decode("utf-8", errors="replace").strip()
    listed = LIST_LINE.fullmatch(decoded)
    if not listed:
        logger.warning("could not read a folder from the mail server's list: %r", decoded[:LOGGED_LINE_CHARS])
        return None
    name = listed["name"].strip()
    quoted = QUOTED_NAME.fullmatch(name)
    return ESCAPED_CHARACTER.sub(r"\1", quoted["text"]) if quoted else name

def _listed_folder_name(line: bytes | tuple) -> str | None:
    wire_name = _wire_folder_name(line)
    if wire_name is None:
        return None
    try:
        return from_modified_utf7(wire_name)
    except ValueError as error:
        logger.warning("could not read a folder name from the mail server's list: %s", error)
        return None

def list_messages(account: EmailAccount, password: str, folder: str = "INBOX", limit: int = 30,
                  *, allow_private_hosts: bool = False) -> list[dict]:
    mailbox = _mailbox(folder)
    conn = _connect_imap(account, password, allow_private_hosts)
    try:
        typ, _ = conn.select(mailbox, readonly=True)
        if typ != "OK":
            raise RuntimeError(f"cannot open folder '{folder}'")
        typ, data = conn.uid("search", None, "ALL")
        if typ != "OK":
            raise RuntimeError("SEARCH failed")
        uids = data[0].split()
        uids = list(reversed(uids[-limit:]))

        return _headers_of(conn, [uid.decode() for uid in uids])
    finally:
        conn.logout()

def _headers_of(conn, uids: list[str]) -> list[dict]:
    messages = []
    for uid in uids:
        typ, msg_data = conn.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)] FLAGS)")
        if typ != "OK" or not msg_data or msg_data[0] is None:
            continue
        flags_line = msg_data[0][0].decode("utf-8", errors="replace")
        msg = email_pkg.message_from_bytes(msg_data[0][1])
        messages.append({
            "uid": uid, "from": _decode(msg.get("From")), "to": _decode(msg.get("To")),
            "subject": _decode(msg.get("Subject")), "date": msg.get("Date", ""),
            "unread": "\\Seen" not in flags_line,
        })
    return messages

def _found_uids(data) -> list[int]:
    listed = data[0] if data and data[0] else b""
    return sorted(int(uid) for uid in listed.split() if uid.isdigit())

def _uid_validity(conn) -> int | None:
    _typ, data = conn.response("UIDVALIDITY")
    reported = [item for item in data or [] if item]
    return int(reported[-1]) if reported and reported[-1].isdigit() else None

def _rule_search(conn, key: str, text: str, after_uid: int):
    later_mail = f"{after_uid + 1}:*"
    if text.isascii():
        return conn.uid("search", None, "UID", later_mail, key, _quoted(text))
    conn.literal = text.encode("utf-8")
    return conn.uid("search", "CHARSET", "UTF-8", "UID", later_mail, key)

def rule_candidates(account: EmailAccount, password: str, folder: str, match_field: str, match_value: str,
                    after_uid: int, limit: int, *, allow_private_hosts: bool = False) -> tuple[FolderState, list[dict]]:
    mailbox, text = _mailbox(folder), _mail_text(match_value, "rule text")
    key = RULE_SEARCH_KEYS.get(match_field, RULE_SEARCH_KEYS["from"])
    conn = _connect_imap(account, password, allow_private_hosts)
    try:
        typ, _ = conn.select(mailbox, readonly=True)
        if typ != "OK":
            raise RuntimeError(f"cannot open folder '{folder}'")
        uid_validity = _uid_validity(conn)
        typ, every = conn.uid("search", None, "ALL")
        if typ != "OK":
            raise RuntimeError("SEARCH failed")
        highest = max(_found_uids(every), default=0)
        typ, found = _rule_search(conn, key, text, after_uid)
        if typ != "OK":
            raise RuntimeError("SEARCH failed")
        uids = [uid for uid in _found_uids(found) if uid > after_uid][:limit]
        checked_up_to = uids[-1] if len(uids) == limit else max(highest, after_uid, *uids)
        return FolderState(uid_validity, highest, checked_up_to), _headers_of(conn, [str(uid) for uid in uids])
    finally:
        conn.logout()

def check_folder_name(folder) -> None:
    _mailbox(folder)

def check_rule_text(text) -> None:
    _mail_text(text, "rule text")

def _message_size(conn: imaplib.IMAP4, uid: str) -> int | None:
    typ, data = conn.uid("fetch", uid, "(RFC822.SIZE)")
    if typ != "OK":
        return None
    for item in data or []:
        line = item[0] if isinstance(item, tuple) else item
        found = SIZE_IN_FETCH.search(line) if isinstance(line, bytes) else None
        if found:
            return int(found.group(1))
    return None


def _fits_whole(size: int | None) -> bool:
    return size is not None and size <= MAX_MESSAGE_BYTES


def read_message(account: EmailAccount, password: str, folder: str, uid: str, mark_seen: bool = True,
                 *, allow_private_hosts: bool = False) -> dict:
    mailbox, uid = _mailbox(folder), _message_uid(uid)
    conn = _connect_imap(account, password, allow_private_hosts)
    try:
        typ, _ = conn.select(mailbox)
        if typ != "OK":
            raise RuntimeError(f"cannot open folder '{folder}'")
        is_whole = _fits_whole(_message_size(conn, uid))
        part = "(BODY.PEEK[])" if is_whole else f"(BODY.PEEK[]<0.{MAX_MESSAGE_BYTES}>)"
        typ, msg_data = conn.uid("fetch", uid, part)
        if typ != "OK" or not msg_data or msg_data[0] is None:
            raise RuntimeError(f"message {uid} not found in '{folder}'")
        raw = msg_data[0][1]
        was_cut = not is_whole and len(raw) >= MAX_MESSAGE_BYTES
        msg = email_pkg.message_from_bytes(raw)
        result = {
            "uid": uid, "from": _decode(msg.get("From")), "to": _decode(msg.get("To")),
            "subject": _decode(msg.get("Subject")), "date": msg.get("Date", ""),
            "message_id": msg.get("Message-ID", ""), "body": _body_text(msg) + (MESSAGE_CUT_NOTE if was_cut else ""),
        }
        if mark_seen:
            conn.uid("store", uid, "+FLAGS", "\\Seen")
        return result
    finally:
        conn.logout()

def _search_text(conn, text: str):
    if text.isascii():
        return conn.uid("search", None, "TEXT", _quoted(text))
    conn.literal = text.encode("utf-8")
    return conn.uid("search", "CHARSET", "UTF-8", "TEXT")

def search_messages(account: EmailAccount, password: str, query: str, folder: str = "INBOX", limit: int = 20,
                    *, allow_private_hosts: bool = False) -> list[dict]:
    mailbox, search_text = _mailbox(folder), _mail_text(query, "search text")
    conn = _connect_imap(account, password, allow_private_hosts)
    try:
        typ, _ = conn.select(mailbox, readonly=True)
        if typ != "OK":
            raise RuntimeError(f"cannot open folder '{folder}'")
        typ, data = _search_text(conn, search_text)
        if typ != "OK":
            raise RuntimeError("SEARCH failed")
        uids = list(reversed(data[0].split()))[:limit]

        results = []
        for uid in uids:
            typ, msg_data = conn.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])")
            if typ != "OK" or not msg_data or msg_data[0] is None:
                continue
            msg = email_pkg.message_from_bytes(msg_data[0][1])
            results.append({
                "uid": uid.decode(), "from": _decode(msg.get("From")), "subject": _decode(msg.get("Subject")),
                "date": msg.get("Date", ""),
            })
        return results
    finally:
        conn.logout()

def mark_read(account: EmailAccount, password: str, folder: str, uid: str, read: bool = True,
              *, allow_private_hosts: bool = False) -> None:
    mailbox, uid = _mailbox(folder), _message_uid(uid)
    conn = _connect_imap(account, password, allow_private_hosts)
    try:
        conn.select(mailbox)
        flag_op = "+FLAGS" if read else "-FLAGS"
        conn.uid("store", uid, flag_op, "\\Seen")
    finally:
        conn.logout()

def archive_message(account: EmailAccount, password: str, folder: str, uid: str, archive_folder: str = "Archive",
                    *, allow_private_hosts: bool = False) -> None:
    mailbox, uid, archive_mailbox = _mailbox(folder), _message_uid(uid), _mailbox(archive_folder)
    conn = _connect_imap(account, password, allow_private_hosts)
    try:
        conn.select(mailbox)
        typ, _ = conn.uid("copy", uid, archive_mailbox)
        if typ != "OK":
            raise RuntimeError(f"could not copy to '{archive_folder}' - does that folder exist?")
        conn.uid("store", uid, "+FLAGS", "\\Deleted")
        conn.expunge()
    finally:
        conn.logout()

def delete_message(account: EmailAccount, password: str, folder: str, uid: str,
                   *, allow_private_hosts: bool = False) -> None:
    mailbox, uid = _mailbox(folder), _message_uid(uid)
    conn = _connect_imap(account, password, allow_private_hosts)
    try:
        conn.select(mailbox)
        conn.uid("store", uid, "+FLAGS", "\\Deleted")
        conn.expunge()
    finally:
        conn.logout()

def send_message(account: EmailAccount, password: str, to: str, subject: str, body: str,
                  in_reply_to: str | None = None, *, allow_private_hosts: bool = False) -> None:
    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = account.email_address
    msg["To"] = to
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to

    smtp_host = account.smtp_host or account.imap_host.replace("imap", "smtp", 1)
    address = mail_server_address(smtp_host, account.smtp_port, allow_private_hosts)
    context = ssl.create_default_context()
    if account.smtp_port == 465:
        server = PinnedSMTPSSL(smtp_host, account.smtp_port, address=address, timeout=MAIL_TIMEOUT_SECONDS,
                               context=context)
    else:
        server = PinnedSMTP(smtp_host, account.smtp_port, address=address, timeout=MAIL_TIMEOUT_SECONDS)
        server.starttls(context=context)
    try:
        server.login(account.username or account.email_address, password)
        server.send_message(msg)
    finally:
        _say_goodbye(server, smtp_host)

def _say_goodbye(server: smtplib.SMTP, smtp_host: str) -> None:
    try:
        server.quit()
    except smtplib.SMTPServerDisconnected as error:
        logger.info("%s had already closed the SMTP connection: %s", smtp_host, error)
        server.close()

def reply_message(account: EmailAccount, password: str, folder: str, uid: str, body: str,
                  *, allow_private_hosts: bool = False) -> None:
    original = read_message(account, password, folder, uid, mark_seen=False, allow_private_hosts=allow_private_hosts)
    subject = original["subject"]
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"
    reply_to = original["from"]
    send_message(account, password, reply_to, subject, body, in_reply_to=original["message_id"] or None,
                 allow_private_hosts=allow_private_hosts)
