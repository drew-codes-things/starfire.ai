import asyncio
import imaplib
import os
import re
import socket
import sys
import threading
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import pytest

import builtin_tools
import email_client
from api_key_manager import APIKeyManager
from email_store import EmailAccount, EmailAccountStore

PASSWORD = "app-password"
PUBLIC_ADDRESS = "93.184.215.14"
WAIT_SECONDS = 20
ACCOUNT = EmailAccount(id="acc1", label="Home", email_address="me@home.example", imap_host="imap.home.example",
                       imap_port=993, smtp_host="", smtp_port=587, username="")
SMUGGLED = "INBOX\r\nX2 UID STORE 1:* +FLAGS (\\Deleted)\r\nX3 EXPUNGE"
MAIL_CHANGING_WORDS = ("STORE", "EXPUNGE", "COPY", "DELETE")
LITERAL_AT_END = re.compile(rb"\{(\d+)\}$")


class RecordingImapServer:

    def __init__(self):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.lines: list[str] = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            with connection:
                connection.settimeout(WAIT_SECONDS)
                self._answer(connection.makefile("rwb"))

    def _answer(self, stream):
        stream.write(b"* OK fake mail server ready\r\n")
        stream.flush()
        try:
            for raw in stream:
                line = self._with_literals(stream, raw.rstrip(b"\r\n")).decode("utf-8", "replace")
                self.lines.append(line)
                tag, _, rest = line.partition(" ")
                words = rest.upper().split()
                stream.write(self._reply(tag, words).encode())
                stream.flush()
                if words[:1] == ["LOGOUT"]:
                    return
        except OSError:
            return

    @staticmethod
    def _with_literals(stream, line: bytes) -> bytes:
        literal = LITERAL_AT_END.search(line)
        while literal:
            stream.write(b"+ go ahead\r\n")
            stream.flush()
            text = stream.read(int(literal.group(1)))
            rest = stream.readline().rstrip(b"\r\n")
            line = line[:literal.start()] + b"{literal:" + text + b"}" + rest
            literal = LITERAL_AT_END.search(line)
        return line

    @staticmethod
    def _reply(tag: str, words: list[str]) -> str:
        first = words[0] if words else ""
        if first == "CAPABILITY":
            return f"* CAPABILITY IMAP4rev1\r\n{tag} OK done\r\n"
        if first in ("SELECT", "EXAMINE"):
            return f"* 1 EXISTS\r\n{tag} OK done\r\n"
        if words[:2] == ["UID", "SEARCH"]:
            return f"* SEARCH\r\n{tag} OK done\r\n"
        if first == "LOGOUT":
            return f"* BYE logging out\r\n{tag} OK done\r\n"
        return f"{tag} OK done\r\n"

    def commands(self) -> list[str]:
        return [line.partition(" ")[2] for line in self.lines]

    def mail_changes(self) -> list[str]:
        return [command for command in self.commands() if any(word in command.upper() for word in MAIL_CHANGING_WORDS)]

    def close(self):
        self.listener.close()


