from __future__ import annotations

import base64
import binascii
import logging
import os
import stat
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from capped_replies import MAX_PICTURE_REPLY_BYTES, asked_with_a_cap

logger = logging.getLogger(__name__)

GENERATIONS_PATH = "/v1/images/generations"
TIMEOUT_SECONDS = 180.0
B64_FORMAT = "b64_json"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_REPLY_TEXT_CHARS = 300
FILE_MODE_BITS_NOT_ALLOWED = 0o027
NOT_HTTP = "IMAGE_SERVICE_URL must be an http or https address with no user name, password, query or fragment"
NO_KEY_FILE = "IMAGE_SERVICE_KEY_FILE is not set, so starfire has no key for the image service"
KEY_UNREADABLE = "the image service key file could not be read"
KEY_TOO_OPEN = "the image service key file can be read or changed by other accounts on this machine; make it 600 or 640"
KEY_EMPTY = "the image service key file is empty"
UNREACHABLE = "the image service could not be reached, so no picture was made"
TIMED_OUT = "the image service did not answer within {seconds:.0f} s, so no picture was made"
KEY_REFUSED = "the image service did not accept starfire's key, so no picture was made"
REFUSED = "the image service did not make the picture ({status}): {reason}"
NOT_A_PICTURE = "the image service sent back something that is not a picture"


class ImageServiceError(RuntimeError):

    def __init__(self, text: str, status: int | None = None):
        super().__init__(text)
        self.status = status


@dataclass(frozen=True)
class ImageService:
    url: str
    key_file: str


def from_settings(url: str, key_file: str) -> ImageService | None:
    url = (url or "").strip()
    if not url:
        return None
    return ImageService(url=url, key_file=(key_file or "").strip())


def generations_url(service: ImageService) -> str:
    parts = urlsplit(service.url)
    has_extras = bool(parts.username or parts.password or parts.query or parts.fragment)
    if parts.scheme not in ("http", "https") or not parts.hostname or has_extras:
        raise ImageServiceError(NOT_HTTP)
    return service.url.rstrip("/") + GENERATIONS_PATH


def read_key(path: str) -> str:
    if not path:
        raise ImageServiceError(NO_KEY_FILE)
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
        with open(path, encoding="utf-8") as handle:
            key = handle.read().strip()
    except (OSError, UnicodeDecodeError) as error:
        logger.warning("could not read the image service key file %s: %s", path, type(error).__name__)
        raise ImageServiceError(KEY_UNREADABLE) from error
    if mode & FILE_MODE_BITS_NOT_ALLOWED:
        raise ImageServiceError(KEY_TOO_OPEN)
    if not key:
        raise ImageServiceError(KEY_EMPTY)
    return key


def reason_in(response: httpx.Response) -> str:
    try:
        reason = response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        reason = response.text
    return str(reason)[:MAX_REPLY_TEXT_CHARS]


def picture_in(response: httpx.Response) -> bytes:
    try:
        picture = base64.b64decode(response.json()["data"][0][B64_FORMAT], validate=True)
    except (ValueError, KeyError, IndexError, TypeError, binascii.Error) as error:
        raise ImageServiceError(NOT_A_PICTURE) from error
    if not picture.startswith(PNG_SIGNATURE):
        raise ImageServiceError(NOT_A_PICTURE)
    return picture


def request_body(prompt: str, size: str | None) -> dict:
    body = {"prompt": prompt, "n": 1, "response_format": B64_FORMAT}
    return {**body, "size": size} if size else body


async def generate_image(service: ImageService, prompt: str, size: str | None = None,
                         timeout: float = TIMEOUT_SECONDS) -> bytes:
    url = generations_url(service)
    headers = {"Authorization": f"Bearer {read_key(service.key_file)}"}
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            response = await asked_with_a_cap(client, "POST", url, headers=headers, max_bytes=MAX_PICTURE_REPLY_BYTES,
                                              max_seconds=timeout, json=request_body(prompt, size))
    except httpx.TimeoutException as error:
        raise ImageServiceError(TIMED_OUT.format(seconds=timeout)) from error
    except httpx.HTTPError as error:
        logger.warning("could not reach the image service: %s", type(error).__name__)
        raise ImageServiceError(UNREACHABLE) from error
    if response.status_code == httpx.codes.UNAUTHORIZED:
        raise ImageServiceError(KEY_REFUSED, response.status_code)
    if response.status_code != httpx.codes.OK:
        raise ImageServiceError(REFUSED.format(status=response.status_code, reason=reason_in(response)), response.status_code)
    return picture_in(response)
