import gzip
import os
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import static_files

LARGE_SCRIPT = "const starfire = 'local-first';\n" * 400
SMALL_SCRIPT = "const tiny = 1;\n"


@pytest.fixture
def client(tmp_path):
    (tmp_path / "app.js").write_text(LARGE_SCRIPT, encoding="utf-8")
    (tmp_path / "tiny.js").write_text(SMALL_SCRIPT, encoding="utf-8")
    (tmp_path / "index.html").write_text("<!DOCTYPE html><title>starfire.ai</title>", encoding="utf-8")
    app = FastAPI()

    @app.get("/api/health")
    def health():
        return {"ok": True, "padding": "x" * 4000}

    app.mount("/", static_files.compressed_static(str(tmp_path)), name="static")
    return TestClient(app)


def test_large_static_files_are_gzipped_when_the_browser_accepts_it(client):
    response = client.get("/app.js", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in response.headers["vary"].lower()
    assert response.text == LARGE_SCRIPT
    assert int(response.headers["content-length"]) < len(LARGE_SCRIPT) / 4


def test_the_compressed_body_is_real_gzip(client):
    with client.stream("GET", "/app.js", headers={"Accept-Encoding": "gzip"}) as response:
        raw = b"".join(response.iter_raw())
    assert gzip.decompress(raw).decode() == LARGE_SCRIPT


def test_static_files_are_plain_without_accept_encoding(client):
    response = client.get("/app.js", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in response.headers
    assert response.text == LARGE_SCRIPT


def test_small_files_are_left_alone(client):
    response = client.get("/tiny.js", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in response.headers
    assert response.text == SMALL_SCRIPT


def test_api_responses_are_never_compressed_by_the_static_wrapper(client):
    response = client.get("/api/health", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in response.headers


def test_the_index_page_is_still_served_at_the_root(client):
    assert "starfire.ai" in client.get("/").text


HOME_PAGE = ('<!DOCTYPE html><meta name="service-worker" content="sw.js" />\n<link rel="stylesheet" href="style.css" />'
             '<link rel="manifest" href="app.webmanifest" /><img class="logo" src="assets/logo.svg" alt="" /><script src="app.js"></script>'
             '<a href="/other.html">other</a>')


@pytest.fixture
def versioned(tmp_path):
    (tmp_path / "app.js").write_text(LARGE_SCRIPT, encoding="utf-8")
    (tmp_path / "sw.js").write_text("const KEPT = STARFIRE_BUILD;\n", encoding="utf-8")
    (tmp_path / "swOff.js").write_text("const LEAVES = true;\n", encoding="utf-8")
    for name in ("index.html", "login.html"):
        (tmp_path / name).write_text(HOME_PAGE, encoding="utf-8")

    def client_of(**options):
        app = FastAPI()
        app.mount("/", static_files.compressed_static(str(tmp_path), **options), name="static")
        return TestClient(app)

    return tmp_path, client_of


def build_in(page):
    return page.split('src="app.js?v=')[1].split('"')[0]


@pytest.mark.parametrize("path", ["/", "/index.html", "/login.html"])
def test_a_page_asks_for_its_scripts_styles_and_logo_by_version(versioned, path):
    _, client_of = versioned
    page = client_of().get(path).text
    build = build_in(page)
    assert len(build) == 16
    assert f'href="style.css?v={build}"' in page and f'src="assets/logo.svg?v={build}"' in page
    assert 'href="app.webmanifest"' in page and 'href="/other.html"' in page


def test_the_version_changes_with_any_static_file_while_the_server_runs(versioned):
    folder, client_of = versioned
    client = client_of()
    before = build_in(client.get("/").text)
    assert build_in(client.get("/").text) == before
    (folder / "app.js").write_text("const changed = true;\n", encoding="utf-8")
    assert build_in(client.get("/").text) != before


def test_a_versioned_file_says_which_version_it_really_is(versioned):
    _, client_of = versioned
    client = client_of()
    build = build_in(client.get("/").text)
    assert client.get(f"/login.html?v={build}").headers["x-starfire-build"] == build
    assert client.get(f"/app.js?v={build}").headers["x-starfire-build"] == build
    assert client.get("/app.js?v=older").headers["x-starfire-build"] == build
    assert "x-starfire-build" not in client.get("/app.js").headers


def test_the_worker_is_served_with_the_version_it_keeps(versioned):
    _, client_of = versioned
    client = client_of()
    worker = client.get("/sw.js")
    assert worker.text == f'const STARFIRE_BUILD = "{build_in(client.get("/").text)}";\nconst KEPT = STARFIRE_BUILD;\n'
    assert worker.headers["content-type"].startswith("text/javascript") and worker.headers["cache-control"] == "no-cache"


def test_switched_off_the_server_sends_a_worker_that_leaves_and_pages_stop_asking_for_one(versioned):
    _, client_of = versioned
    client = client_of(service_worker=False)
    assert client.get("/sw.js").text.endswith("const LEAVES = true;\n")
    assert "service-worker" not in client.get("/").text and "service-worker" in client_of().get("/").text


def test_a_page_other_than_the_first_still_refuses_to_be_written_to(versioned):
    _, client_of = versioned
    assert client_of().post("/login.html").status_code == 405


def test_a_broken_link_among_the_static_files_does_not_stop_the_pages(versioned):
    folder, client_of = versioned
    try:
        os.symlink(folder / "gone.js", folder / "broken.js")
    except OSError:
        pytest.skip("this system does not allow links")
    assert client_of().get("/").status_code == 200


ASK_THE_SERVER_FOR_ITS_WORKER = """
import shutil
shutil.which = lambda name: name
import server
from fastapi.testclient import TestClient

print(TestClient(server.app).get("/sw.js").text)
"""


@pytest.mark.parametrize("setting, leaves", [("true", False), ("false", True)])
def test_the_service_worker_setting_reaches_the_pages_the_server_sends(tmp_path, setting, leaves):
    settings = {**os.environ, "DATA_DIR": str(tmp_path), "SERVICE_WORKER": setting}
    finished = subprocess.run([sys.executable, "-c", ASK_THE_SERVER_FOR_ITS_WORKER], cwd=ROOT, env=settings,
                              capture_output=True, text=True, timeout=120)
    assert finished.returncode == 0, finished.stderr
    assert "const STARFIRE_BUILD" in finished.stdout
    assert ("registration.unregister" in finished.stdout) is leaves
