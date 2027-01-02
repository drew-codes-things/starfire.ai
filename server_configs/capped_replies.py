from __future__ import annotations

import asyncio
import codecs
import json
import logging
import re
import zlib
from contextlib import asynccontextmanager

import httpx

logger = logging.getLogger(__name__)

REPLY_TOO_LONG = "too_long"
MAX_SHORT_REPLY_BYTES = 1024 * 1024
MAX_LONG_REPLY_BYTES = 64 * 1024 * 1024
MAX_JSON_REPLY_BYTES = 8 * 1024 * 1024
MAX_PICTURE_REPLY_BYTES = 24 * 1024 * 1024
MAX_WAIT_SECONDS = 30.0
MEMORY_FOR_VALUES = 96 * 1024 * 1024
MEMORY_KEPT_FOR = {"{": 240, "[": 150, '"': 60, ",": 40}
MEMORY_KEPT_FOR_KIND = {"no_values": 60, "no_text": 0, "long_number": 40}
HOLDING_NOTHING = ("{}", "[]")
FEWEST_DIGITS_OF_A_LONG_NUMBER = 19
PART_OF_JSON = re.compile(r'(?P<no_values>\{\s*+\}|\[\s*+\])|(?P<no_text>"")|"(?:[^"\\]++|\\.)*+"?|[\[{,]'
                          r'|(?P<long_number>(?:\d{20}|9[2-9]\d{17})\d*+)', re.DOTALL)
MEMORY_KEPT_FOR_A_BYTE = 1.5
MEMORY_KEPT_FOR_A_BYTE_BESIDE_WIDE_ONES = 2.7
WIDE_CHARACTER_ONCE_READ = re.compile(rb"[\xf0-\xff]|\\u[dD][89abAB]")
MAX_BYTES_WITH_WIDE_CHARACTERS = MAX_JSON_REPLY_BYTES
WIDE_CHARACTER = re.compile(rb"[\xf0-\xff]")
END_OF_AN_EVENT = re.compile(rb"(?:\r\n?+|\n){2}")
MOST_BYTES_ENDING_AN_EVENT = 4
LINE_OF_AN_EVENT = re.compile(rb"\r\n?+|\n")
EVENT_DATA = b"data:"
MAX_SEARCH_PAGE_BYTES = 2 * 1024 * 1024
MAX_ERROR_BYTES = 64 * 1024
MAX_UNPACKED_PIECE_BYTES = 64 * 1024
SAVED_PIECE_BYTES = 1024 * 1024
IDENTITY_ENCODING = "identity"
MOST_BYTES_LOST_IN_PACKING = 1024 * 1024
UNPACKED_ENCODINGS = frozenset({"", IDENTITY_ENCODING})
GZIP_ENCODING = "gzip"
GZIP_ONLY = zlib.MAX_WBITS | 16
HEADERS_OF_THE_SENT_BYTES = frozenset({"content-encoding", "content-length", "transfer-encoding"})


class ReplyTooLarge(httpx.HTTPError):
    pass


class UnreadableReply(httpx.HTTPError):
    pass


class TooMuchInside(ReplyTooLarge, ValueError):
    pass


class NestedTooDeeply(TooMuchInside):
    pass


def memory_for_values(text: str, enough: float) -> int:
    needed = 0
    for part in PART_OF_JSON.finditer(text):
        needed += MEMORY_KEPT_FOR_KIND[part.lastgroup] if part.lastgroup else MEMORY_KEPT_FOR[text[part.start()]]
        if needed > enough:
            break
    return needed


def holds_too_many_values(text: str, memory: float) -> bool:
    if memory < 0:
        return True
    long_numbers = len(text) // FEWEST_DIGITS_OF_A_LONG_NUMBER * MEMORY_KEPT_FOR_KIND["long_number"]
    saved_by_holding_nothing = sum(text.count(empty) * (MEMORY_KEPT_FOR[empty[0]] - MEMORY_KEPT_FOR_KIND["no_values"])
                                   for empty in HOLDING_NOTHING)
    at_most = long_numbers + sum(text.count(sign) * size for sign, size in MEMORY_KEPT_FOR.items()) - saved_by_holding_nothing
    return at_most > memory and memory_for_values(text, memory) > memory


