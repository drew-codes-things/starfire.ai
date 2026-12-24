import functools
import hashlib
import os
import re

from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import HTMLResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp

MIN_COMPRESSED_BYTES = 1024
HOME_PAGE = "index.html"
HOME_PATHS = frozenset({"", ".", HOME_PAGE})
ADDON_FOLDER = "local_addon"
ADDON_SLOT = re.compile(r'<template data-addon-slot="([a-z-]+)"></template>\n?')
PAGE_NAME = re.compile(r"[\w-]+\.html")
VERSIONED_ADDRESS = re.compile(
    r'(<script src="|<link rel="stylesheet" href="|<img (?:[\w-]+="[^"]*" )*src=")([\w./-]+)(?=")')
WORKER_PATH = "sw.js"
WORKER_THAT_LEAVES = "swOff.js"
WORKER_TAG = re.compile(r'[ ]*<meta name="service-worker"[^>]*>\n?')
BUILD_CHARS = 16
BUILD_HEADER = "X-Starfire-Build"
READ_METHODS = ("GET", "HEAD")


def read_text(path: str) -> str:
    with open(path, encoding="utf-8") as page:
        return page.read()


def addon_part(directory: str, name: str) -> str:
    path = os.path.join(directory, ADDON_FOLDER, f"{name}.html")
    return read_text(path) if os.path.isfile(path) else ""


def with_addon_parts(directory: str, page: str) -> str:
    return ADDON_SLOT.sub(lambda slot: addon_part(directory, slot.group(1)), page)


def files_as_they_are(directory: str) -> tuple:
    found = []
    for folder, _, names in os.walk(directory):
        for name in names:
            path = os.path.join(folder, name)
            if not os.path.isfile(path):
                continue
            facts = os.stat(path)
            found.append((os.path.relpath(path, directory), facts.st_size, facts.st_mtime_ns))
    return tuple(sorted(found))


@functools.lru_cache(maxsize=8)
def digest_of_files(directory: str, files: tuple) -> str:
    digest = hashlib.sha256()
    for name, size, _ in files:
        digest.update(f"{name}\0{size}\0".encode())
        with open(os.path.join(directory, name), "rb") as content:
            digest.update(content.read())
    return digest.hexdigest()[:BUILD_CHARS]


def build_of(directory: str) -> str:
    return digest_of_files(directory, files_as_they_are(directory))


def with_versions(page: str, build: str) -> str:
    return VERSIONED_ADDRESS.sub(lambda found: f"{found[1]}{found[2]}?v={build}", page)


class PagesWithAddons(StaticFiles):
    def __init__(self, *, service_worker: bool = True, **options):
        super().__init__(**options)
        self.service_worker = service_worker

    def page(self, name: str) -> HTMLResponse:
        page = read_text(os.path.join(self.directory, name))
        if name == HOME_PAGE:
            page = with_addon_parts(self.directory, page)
        if not self.service_worker:
            page = WORKER_TAG.sub("", page)
        return HTMLResponse(with_versions(page, build_of(self.directory)))

    def worker(self) -> Response:
        script = read_text(os.path.join(self.directory, WORKER_PATH if self.service_worker else WORKER_THAT_LEAVES))
        return Response(f'const STARFIRE_BUILD = "{build_of(self.directory)}";\n{script}', media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})

    async def answer(self, path: str, scope) -> Response:
        if path in HOME_PATHS:
            return self.page(HOME_PAGE)
        if scope["method"] not in READ_METHODS:
            return await super().get_response(path, scope)
        if PAGE_NAME.fullmatch(path) and os.path.isfile(os.path.join(self.directory, path)):
            return self.page(path)
        if path == WORKER_PATH:
            return self.worker()
        return await super().get_response(path, scope)

    async def get_response(self, path: str, scope) -> Response:
        response = await self.answer(path, scope)
        if b"v=" in scope["query_string"]:
            response.headers[BUILD_HEADER] = build_of(self.directory)
        return response


def compressed_static(directory: str, service_worker: bool = True) -> ASGIApp:
    pages = PagesWithAddons(directory=directory, html=True, service_worker=service_worker)
    return GZipMiddleware(pages, minimum_size=MIN_COMPRESSED_BYTES)
