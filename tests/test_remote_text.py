import asyncio
import base64
import email
import threading
from types import SimpleNamespace

import httpx
import pytest

import attachments
import chat_stream
import comfyui_client
import deep_research
import email_client
import image_search
import model_endpoints
import web_search

WORDS = "price-list caf\u00e9"
ODD_CHARSETS = ["punycode", "utf-7", "unicode_escape"]
REAL_ASYNC_CLIENT = httpx.AsyncClient


def answering(monkeypatch, body, charset, status=200):
    sent = body if isinstance(body, bytes) else body.encode()

    def answer(request):
        return httpx.Response(status, content=sent, headers={"Content-Type": f"text/html; charset={charset}"})

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(answer)
        return REAL_ASYNC_CLIENT(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)


@pytest.mark.parametrize("charset", ODD_CHARSETS)
def test_a_mail_header_is_read_with_ordinary_encodings_only(charset):
    assert email_client._decode(f"=?{charset}?Q?price-list_caf=C3=A9?=") == WORDS


def test_mail_headers_in_ordinary_encodings_still_read_right():
    assert email_client._decode("=?iso-8859-1?Q?caf=E9?=") == "caf\u00e9"
    assert email_client._decode("=?iso-2022-jp?B?GyRCMkEzShsoQg==?=") == "\u4fa1\u683c"


@pytest.mark.parametrize("charset, words", [
    ("koi8-r", "\u043f\u0440\u0438\u0432\u0435\u0442"), ("koi8-u", "\u043f\u0440\u0438\u0432\u0456\u0442"),
    ("tis-620", "\u0e2a\u0e27\u0e31\u0e2a\u0e14\u0e35"), ("cp874", "\u0e2a\u0e27\u0e31\u0e2a\u0e14\u0e35"),
    ("iso-2022-kr", "\uc548\ub155"), ("johab", "\uc548\ub155"), ("big5-hkscs", "\u4f60\u597d\u5605"),
    ("hz-gb-2312", "\u4f60\u597d"), ("iso-2022-jp-2", "\u4fa1\u683c"), ("shift_jis_2004", "\u4fa1\u683c"),
    ("macintosh", "caf\u00e9"), ("mac-cyrillic", "\u043f\u0440\u0438\u0432\u0435\u0442"), ("cp437", "caf\u00e9"),
    ("cp850", "caf\u00e9"), ("cp866", "\u043f\u0440\u0438\u0432\u0435\u0442"), ("utf-32", "caf\u00e9"),
])
def test_mail_in_older_encodings_people_still_send_reads_right(charset, words):
    body = words.encode(charset)
    encoded = base64.b64encode(body).decode()
    assert email_client._decode(f"=?{charset}?B?{encoded}?=") == words
    raw = f"Content-Type: text/plain; charset={charset}\nContent-Transfer-Encoding: base64\n\n{encoded}"
    assert email_client._body_text(email.message_from_bytes(raw.encode())) == words


@pytest.mark.parametrize("content_type", [f"text/plain; charset={charset}" for charset in ODD_CHARSETS]
                         + ["text/plain; charset*=punycode''utf-8-abc"])
@pytest.mark.parametrize("wrapped", [False, True])
def test_a_mail_body_is_read_with_ordinary_encodings_only(content_type, wrapped):
    part = f"Content-Type: {content_type}\nContent-Transfer-Encoding: 8bit\n\n{WORDS}"
    whole = f"Content-Type: multipart/mixed; boundary=b\n\n--b\n{part}\n--b--\n" if wrapped else part
    assert email_client._body_text(email.message_from_bytes(whole.encode())) == WORDS


@pytest.mark.parametrize("content_type", ["text/plain; charset=iso-8859-1", "text/plain; charset*=us-ascii''iso-8859-1"])
def test_a_mail_body_in_an_ordinary_encoding_still_reads_right(content_type):
    raw = f"Content-Type: {content_type}\nContent-Transfer-Encoding: 8bit\n\ncaf\u00e9".encode("latin-1")
    assert email_client._body_text(email.message_from_bytes(raw)) == "caf\u00e9"


@pytest.mark.parametrize("charset", ODD_CHARSETS)
def test_a_research_source_is_read_with_ordinary_encodings_only(monkeypatch, charset):
    answering(monkeypatch, f"<p>{WORDS}</p>", charset)

    async def read():
        async with httpx.AsyncClient() as client:
            return await deep_research._fetch_page(client, "https://public.example/")

    assert asyncio.run(read()) == WORDS


def read_source_with(monkeypatch, extract):
    answering(monkeypatch, "<p>hello</p>", "utf-8")
    monkeypatch.setattr(deep_research, "_extract_text", extract)

    async def read():
        async with httpx.AsyncClient() as client:
            return threading.get_ident(), await deep_research._fetch_page(client, "https://public.example/")

    return asyncio.run(read())


def test_a_research_source_is_read_off_the_event_loop(monkeypatch):
    threads = []
    loop_thread, text = read_source_with(monkeypatch, lambda html, deadline: threads.append(threading.get_ident()) or "text")
    assert text == "text" and len(threads) == 1 and threads != [loop_thread]


def test_only_the_start_of_a_huge_research_source_is_read(monkeypatch):
    lengths = []
    monkeypatch.setattr(deep_research, "MAX_PAGE_BYTES", 5)
    read_source_with(monkeypatch, lambda html, deadline: lengths.append(len(html)) or "")
    assert lengths == [5]