def refuse_too_many_values(text: str, memory: float = MEMORY_FOR_VALUES) -> None:
    if holds_too_many_values(text, memory):
        raise TooMuchInside("the answer held more values than starfire reads at once")


def refuse_a_message_too_large(message: bytes, memory: float) -> None:
    is_wide = WIDE_CHARACTER_ONCE_READ.search(message)
    for_text = len(message) * (MEMORY_KEPT_FOR_A_BYTE_BESIDE_WIDE_ONES if is_wide else MEMORY_KEPT_FOR_A_BYTE)
    refuse_too_many_values(message.decode("latin-1"), memory - for_text)


def decoded_json(body: bytes) -> str:
    if len(body) > MAX_BYTES_WITH_WIDE_CHARACTERS and WIDE_CHARACTER.search(body):
        raise TooMuchInside("the answer was too large for the characters in it")
    return body.decode(json.detect_encoding(body), "surrogatepass")


def parsed_json(sent: bytes | str, memory: float = MEMORY_FOR_VALUES, **options):
    text = sent if isinstance(sent, str) else decoded_json(sent)
    refuse_too_many_values(text, memory)
    try:
        return json.loads(text, **options)
    except RecursionError as error:
        raise NestedTooDeeply("the answer was nested too deeply") from error


def refuse_events_too_large(sent: bytes, memory: float) -> None:
    for event in END_OF_AN_EVENT.split(sent):
        data = [line.removeprefix(EVENT_DATA) for line in LINE_OF_AN_EVENT.split(event) if line.startswith(EVENT_DATA)]
        refuse_a_message_too_large(b"\n".join(data), memory)


class CountedResponse(httpx.Response):

    def json(self, **options):
        return parsed_json(self.content, **options)


@asynccontextmanager
async def no_longer_than(seconds: float | None):
    try:
        async with asyncio.timeout(seconds):
            yield
    except TimeoutError as error:
        raise httpx.ReadTimeout(f"the answer was not complete after {seconds:g} seconds") from error


def _unpacked_in_pieces(unpacker, packed: bytes):
    while True:
        try:
            piece = unpacker.decompress(packed, MAX_UNPACKED_PIECE_BYTES)
        except zlib.error as error:
            raise UnreadableReply("the answer was not the gzip it claimed to be") from error
        yield piece
        packed = unpacker.unconsumed_tail
        may_hold_more = bool(packed) or len(piece) == MAX_UNPACKED_PIECE_BYTES
        if unpacker.eof or not may_hold_more:
            return


async def unpacked_pieces(answer: httpx.Response):
    encoding = answer.headers.get("content-encoding", "").strip().lower()
    if encoding in UNPACKED_ENCODINGS:
        async for piece in answer.aiter_bytes():
            yield piece
        return
    if encoding != GZIP_ENCODING:
        raise UnreadableReply("the answer was sent in an encoding that was not asked for")
    unpacker, unpacked_bytes = zlib.decompressobj(GZIP_ONLY), 0
    async for packed in answer.aiter_raw():
        for piece in _unpacked_in_pieces(unpacker, packed):
            unpacked_bytes += len(piece)
            yield piece
            await asyncio.sleep(0)
        if answer.num_bytes_downloaded > unpacked_bytes + MOST_BYTES_LOST_IN_PACKING:
            raise ReplyTooLarge("the packed answer was far larger than what it held")
        if unpacker.eof:
            return


async def unpacked_text(answer: httpx.Response):
    decoder = codecs.getincrementaldecoder(answer.encoding or "utf-8")(errors="replace")
    async for piece in unpacked_pieces(answer):
        yield decoder.decode(piece)
    yield decoder.decode(b"", True)


async def capped_body(answer: httpx.Response, max_bytes: int = MAX_SHORT_REPLY_BYTES) -> bytes:
    body = bytearray()
    async for chunk in unpacked_pieces(answer):
        body += chunk
        if len(body) > max_bytes:
            raise ReplyTooLarge(f"the answer was larger than {max_bytes} bytes")
    return bytes(body)


