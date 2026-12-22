from __future__ import annotations

import asyncio
import codecs
from collections.abc import Callable
from encodings import normalize_encoding
from encodings.aliases import aliases

import httpx

UTF_8 = "utf_8"
TEXT_SECONDS = 10.0
MAX_ENCODING_NAME_CHARS = 40
ORDINARY_ENCODINGS = frozenset({
    UTF_8, "utf_16", "utf_16_le", "utf_16_be", "latin_1",
    *(f"cp{page}" for page in range(1250, 1259)),
    *(f"iso8859_{part}" for part in range(2, 17)),
    "shift_jis", "cp932", "euc_jp", "iso2022_jp", "euc_kr", "cp949", "gb2312", "gbk", "gb18030", "big5",
    "utf_8_sig", "utf_32", "utf_32_le", "utf_32_be", "koi8_r", "koi8_t", "koi8_u", "kz1048", "ptcp154", "tis_620", "cp874",
    "iso2022_kr", "johab", "big5hkscs", "cp950", "hz", "euc_jis_2004", "euc_jisx0213", "shift_jis_2004", "shift_jisx0213",
    *(f"iso2022_jp_{form}" for form in ("1", "2", "2004", "3", "ext")),
    *(f"mac_{script}" for script in ("cyrillic", "greek", "iceland", "latin2", "roman", "turkish")),
    *(f"cp{page}" for page in (437, 737, 775, 850, 852, 855, 857, 858, 860, 861, 862, 863, 864, 865, 866, 869)),
}) - {"iso8859_12"}


def ordinary_encoding(name: str | None) -> str:
    if not name or len(name) > MAX_ENCODING_NAME_CHARS:
        return UTF_8
    spelled = normalize_encoding(name.strip().lower())
    encoding = aliases.get(spelled, spelled)
    return encoding if encoding in ORDINARY_ENCODINGS else UTF_8


class _Utf16Reader(codecs.BufferedIncrementalDecoder):
    mark_bytes = 2
    little_endian = staticmethod(codecs.utf_16_le_decode)
    by_mark = {codecs.BOM_UTF16_LE: codecs.utf_16_le_decode, codecs.BOM_UTF16_BE: codecs.utf_16_be_decode}

    def __init__(self, errors: str = "strict"):
        super().__init__(errors)
        self._decode = None

    def _buffer_decode(self, data: bytes, errors: str, final: bool) -> tuple[str, int]:
        if self._decode:
            return self._decode(data, errors, final)
        if len(data) < self.mark_bytes and not final:
            return "", 0
        mark = bytes(data[:self.mark_bytes])
        self._decode = self.by_mark.get(mark, self.little_endian)
        skipped = self.mark_bytes if mark in self.by_mark else 0
        text, used = self._decode(data[skipped:], errors, final)
        return text, used + skipped

    def reset(self) -> None:
        super().reset()
        self._decode = None


class _Utf32Reader(_Utf16Reader):
    mark_bytes = 4
    little_endian = staticmethod(codecs.utf_32_le_decode)
    by_mark = {codecs.BOM_UTF32_LE: codecs.utf_32_le_decode, codecs.BOM_UTF32_BE: codecs.utf_32_be_decode}


READERS_WITHOUT_A_MARK = {"utf_16": ("starfire_utf_16", _Utf16Reader), "utf_32": ("starfire_utf_32", _Utf32Reader)}


def _reader_codec(name: str) -> codecs.CodecInfo | None:
    for encoding, (codec_name, reader) in READERS_WITHOUT_A_MARK.items():
        if name == codec_name:
            return codecs.CodecInfo(codecs.getencoder(encoding), codecs.getdecoder(encoding), name=codec_name,
                                    incrementaldecoder=reader)
    return None


codecs.register(_reader_codec)


def piecewise_encoding(name: str | None) -> str:
    encoding = ordinary_encoding(name)
    codec_name, _ = READERS_WITHOUT_A_MARK.get(encoding, (encoding, None))
    return codec_name


def decoded_text(body: bytes, charset: str | None) -> str:
    return body.decode(ordinary_encoding(charset), errors="replace")


def with_ordinary_encoding(response: httpx.Response) -> httpx.Response:
    response.encoding = piecewise_encoding(response.charset_encoding)
    return response


def _cleaned_text(body: bytes, charset: str | None, clean: Callable[[str], str]) -> str:
    return clean(decoded_text(body, charset))


async def text_off_the_loop(body: bytes, charset: str | None, clean: Callable[[str], str]) -> str:
    return await asyncio.wait_for(asyncio.to_thread(_cleaned_text, body, charset, clean), TEXT_SECONDS)