@pytest.fixture
def server(monkeypatch):
    fake = RecordingImapServer()
    real_lookup = socket.getaddrinfo

    def resolve(host, port, *args, **kwargs):
        if host == ACCOUNT.imap_host:
            return [(2, 1, 6, "", (PUBLIC_ADDRESS, port))]
        return real_lookup(host, port, *args, **kwargs)

    def plain_connection(host, port, **options):
        return imaplib.IMAP4("127.0.0.1", fake.port, timeout=WAIT_SECONDS)

    monkeypatch.setattr(email_client.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(email_client, "PinnedIMAP4SSL", plain_connection)
    yield fake
    fake.close()


def outcome(action, *args, **kwargs):
    try:
        return action(*args, **kwargs)
    except Exception as error:
        return error


EVERY_FOLDER_ACTION = {
    "list": lambda folder: email_client.list_messages(ACCOUNT, PASSWORD, folder),
    "read": lambda folder: email_client.read_message(ACCOUNT, PASSWORD, folder, "1"),
    "search": lambda folder: email_client.search_messages(ACCOUNT, PASSWORD, "invoice", folder),
    "mark read": lambda folder: email_client.mark_read(ACCOUNT, PASSWORD, folder, "1"),
    "archive": lambda folder: email_client.archive_message(ACCOUNT, PASSWORD, folder, "1"),
    "delete": lambda folder: email_client.delete_message(ACCOUNT, PASSWORD, folder, "1"),
    "reply": lambda folder: email_client.reply_message(ACCOUNT, PASSWORD, folder, "1", "Thanks"),
}


@pytest.mark.parametrize("action", EVERY_FOLDER_ACTION.values(), ids=EVERY_FOLDER_ACTION.keys())
def test_a_folder_name_cannot_smuggle_extra_commands_to_the_mail_server(server, action):
    result = outcome(action, SMUGGLED)
    assert server.mail_changes() == []
    assert not any(command.startswith(("UID STORE 1:*", "EXPUNGE")) for command in server.commands())
    assert isinstance(result, email_client.UnsafeMailValue)
    assert "folder name" in str(result)


def test_a_folder_name_with_spaces_and_quotes_reaches_the_server_as_one_quoted_name(server):
    assert email_client.list_messages(ACCOUNT, PASSWORD, 'Sent "Old" Mail\\2026') == []
    assert 'EXAMINE "Sent \\"Old\\" Mail\\\\2026"' in server.commands()


def test_archiving_names_the_archive_folder_as_a_quoted_name(server):
    email_client.archive_message(ACCOUNT, PASSWORD, "INBOX", "1", archive_folder="Old Mail")
    assert 'UID COPY 1 "Old Mail"' in server.commands()


def test_search_text_ending_in_a_backslash_stays_inside_its_quotes(server):
    assert email_client.search_messages(ACCOUNT, PASSWORD, "C:\\") == []
    assert 'UID SEARCH TEXT "C:\\\\"' in server.commands()


def test_search_text_cannot_smuggle_extra_commands(server):
    result = outcome(email_client.search_messages, ACCOUNT, PASSWORD, 'x"\r\nX2 UID STORE 1:* +FLAGS (\\Deleted)')
    assert server.mail_changes() == []
    assert isinstance(result, email_client.UnsafeMailValue)


@pytest.mark.parametrize("uid", ["1:*", "1,2,3", "1 2", "1\r\nX2 EXPUNGE", "0", "", None])
def test_a_message_uid_must_be_one_message_number(server, uid):
    result = outcome(email_client.delete_message, ACCOUNT, PASSWORD, "INBOX", uid)
    assert server.mail_changes() == []
    assert isinstance(result, email_client.UnsafeMailValue)


def test_a_message_uid_given_as_a_number_is_accepted(server):
    email_client.mark_read(ACCOUNT, PASSWORD, "INBOX", 7)
    assert "UID STORE 7 +FLAGS \\Seen" in server.commands()


def test_a_username_with_a_line_break_is_never_sent(server):
    crafted = EmailAccount(id="acc2", label="Home", email_address="me@home.example", imap_host="imap.home.example",
                           imap_port=993, smtp_host="", smtp_port=587, username="me\r\nX2 EXPUNGE")
    result = outcome(email_client.list_folders, crafted, PASSWORD)
    assert isinstance(result, email_client.UnsafeMailValue)
    assert server.lines == []


def test_a_password_with_a_line_break_is_never_sent_and_not_repeated_in_the_error(server):
    result = outcome(email_client.list_folders, ACCOUNT, "secret\r\nX2 EXPUNGE")
    assert isinstance(result, email_client.UnsafeMailValue)
    assert "secret" not in str(result)
    assert server.lines == []


def test_the_mail_tool_refuses_a_smuggling_folder_and_says_why(server, tmp_path):
    accounts = EmailAccountStore(str(tmp_path))
    stored = accounts.add("Home", "me@home.example", "imap.home.example", 993, "", 587)
    keys = APIKeyManager(str(tmp_path))
    keys.save(stored.id, PASSWORD)
    ctx = SimpleNamespace(email_accounts=accounts, api_keys=keys, may_use_host_tools=False)
    answer = asyncio.run(builtin_tools._manage_email(
        {"action": "list_messages", "account_id": stored.id, "folder": SMUGGLED}, ctx))
    assert server.mail_changes() == []
    assert answer.startswith("error: the folder name must be one line of text")


def account_with_username(username: str) -> EmailAccount:
    return EmailAccount(id="acc3", label="Home", email_address="me@home.example", imap_host="imap.home.example",
                        imap_port=993, smtp_host="", smtp_port=587, username=username)


@pytest.mark.parametrize("username, sent", [
    ("Jo Smith", 'LOGIN "Jo Smith" "app-password"'),
    ('jo"x\\y', 'LOGIN "jo\\"x\\\\y" "app-password"'),
    ("me@home.example", 'LOGIN "me@home.example" "app-password"'),
])
def test_the_username_is_sent_as_one_quoted_string(server, username, sent):
    assert email_client.list_folders(account_with_username(username), PASSWORD) == []
    assert sent in server.commands()


@pytest.mark.parametrize("folder, sent", [
    ("Entw\u00fcrfe", 'EXAMINE "Entw&APw-rfe"'),
    ("R&D", 'EXAMINE "R&-D"'),
    ("\u65e5\u672c\u8a9e", 'EXAMINE "&ZeVnLIqe-"'),
    ("Entw&APw-rfe", 'EXAMINE "Entw&APw-rfe"'),
    ("INBOX", 'EXAMINE "INBOX"'),
])
def test_folder_names_outside_ascii_are_sent_in_modified_utf7(server, folder, sent):
    assert email_client.list_messages(ACCOUNT, PASSWORD, folder) == []
    assert sent in server.commands()


def test_search_text_outside_ascii_is_sent_as_utf8(server):
    assert email_client.search_messages(ACCOUNT, PASSWORD, "Rechnung f\u00fcr Bj\u00f6rk") == []
    assert "UID SEARCH CHARSET UTF-8 TEXT {literal:Rechnung f\u00fcr Bj\u00f6rk}" in server.commands()


@pytest.mark.parametrize("action", [
    lambda: email_client.list_messages(ACCOUNT, PASSWORD, "F" * 1001),
    lambda: email_client.search_messages(ACCOUNT, PASSWORD, "s" * 1001),
    lambda: email_client.archive_message(ACCOUNT, PASSWORD, "INBOX", "1", archive_folder="A" * 1001),
])
def test_overlong_folder_names_and_search_text_are_refused_before_connecting(server, action):
    result = outcome(action)
    assert isinstance(result, email_client.UnsafeMailValue) and "1000 characters" in str(result)
    assert server.lines == []


def test_a_rule_asks_the_server_only_for_matching_mail_after_its_mark(server):
    folder, messages = email_client.rule_candidates(ACCOUNT, PASSWORD, "INBOX", "from", "boss@", 3, 50)
    assert (folder, messages) == (email_client.FolderState(uid_validity=None, highest_uid=0, checked_up_to=3), [])
    assert 'UID SEARCH UID 4:* FROM "boss@"' in server.commands()


def test_a_rule_with_text_outside_ascii_searches_in_utf8(server):
    email_client.rule_candidates(ACCOUNT, PASSWORD, "INBOX", "subject", "Grüße", 0, 50)
    assert "UID SEARCH CHARSET UTF-8 UID 1:* SUBJECT {literal:Grüße}" in server.commands()


class MailArrivingBetweenSearches:
    def __init__(self):
        self.literal = None

    def select(self, mailbox, readonly=False):
        return "OK", [b"3"]

    def response(self, code):
        return code, [b"7"]

    def uid(self, command, *args):
        if command == "search" and args[1] == "ALL":
            return "OK", [b"1 2 3"]
        if command == "search":
            return "OK", [b"3 4"]
        return "OK", [(b"4 (FLAGS ())", b"From: boss@work.example\r\nSubject: new\r\n\r\n")]

    def logout(self):
        return "BYE", []


def test_mail_found_after_the_newest_known_message_moves_the_mark_past_it(monkeypatch):
    monkeypatch.setattr(email_client, "_connect_imap", lambda *args: MailArrivingBetweenSearches())
    folder, messages = email_client.rule_candidates(ACCOUNT, PASSWORD, "INBOX", "from", "boss@", 3, 50)
    assert [message["uid"] for message in messages] == ["4"]
    assert folder == email_client.FolderState(uid_validity=7, highest_uid=3, checked_up_to=4)
