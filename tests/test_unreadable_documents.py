import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import documents_store


@pytest.mark.parametrize("filename, raw, words", [
    ("photo.xyz", b"\x89\x00\x01\xff binary", "starfire can only read text and PDF files here"),
    ("broken.pdf", b"this is no PDF", "that PDF cannot be read"),
])
def test_a_file_without_readable_text_is_refused_in_plain_words(filename, raw, words):
    with pytest.raises(ValueError, match=f"^{words}$"):
        documents_store.extract_pages(filename, raw)


def test_text_in_another_language_is_still_read():
    assert documents_store.extract_pages("notes.txt", "Grüße, 世界".encode()) == ["Grüße, 世界"]


ONE_BYTE_TOO_MANY = b"id,name\n1,Ada\0\n"
A_BROKEN_LOG = b"12:00 started\n" * 200 + b"\0" * 40 + b"12:01 stopped\n"
OLD_ENCODING = "Grüße aus Köln, der Bericht kommt morgen\n".encode("latin-1") * 20 + b"\0"


@pytest.mark.parametrize("raw, words", [
    (ONE_BYTE_TOO_MANY, "1,Ada\n"),
    (A_BROKEN_LOG, "12:01 stopped"),
    (OLD_ENCODING, "aus K"),
])
def test_text_with_a_few_bytes_that_are_not_text_is_read(raw, words):
    [text] = documents_store.extract_pages("table.csv", raw)
    assert words in text and "\0" not in text


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be"])
@pytest.mark.parametrize("text", ["id,name\n1,Grüße\n", "你好世界，这是一个测试。\n第二行\n"])
def test_utf_16_and_utf_32_text_is_read_as_such(text, encoding):
    assert documents_store.extract_pages("export.csv", text.encode(encoding)) == [text]


@pytest.mark.parametrize("raw", [
    b"\x7fELF\x02\x01\x01" + bytes(9) + bytes(range(256)) * 20,
    b"\xff\xfe" + bytes(range(256)) * 20,
    b"SQLite format 3\0" + b"\x10\0\x01\x01\0\x40\x20\x20\0\0\0\x02" * 30,
], ids=["program", "marked", "database"])
def test_a_binary_file_is_refused(raw):
    with pytest.raises(ValueError, match=f"^{documents_store.UNREADABLE_FILE}$"):
        documents_store.extract_pages("export.csv", raw)