async def pieces_to_save(answer: httpx.Response, max_bytes: int):
    gathered, received = bytearray(), 0
    async for piece in unpacked_pieces(answer):
        received += len(piece)
        if received > max_bytes:
            raise ReplyTooLarge(f"the file was larger than {max_bytes} bytes")
        gathered += piece
        if len(gathered) >= SAVED_PIECE_BYTES:
            yield bytes(gathered)
            gathered.clear()
    if gathered:
        yield bytes(gathered)


async def start_of_the_body(answer: httpx.Response, max_bytes: int = MAX_ERROR_BYTES) -> bytes:
    body = bytearray()
    try:
        async with no_longer_than(MAX_WAIT_SECONDS):
            async for chunk in unpacked_pieces(answer):
                body += chunk
                if len(body) >= max_bytes:
                    break
    except (UnreadableReply, httpx.ReadTimeout) as error:
        logger.info("could not read why a model server refused: %s", error)
    return bytes(body[:max_bytes])


async def asked_with_a_cap(client: httpx.AsyncClient, method: str, url: str, headers: dict | None = None,
                           max_bytes: int = MAX_SHORT_REPLY_BYTES, max_seconds: float | None = MAX_WAIT_SECONDS,
                           **options) -> httpx.Response:
    plain = {**(headers or {}), "Accept-Encoding": IDENTITY_ENCODING}
    async with no_longer_than(max_seconds), client.stream(method, url, headers=plain, **options) as answer:
        body = await capped_body(answer, max_bytes)
        kept = [(name, value) for name, value in answer.headers.multi_items() if name not in HEADERS_OF_THE_SENT_BYTES]
        return CountedResponse(answer.status_code, headers=kept, content=body, request=answer.request)


async def drop_the_body_of_a_redirect(answer: httpx.Response) -> None:
    if answer.has_redirect_location:
        await answer.stream.aclose()
        answer.stream = httpx.ByteStream(b"")
        answer.headers.pop("content-encoding", None)


class CappedStream(httpx.AsyncByteStream):

    def __init__(self, answer: httpx.Response, max_bytes: float):
        self.sent = httpx.Response(answer.status_code, headers=answer.headers, stream=answer.stream)
        self.max_bytes = max_bytes

    async def __aiter__(self):
        received = 0
        async for piece in unpacked_pieces(self.sent):
            received += len(piece)
            if received > self.max_bytes:
                raise ReplyTooLarge(f"the answer was larger than {self.max_bytes} bytes")
            yield piece

    async def aclose(self) -> None:
        await self.sent.aclose()


class CountedStream(CappedStream):

    def __init__(self, answer: httpx.Response, max_bytes: float, memory: float):
        super().__init__(answer, max_bytes)
        self.memory = memory

    async def __aiter__(self):
        body = await capped_body(self.sent, min(self.max_bytes, int(self.memory / MEMORY_KEPT_FOR_A_BYTE)))
        refuse_a_message_too_large(body, self.memory)
        yield body


class CountedEvents(CountedStream):

    async def __aiter__(self):
        waiting = bytearray()
        async for piece in unpacked_pieces(self.sent):
            searched = max(0, len(waiting) - MOST_BYTES_ENDING_AN_EVENT)
            waiting += piece
            ends = [found.end() for found in END_OF_AN_EVENT.finditer(waiting, searched)]
            if ends:
                whole = bytes(waiting[:ends[-1]])
                del waiting[:ends[-1]]
                refuse_events_too_large(whole, self.memory)
                yield whole
            if len(waiting) > self.max_bytes:
                raise ReplyTooLarge(f"an event was larger than {self.max_bytes} bytes")
        if waiting:
            refuse_events_too_large(bytes(waiting), self.memory)
            yield bytes(waiting)


def cap_the_body(answer: httpx.Response, counted: type[CountedStream], max_bytes: float, memory: float) -> None:
    answer.stream = counted(answer, max_bytes, memory)
    for name in HEADERS_OF_THE_SENT_BYTES:
        answer.headers.pop(name, None)
