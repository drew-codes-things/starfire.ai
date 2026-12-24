import json
import os
import re
import struct
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import auth
import security_headers
import static_files

STATIC = os.path.join(ROOT, "static")
PAGES = ["index.html", "login.html", "setup.html", "offline.html", "arty-cli.html", "arty-devices.html"]
OPAQUE_COLOUR = 2
HOME_SCREEN_TAGS = [
    '<link rel="manifest" href="manifest.webmanifest" crossorigin="use-credentials" />',
    '<link rel="apple-touch-icon" href="assets/apple-touch-icon.png" />',
    '<meta name="mobile-web-app-capable" content="yes" />',
    '<meta name="apple-mobile-web-app-capable" content="yes" />',
    '<meta name="apple-mobile-web-app-status-bar-style" content="default" />',
    '<meta name="apple-mobile-web-app-title" content="starfire" />',
]


def read(name: str) -> str:
    with open(os.path.join(STATIC, name), encoding="utf-8") as page:
        return page.read()


def picture_facts(name: str) -> tuple[int, int, int]:
    with open(os.path.join(STATIC, name), "rb") as picture:
        start = picture.read(26)
    assert start[:8] == b"\x89PNG\r\n\x1a\n"
    width, height, _, colour = struct.unpack(">IIBB", start[16:])
    return width, height, colour


@pytest.fixture
def signed_out(tmp_path):
    users, sessions = auth.UserStore(str(tmp_path)), auth.SessionStore(str(tmp_path))
    users.upsert("sam@example.com", "Sam", "admin", auth.UNUSED_HASH)
    app = FastAPI()
    auth.install(app, users, sessions)
    security_headers.install(app, STATIC)
    app.mount("/", static_files.compressed_static(STATIC), name="static")
    return TestClient(app, base_url="https://testserver", follow_redirects=False)


def test_the_manifest_describes_a_full_screen_app_with_every_icon_size():
    manifest = json.loads(read("manifest.webmanifest"))
    assert (manifest["name"], manifest["short_name"]) == ("starfire.ai", "starfire")
    assert (manifest["id"], manifest["start_url"], manifest["scope"], manifest["display"]) == ("/", "/", "/", "standalone")
    assert manifest["theme_color"] == manifest["background_color"] == "#19191c"
    assert [(i["sizes"], i["purpose"]) for i in manifest["icons"]] == [
        ("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")]
    for icon in manifest["icons"]:
        width, height, _ = picture_facts(icon["src"])
        assert f"{width}x{height}" == icon["sizes"] and icon["type"] == "image/png"


def test_the_icons_that_get_cut_to_a_shape_have_no_transparency():
    assert picture_facts("assets/apple-touch-icon.png") == (180, 180, OPAQUE_COLOUR)
    assert picture_facts("assets/icon-maskable-512.png") == (512, 512, OPAQUE_COLOUR)


@pytest.mark.parametrize("name", PAGES)
def test_every_page_that_can_be_the_first_one_carries_the_home_screen_tags(name):
    head = read(name).split("</head>")[0]
    assert [tag for tag in HOME_SCREEN_TAGS if tag not in head] == []


@pytest.mark.parametrize("path, kind", [
    ("/manifest.webmanifest", "application/manifest+json"), ("/assets/icon-192.png", "image/png"),
    ("/assets/icon-512.png", "image/png"), ("/assets/icon-maskable-512.png", "image/png"),
    ("/assets/apple-touch-icon.png", "image/png"),
])
def test_the_manifest_and_icons_are_readable_without_signing_in(signed_out, path, kind):
    answer = signed_out.get(path)
    assert answer.status_code == 200 and answer.headers["content-type"].split(";")[0] == kind
    assert "default-src 'self'" in answer.headers["content-security-policy"]
    assert "manifest-src" not in answer.headers["content-security-policy"]


@pytest.mark.parametrize("path", ["/sw.js", "/offline.html"])
def test_the_worker_and_the_offline_page_never_lead_to_the_login_page(signed_out, path):
    assert signed_out.get(path).status_code == 200


@pytest.mark.parametrize("page", ["login.html", "setup.html", "offline.html"])
def test_a_page_before_signing_in_only_names_files_that_open_without_it(page):
    before_setup = {"setup.js"}
    named = set(re.findall(r'<(?:script|link|img)[^>]* (?:src|href)="([^"]+)"', read(page))) - before_setup
    assert "assets/logo.svg" in named and [name for name in named if not auth.is_public(f"/{name}")] == []


def test_the_sign_in_outlives_a_closed_app_and_a_restarted_phone(tmp_path):
    from starlette.responses import Response

    answer = Response()
    auth.set_session_cookie(answer, "token")
    cookie = answer.headers.getlist("set-cookie")[0]
    assert cookie.startswith("__Host-starfire_session=token;")
    assert "Max-Age=2592000" in cookie and "HttpOnly" in cookie and "Secure" in cookie and "SameSite=lax" in cookie