@pytest.mark.parametrize("charset", ODD_CHARSETS)
def test_search_results_are_read_with_ordinary_encodings_only(monkeypatch, charset):
    answering(monkeypatch, f'<a rel="nofollow" class="result__a" href="https://a.example">{WORDS}</a>'
                           '<a class="result__snippet">s</a>', charset)
    assert [found["title"] for found in asyncio.run(web_search.search("x"))] == [WORDS]


@pytest.mark.parametrize("charset", ODD_CHARSETS)
def test_an_image_search_page_is_read_with_ordinary_encodings_only(monkeypatch, charset):
    answering(monkeypatch, "vqd=12-34 +AGE- \\x41", charset)
    read = []
    real = image_search._VQD_RE
    monkeypatch.setattr(image_search, "_VQD_RE", SimpleNamespace(search=lambda text: read.append(text) or real.search(text)))
    with pytest.raises(image_search.ImageSearchError):
        asyncio.run(image_search.search("x"))
    assert read == ["vqd=12-34 +AGE- \\x41"]


@pytest.mark.parametrize("charset", ODD_CHARSETS)
def test_an_image_server_refusal_is_read_with_ordinary_encodings_only(monkeypatch, charset):
    answering(monkeypatch, WORDS, charset, status=400)
    with pytest.raises(RuntimeError, match=WORDS):
        asyncio.run(comfyui_client._queue_and_wait("http://127.0.0.1:8188", {}))


@pytest.mark.parametrize("charset", ODD_CHARSETS)
def test_a_file_upload_refusal_is_read_with_ordinary_encodings_only(monkeypatch, tmp_path, charset):
    answering(monkeypatch, WORDS, charset, status=400)
    path = tmp_path / "f"
    path.write_bytes(b"x")
    attachment = SimpleNamespace(id="f", name="f.pdf", mime="application/pdf", size=1, kind="pdf", remote_ids={})
    store = SimpleNamespace(data_path=lambda attachment_id: str(path))
    with pytest.raises(attachments.FileRefused) as refused:
        asyncio.run(attachments.upload_to_endpoint(store, attachment, "https://files.example/v1", None, "server"))
    assert refused.value.original == f"400: {WORDS}"


@pytest.mark.parametrize("charset", ODD_CHARSETS)
def test_a_server_greeting_is_read_with_ordinary_encodings_only(monkeypatch, charset):
    monkeypatch.setattr(model_endpoints, "ARTY_ENGINE_GREETING", WORDS)
    answering(monkeypatch, WORDS, charset)

    async def greets():
        async with httpx.AsyncClient() as client:
            return await model_endpoints._greets_as_arty_engine(client, "http://127.0.0.1:1")

    assert asyncio.run(greets()) is True


@pytest.mark.parametrize("charset", ODD_CHARSETS)
@pytest.mark.parametrize("max_bytes", [None, 1000])
def test_a_streamed_reply_is_read_with_ordinary_encodings_only(monkeypatch, charset, max_bytes):
    answering(monkeypatch, f"{WORDS}\n{WORDS}", charset)

    async def lines():
        async with httpx.AsyncClient() as client, client.stream("GET", "https://models.example/") as response:
            return [line async for line in chat_stream._lines(response, max_bytes)]

    assert asyncio.run(lines()) == [WORDS, WORDS]


MARKS = {"utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff", "utf-32-le": b"\xff\xfe\0\0", "utf-32-be": b"\0\0\xfe\xff"}
WIDE_PAGES = [("utf-16", b"", "utf-16-le"), ("utf-32", b"", "utf-32-le"),
              *((form[:6], mark, form) for form, mark in MARKS.items())]


@pytest.mark.parametrize("charset, mark, form", WIDE_PAGES)
def test_a_wide_research_source_is_read_with_or_without_a_byte_order_mark(monkeypatch, charset, mark, form):
    answering(monkeypatch, mark + f"<p>{WORDS}</p>".encode(form), charset)

    async def read():
        async with httpx.AsyncClient() as client:
            return await deep_research._fetch_page(client, "https://public.example/")

    assert asyncio.run(read()) == WORDS


@pytest.mark.parametrize("charset, mark, form", WIDE_PAGES)
def test_wide_search_results_are_read_with_or_without_a_byte_order_mark(monkeypatch, charset, mark, form):
    page = (f'<a rel="nofollow" class="result__a" href="https://a.example">{WORDS}</a>'
            '<a class="result__snippet">s</a>')
    answering(monkeypatch, mark + page.encode(form), charset)
    assert [found["title"] for found in asyncio.run(web_search.search("x"))] == [WORDS]


@pytest.mark.parametrize("charset, mark, form", WIDE_PAGES)
@pytest.mark.parametrize("max_bytes", [None, 1000])
@pytest.mark.parametrize("piece", [1, 3, 1000])
def test_a_wide_streamed_reply_is_read_however_it_is_cut_up(charset, mark, form, max_bytes, piece):
    sent = mark + f"{WORDS}\n{WORDS}".encode(form)

    async def pieces():
        for at in range(0, len(sent), piece):
            yield sent[at:at + piece]

    async def lines():
        response = httpx.Response(200, content=pieces(), headers={"Content-Type": f"text/plain; charset={charset}"})
        return [line async for line in chat_stream._lines(response, max_bytes)]

    assert asyncio.run(lines()) == [WORDS, WORDS]


@pytest.mark.parametrize("body", [b"", b"\xff", b"a\0b"])
@pytest.mark.parametrize("charset", ["utf-16", "utf-32"])
def test_a_wide_page_that_breaks_off_is_told_as_a_page_without_results(monkeypatch, body, charset):
    answering(monkeypatch, body, charset)
    with pytest.raises(web_search.SearchFailed):
        asyncio.run(web_search.search("x"))
