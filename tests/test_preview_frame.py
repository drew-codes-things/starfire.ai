import os
import re
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import auth
import preview_frame
import security_headers


def frame_response(address="/preview-frame"):
    app = FastAPI()
    app.include_router(preview_frame.router)
    security_headers.install(app)
    return TestClient(app).get(address)


def directives(address):
    policy = frame_response(address).headers["content-security-policy"]
    return {part.split()[0]: part.split()[1:] for part in policy.split("; ")}


def test_the_frame_keeps_its_own_policy_and_only_starfire_may_show_it():
    headers = frame_response().headers
    assert headers["x-frame-options"] == "SAMEORIGIN" and headers["x-content-type-options"] == "nosniff"
    assert headers["x-dns-prefetch-control"] == "off" and headers["referrer-policy"] == "no-referrer"
    policy = directives("/preview-frame")
    assert policy["sandbox"] == ["allow-scripts"] and policy["frame-ancestors"] == ["'self'"]
    assert policy["default-src"] == ["'none'"] and policy["connect-src"] == ["'none'"]
    assert policy["frame-src"] == ["'none'"] and policy["form-action"] == ["'none'"]
    assert policy["worker-src"] == ["'none'"] and policy["base-uri"] == ["'none'"]
    assert policy["webrtc"] == ["'block'"]
    assert not any("http" in source or "'self'" in source
                   for name, sources in policy.items() if name != "frame-ancestors" for source in sources)


@pytest.mark.parametrize("address", ["/preview-frame", "/preview-frame?network=on"])
def test_the_inner_frame_may_run_scripts_but_not_open_windows_dialogs_or_downloads(address):
    page = frame_response(address).text
    assert re.findall(r"setAttribute\('sandbox', '([^']*)'\)", page) == ["allow-scripts"]
    assert page.count("sandbox") == 1 and "allow=" not in page and "'allow'" not in page


@pytest.mark.parametrize("address", ["/preview-frame?network=1", "/preview-frame?network=true", "/preview-frame?network="])
def test_only_the_exact_switch_opens_the_network(address):
    assert directives(address)["connect-src"] == ["'none'"]


def test_network_on_allows_encrypted_addresses_only_and_keeps_the_sandbox():
    policy = directives("/preview-frame?network=on")
    assert policy["connect-src"] == ["https:", "wss:"] and "https:" in policy["script-src"]
    assert "http:" not in [source for sources in policy.values() for source in sources]
    assert policy["sandbox"] == ["allow-scripts"] and policy["frame-src"] == ["'none'"]
    assert policy["worker-src"] == ["'none'"] and policy["base-uri"] == ["'none'"]


def test_the_frame_needs_a_sign_in_and_the_server_serves_it():
    assert not auth.is_public("/preview-frame")
    with open(os.path.join(ROOT, "server.py"), encoding="utf-8") as server:
        assert "app.include_router(preview_frame.router)" in server.read()
