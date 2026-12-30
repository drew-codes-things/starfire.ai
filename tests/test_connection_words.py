import asyncio
import os
import ssl
import sys
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import auth
import auth_routes
import chat_stream
import mcp_manager
import mcp_oauth
import routes
import user_data

BROKE_OFF = httpx.RemoteProtocolError("peer closed connection without sending complete message body")
UNREACHABLE = httpx.ConnectError("All connection attempts failed")
NO_SCHEME = httpx.UnsupportedProtocol("Request URL is missing an 'http://' or 'https://' protocol.")


@pytest.mark.parametrize("error, words", [
    (UNREACHABLE, "cannot reach the model server: nothing answers at its address (All connection attempts failed)"),
    (httpx.ConnectTimeout(""), "cannot reach the model server: it did not answer in time"),
    (NO_SCHEME, "cannot reach the model server: its address has to start with http:// or https://"),
    (BROKE_OFF, "the model server stopped before the reply was complete: it closed the connection"),
    (httpx.ReadTimeout(""), "the model server stopped before the reply was complete: it did not answer in time"),
])
def test_a_failed_reply_says_in_plain_words_what_went_wrong(error, words):
    assert chat_stream.failed_connection(error) == words


@pytest.mark.parametrize("error, words", [
    (UNREACHABLE, "cannot reach http://box:1/v1/models: nothing answers at its address (All connection attempts failed)"),
    (httpx.ReadTimeout(""), "cannot reach http://box:1/v1/models: it did not answer in time"),
    (BROKE_OFF, "cannot reach http://box:1/v1/models: it closed the connection"),
])
def test_a_tested_connection_says_in_plain_words_what_went_wrong(monkeypatch, error, words):
    async def failing(*_):
        raise error

    monkeypatch.setattr(routes, "_get_with_key", failing)
    assert asyncio.run(routes._probe_endpoint("http://box:1/v1", None)) == (False, words)


def test_an_mcp_command_that_is_not_there_says_so(tmp_path):
    with pytest.raises(mcp_manager.McpConnectionError) as raised:
        asyncio.run(mcp_manager.McpManager().connect("broken", str(tmp_path / "missing"), []))
    assert str(raised.value).endswith("missing': this command was not found on the server")


def test_an_mcp_sign_in_that_reaches_nobody_says_so():
    def refuse(request):
        raise UNREACHABLE

    async def probe():
        async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
            await mcp_oauth._probe_challenge(client, "https://mcp.example.test/mcp", [])

    with pytest.raises(mcp_oauth.McpSignInError) as raised:
        asyncio.run(probe())
    assert str(raised.value) == ("could not reach https://mcp.example.test: nothing answers at its address "
                                 "(All connection attempts failed)")


def test_the_log_keeps_the_words_of_the_library(caplog):
    with caplog.at_level("INFO"):
        chat_stream.failed_connection(BROKE_OFF)
    assert "RemoteProtocolError: peer closed connection without sending complete message body" in caplog.text


WRONG_NAME = httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, "
                                "certificate is not valid for 'models.example.test'. (_ssl.c:1000)")
WRONG_KEY = httpx.LocalProtocolError("Illegal header value b'Bearer sk-first\\nsecond'")


def test_a_certificate_that_is_not_trusted_is_named_as_the_reason():
    assert str(chat_stream.failed_connection(WRONG_NAME)).startswith(
        "cannot reach the model server: its certificate isn't trusted (")


def self_signed_context(folder):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "models.example.test")])
    now = datetime.now(timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
                   .not_valid_after(now + timedelta(days=1)).sign(key, hashes.SHA256()))
    pem = folder / "server.pem"
    pem.write_bytes(certificate.public_bytes(Encoding.PEM) + key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8,
                                                                             NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    return context


def test_a_model_server_with_its_own_certificate_is_said_not_to_be_trusted(tmp_path):
    async def ask():
        server = await asyncio.start_server(lambda reader, writer: writer.close(), "127.0.0.1", 0,
                                            ssl=self_signed_context(tmp_path))
        async with server:
            return await routes._probe_endpoint(f"https://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1", None)

    reached, words = asyncio.run(ask())
    assert not reached and ": its certificate isn't trusted (" in words


@pytest.mark.parametrize("error, words", [
    (WRONG_NAME, "cannot reach the model server: its certificate isn't trusted"),
    (UNREACHABLE, "cannot reach the model server: nothing answers at its address"),
])
def test_a_member_reads_no_host_name_in_a_failed_reply(as_an_ordinary_account, error, words):
    assert chat_stream.failed_connection(error) == words


def test_an_admin_reads_the_host_name_in_a_failed_reply(tmp_path, monkeypatch):
    accounts = auth_routes.UserStore(str(tmp_path))
    monkeypatch.setattr(auth_routes, "users", accounts)
    with user_data.run_as(accounts.upsert("ada@example.com", "Ada", "admin", auth.UNUSED_HASH).id):
        assert "'models.example.test'" in chat_stream.failed_connection(WRONG_NAME)


def test_nobody_reads_a_malformed_key_in_a_failed_reply_or_its_log(caplog):
    with caplog.at_level("INFO"):
        assert "sk-first" not in chat_stream.failed_connection(WRONG_KEY)
    assert "LocalProtocolError" in caplog.text and "sk-first" not in caplog.text
