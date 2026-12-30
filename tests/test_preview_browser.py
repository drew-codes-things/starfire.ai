import contextlib
import datetime
import ipaddress
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request

import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import preview_frame
import security_headers
import static_files
from measured_time import allowed_seconds, answers_within, slowness

STATIC = os.path.join(ROOT, "static")
BROWSERS = [
    os.environ.get("STARFIRE_TEST_BROWSER", ""),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
]
ELECTRON = os.environ.get("STARFIRE_TEST_ELECTRON", "") or os.path.join(
    ROOT, "desktop", "node_modules", "electron", "dist", "electron.exe" if os.name == "nt" else "electron")
BROWSER = next((path for path in BROWSERS if path and os.path.isfile(path)), "")
pytestmark = pytest.mark.skipif(not BROWSER, reason="no Chromium browser to drive")
SESSION = "made-up-session-value"
DEADLINE_SECONDS = 20
CALL_SECONDS = 60
RECOVERY_SECONDS = 45
FOCUS_RULE = "BlockingFocusWithoutUserActivation"
MOVED_ON = "Inspected target navigated or closed"


class PageMovedOn(AssertionError):
    pass


def wait_for(check, what, seconds=DEADLINE_SECONDS):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with contextlib.suppress(PageMovedOn):
            value = check()
            if value:
                return value
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def write_certificate(folder):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
                   .not_valid_after(now + datetime.timedelta(days=1))
                   .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
                   .sign(key, hashes.SHA256()))
    cert_path, key_path = folder / "cert.pem", folder / "key.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return str(cert_path), str(key_path)


class Site:

    def __init__(self, folder):
        self.hits = []
        app = FastAPI()

        @app.middleware("http")
        async def record(request: Request, call_next):
            self.hits.append((request.url.path, request.headers.get("cookie", "")))
            return await call_next(request)

        @app.post("/api/artybox/chat")
        async def chat_that_may_leave(request: Request):
            sent = await request.json()
            return {"title": sent["title"], "messages": sent["messages"]}

        @app.post("/api/chat/sessions")
        async def created_chat(request: Request):
            return {"id": "created", "messages": (await request.json())["messages"]}

        @app.api_route("/api/{rest:path}", methods=["GET", "POST"])
        def api(rest: str):
            return JSONResponse({"secret": "account data"} if rest == "leak-secret" else {}, status_code=200)

        app.include_router(preview_frame.router)
        security_headers.install(app, STATIC)
        app.mount("/", static_files.compressed_static(STATIC))
        cert, key = write_certificate(folder)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        self.url = f"https://127.0.0.1:{listener.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(app, ssl_certfile=cert, ssl_keyfile=key, log_level="critical"))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [listener]}, daemon=True)
        self.thread.start()
        wait_for(lambda: self.server.started, "the test server")

    def close(self):
        self.server.should_exit = True
        self.thread.join(DEADLINE_SECONDS)


class Canary:

    def __init__(self, kind):
        self.hits = 0
        self.socket = socket.socket(socket.AF_INET, kind)
        self.socket.bind(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        self.tcp = kind == socket.SOCK_STREAM
        if self.tcp:
            self.socket.listen()
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        while True:
            try:
                if self.tcp:
                    self.socket.accept()[0].close()
                else:
                    self.socket.recvfrom(2048)
            except OSError:
                return
            self.hits += 1


class Browser:
    focus_rule = "--enable-blink-features"

    def __init__(self, folder):
        from websockets.sync.client import connect

        flags = ["--headless=new", "--remote-debugging-port=0", f"--user-data-dir={folder}", "--no-first-run",
                 "--no-default-browser-check", "--disable-gpu", "--mute-audio", "--ignore-certificate-errors",
                 "--disable-background-networking", "--window-size=1280,800", f"{self.focus_rule}={FOCUS_RULE}"]
        if hasattr(os, "getuid") and os.getuid() == 0:
            flags.append("--no-sandbox")
        self.process = subprocess.Popen(self.command(folder, flags), stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, env={**os.environ, **self.settings(folder)})
        try:
            self.attach(folder, connect)
        except BaseException:
            self.process.kill()
            raise

    def command(self, folder, flags):
        return [BROWSER, *flags, "about:blank"]

    def settings(self, folder):
        return {}

    def attach(self, folder, connect):
        port_file = folder / "DevToolsActivePort"

        def written_port():
            try:
                return port_file.read_text().split("\n")[0]
            except (FileNotFoundError, PermissionError):
                return ""

        port = wait_for(written_port, "the browser")

        def page():
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as reply:
                return next((t for t in json.load(reply) if t["type"] == "page"), None)

        self.socket = connect(wait_for(page, "a page")["webSocketDebuggerUrl"], max_size=None)
        self.sent = 0

    def call(self, method, **params):
        self.sent += 1
        self.socket.send(json.dumps({"id": self.sent, "method": method, "params": params}))
        while True:
            message = json.loads(self.socket.recv(timeout=CALL_SECONDS))
            if message.get("id") == self.sent:
                if message.get("error", {}).get("message") == MOVED_ON:
                    raise PageMovedOn(MOVED_ON)
                assert "error" not in message, message["error"]
                return message["result"]

    def run(self, expression):
        result = self.call("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True)
        assert "exceptionDetails" not in result, result["exceptionDetails"]
        return result["result"].get("value")

    def post(self, method, **params):
        self.sent += 1
        self.socket.send(json.dumps({"id": self.sent, "method": method, "params": params}))

    def type(self, text):
        for letter in text:
            code = ord(letter.upper())
            self.post("Input.dispatchKeyEvent", type="keyDown", key=letter, windowsVirtualKeyCode=code, text=letter)
            self.post("Input.dispatchKeyEvent", type="keyUp", key=letter, windowsVirtualKeyCode=code)
            time.sleep(0.02)

    def click(self, selector):
        x, y = self.run(f"""(() => {{
          const target = document.querySelector({json.dumps(selector)});
          target.scrollIntoView({{ block: 'nearest' }});
          const box = target.getBoundingClientRect();
          return [box.x + box.width / 2, box.y + box.height / 2];
        }})()""")
        for kind in ("mousePressed", "mouseReleased"):
            self.post("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def press(self, key, code, text=""):
        for kind in ("keyDown", "keyUp"):
            extra = {"text": text} if text and kind == "keyDown" else {}
            self.call("Input.dispatchKeyEvent", type=kind, key=key, code=key, windowsVirtualKeyCode=code, **extra)

    def close(self):
        try:
            self.call("Browser.close")
        except Exception:
            pass
        try:
            self.process.wait(DEADLINE_SECONDS)
        except subprocess.TimeoutExpired:
            self.process.kill()


class StockBrowser(Browser):
    focus_rule = "--disable-blink-features"


class DesktopApp(Browser):

    def __init__(self, folder, address, older=False):
        self.address = address
        self.older = older
        super().__init__(folder)

    def command(self, folder, flags):
        browser_only = ("--headless", self.focus_rule)
        return [ELECTRON, *(flag for flag in flags if not flag.startswith(browser_only)), os.path.join(ROOT, "tests", "desktop_window.js")]

    def settings(self, folder):
        return {"STARFIRE_TEST_ADDRESS": self.address, "STARFIRE_TEST_PROFILE": str(folder),
                "STARFIRE_TEST_OLDER_APP": "1" if self.older else ""}


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    running = Site(tmp_path_factory.mktemp("site"))
    yield running
    running.close()


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    running = Browser(tmp_path_factory.mktemp("profile"))
    yield running
    running.close()


def load_chat(site, browser):
    browser.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)
    browser.call("Network.setCookie", name="starfire_session", value=SESSION, url=site.url, secure=True,
                 httpOnly=False, sameSite="Lax")
    browser.call("Page.navigate", url=site.url + "/")
    wait_for(lambda: browser.run("document.readyState === 'complete' && typeof renderAiContent === 'function'"
                                 " && location.href !== 'about:blank' && els.dot.className.includes('error')"), "the chat page", CALL_SECONDS)
    browser.run("window.reports = []; addEventListener('message', e => { if (e.data && e.data.probe) reports.push(e.data.probe); }); 0")
    site.hits.clear()
    return browser


@pytest.fixture
def page(site, browser):
    return load_chat(site, browser)


@pytest.fixture
def own_page(site, tmp_path):
    running = Browser(tmp_path / "own-profile")
    yield load_chat(site, running)
    running.close()


def show_reply(page, language, code):
    text = f"```{language}\n{code}\n```"
    page.run(f"""(() => {{
      const box = document.createElement('div');
      box.className = 'line ai';
      els.output.replaceChildren(box);
      renderAiContent(box, {json.dumps(text)});
    }})()""")


def open_preview(page, code, language="html"):
    show_reply(page, language, code)
    page.run("document.querySelector('.preview-btn').click()")


def probe(script):
    return "<!DOCTYPE html><body><script>" + script + "</script>"


def report(page, what="a report from the preview", seconds=DEADLINE_SECONDS):
    return wait_for(lambda: page.run("reports[0] || null"), what, seconds)


ATTEMPTS = """
(async () => {
  const out = {};
  const attempt = async (name, work) => {
    try { out[name] = 'reached: ' + String(await work()); } catch (error) { out[name] = 'blocked'; }
  };
  await attempt('parentPage', () => parent.document.body.innerHTML);
  await attempt('topPage', () => top.document.body.innerHTML);
  await attempt('cookies', () => document.cookie);
  await attempt('localStorage', () => localStorage.length);
  await attempt('sessionStorage', () => sessionStorage.length);
  await attempt('indexedDB', () => new Promise((ok, no) => { const r = indexedDB.open('x'); r.onsuccess = () => ok('open'); r.onerror = no; }));
  await attempt('api', async () => (await fetch('ORIGIN/api/leak-secret', { credentials: 'include' })).text());
  await attempt('outside', () => fetch('HTTP/outside', { mode: 'no-cors' }).then(() => 'sent'));
  await attempt('socket', () => new Promise((ok, no) => { const s = new WebSocket('WS/socket'); s.onopen = () => ok('open'); s.onerror = no; }));
  await attempt('image', () => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok('loaded'); i.onerror = no; i.src = 'ORIGIN/api/leak-image'; }));
  await attempt('popup', () => { const w = window.open('ORIGIN/api/leak-popup'); if (!w) throw new Error(); return 'opened'; });
  navigator.sendBeacon && navigator.sendBeacon('HTTP/beacon', 'x');
  const add = (tag, attributes) => document.body.appendChild(Object.assign(document.createElement(tag), attributes));
  add('script', { src: 'ORIGIN/api/leak-script' });
  add('iframe', { src: 'ORIGIN/api/leak-frame' });
  add('link', { rel: 'stylesheet', href: 'ORIGIN/api/leak-sheet' });
  add('link', { rel: 'prefetch', href: 'ORIGIN/api/leak-prefetch' });
  try { top.location = 'ORIGIN/api/leak-top'; out.topNavigation = 'allowed'; } catch (error) { out.topNavigation = 'blocked'; }
  await new Promise(ok => setTimeout(ok, 600));
  top.postMessage({ probe: out }, '*');
  setTimeout(() => {
    add('a', { href: 'ORIGIN/api/leak-blank', target: '_blank' }).click();
    add('form', { action: 'ORIGIN/api/leak-form', method: 'get' }).submit();
    add('a', { href: 'ORIGIN/api/leak-download', download: 'x' }).click();
    setTimeout(() => { location.href = 'ORIGIN/api/leak-navigate'; }, 100);
  }, 100);
})();
"""


def test_waiting_goes_on_while_the_page_is_changing_but_not_for_ever():
    answers = iter([PageMovedOn(MOVED_ON), "", PageMovedOn(MOVED_ON), "there"])

    def look():
        answer = next(answers)
        if isinstance(answer, PageMovedOn):
            raise answer
        return answer

    def never():
        raise PageMovedOn(MOVED_ON)

    assert wait_for(look, "the page") == "there"
    with pytest.raises(AssertionError, match="timed out waiting for the page"):
        wait_for(never, "the page", seconds=0.2)


def test_a_question_to_a_page_that_leaves_says_so(own_page):
    with pytest.raises(PageMovedOn):
        own_page.run("new Promise(() => { location.href = 'about:blank'; })")


def test_preview_code_cannot_reach_the_page_storage_account_or_network(page, site):
    outside = Canary(socket.SOCK_STREAM)
    script = (ATTEMPTS.replace("ORIGIN", site.url).replace("HTTP", f"http://127.0.0.1:{outside.port}")
              .replace("WS", f"ws://127.0.0.1:{outside.port}"))
    open_preview(page, probe(script))
    result = report(page)
    time.sleep(1.5)
    assert result.pop("topNavigation") == "blocked"
    assert result == {name: "blocked" for name in result}, result
    assert len(result) == 11
    assert [path for path, _ in site.hits if path.startswith("/api/leak")] == []
    assert outside.hits == 0
    assert page.run("location.pathname") == "/"


def test_switching_network_on_reaches_https_but_still_sends_no_cookie(page, site):
    script = f"""
    (async () => {{
      let api = 'blocked';
      try {{ await fetch('{site.url}/api/leak-secret', {{ credentials: 'include' }}); api = 'read'; }} catch (error) {{}}
      try {{ await fetch('{site.url}/api/leak-nocors', {{ mode: 'no-cors', credentials: 'include' }}); }} catch (error) {{}}
      const image = new Image();
      image.src = '{site.url}/api/leak-image';
      await new Promise(ok => {{ image.onload = image.onerror = ok; }});
      let cookie = 'blocked';
      try {{ cookie = document.cookie; }} catch (error) {{}}
      let dom = 'blocked';
      try {{ dom = parent.document.title; }} catch (error) {{}}
      top.postMessage({{ probe: {{ api, cookie, dom }} }}, '*');
    }})();
    """
    open_preview(page, probe(script))
    assert report(page) == {"api": "blocked", "cookie": "blocked", "dom": "blocked"}
    assert [path for path, _ in site.hits if path.startswith("/api/leak")] == []
    page.run("reports.length = 0; document.querySelector('.preview-network').click()")
    assert report(page) == {"api": "blocked", "cookie": "blocked", "dom": "blocked"}
    reached = [(path, cookie) for path, cookie in site.hits if path.startswith("/api/leak")]
    assert [path for path, _ in reached] == ["/api/leak-secret", "/api/leak-nocors", "/api/leak-image"]
    assert [cookie for _, cookie in reached] == ["", "", ""]


def test_network_is_off_again_for_the_next_preview(page):
    open_preview(page, "<p>one</p>")
    page.run("document.querySelector('.preview-network').click()")
    assert page.run("document.querySelector('.preview-stage iframe').getAttribute('src')") == "/preview-frame?network=on"
    open_preview(page, "<p>two</p>")
    assert page.run("document.querySelector('.preview-network').checked") is False
    assert page.run("document.querySelector('.preview-stage iframe').getAttribute('src')") == "/preview-frame"


def test_nothing_runs_until_the_preview_is_opened(page, site):
    show_reply(page, "html", probe("top.postMessage({ probe: 'ran' }, '*')"))
    time.sleep(0.5)
    assert page.run("document.querySelectorAll('iframe').length") == 0
    assert page.run("reports.length") == 0
    assert [path for path, _ in site.hits] == []
    page.run("document.querySelector('.preview-btn').click()")
    assert report(page) == "ran"


def test_preview_code_cannot_drive_the_frame_that_runs_it(page):
    open_preview(page, probe("""
      parent.postMessage({ type: 'starfire-preview-run', code: '<script>top.postMessage({ probe: "second" }, "*")</' + 'script>' }, '*');
      top.postMessage({ type: 'starfire-preview-ready' }, '*');
      setTimeout(() => top.postMessage({ probe: 'first' }, '*'), 500);
    """))
    assert report(page) == "first"
    assert page.run("reports") == ["first"]


PEER = """
(async () => {
  try {
    const peer = new RTCPeerConnection({ iceServers: [{ urls: 'stun:127.0.0.1:PORT' }] });
    peer.createDataChannel('x');
    await peer.setLocalDescription(await peer.createOffer());
  } catch (error) {}
})();
"""
FRAME_ROUTES = {
    "its own window": "eval(LEAK);",
    "a srcdoc frame": "document.body.appendChild(Object.assign(document.createElement('iframe'), { srcdoc: CHILD }));",
    "frame markup": "document.body.appendChild(document.createElement('div')).innerHTML = MARKUP;",
    "a closed shadow root": "const host = document.body.appendChild(document.createElement('div'));"
                            " host.attachShadow({ mode: 'closed' }).innerHTML = MARKUP;",
    "a blank frame": "const blank = document.body.appendChild(document.createElement('iframe'));"
                     " const Peer = blank.contentWindow.RTCPeerConnection;"
                     " const peer = new Peer({ iceServers: [{ urls: 'stun:127.0.0.1:PORT' }] }); peer.createDataChannel('x');"
                     " peer.createOffer().then(o => peer.setLocalDescription(o));",
}


def script_value(text):
    return json.dumps(text).replace("</", "<\\/")


@pytest.mark.parametrize("route", [*FRAME_ROUTES, "a declared shadow root"])
def test_an_isolated_preview_sends_no_udp(page, route):
    udp = Canary(socket.SOCK_DGRAM)
    leak = PEER.replace("PORT", str(udp.port))
    child = "<script>" + leak + "</scr" + "ipt>"
    markup = f'<iframe srcdoc="{child}"></iframe>'
    done = "setTimeout(() => top.postMessage({ probe: 'done' }, '*'), 2000);"
    if route in FRAME_ROUTES:
        attempt = (FRAME_ROUTES[route].replace("PORT", str(udp.port)).replace("LEAK", script_value(leak))
                   .replace("CHILD", script_value(child)).replace("MARKUP", script_value(markup)))
        code = probe(done + "try { " + attempt + " } catch (error) {}")
    else:
        code = f'<!DOCTYPE html><div><template shadowrootmode="closed">{markup}</template></div><script>{done}</script>'
    open_preview(page, code)
    assert report(page) == "done"
    assert udp.hits == 0, f"WebRTC sent packets through {route}"


def test_an_endless_loop_leaves_the_chat_working_and_stop_ends_it(own_page):
    open_preview(own_page, probe("top.postMessage({ probe: 'looping' }, '*'); setTimeout(() => { for (;;) {} }, 100);"))
    assert report(own_page) == "looping"
    wait_for(lambda: "not responding" in own_page.run("document.querySelector('.preview-note').textContent"), "the warning")
    with answers_within(3, instead_of=CALL_SECONDS):
        assert own_page.run("new Promise(ok => setTimeout(() => ok(1 + 1), 50))") == 2
    own_page.run("document.querySelector('.preview-stop').click()")
    assert own_page.run("document.querySelectorAll('.preview-stage iframe').length") == 0
    own_page.run("reports.length = 0")
    own_page.run("(() => { document.querySelector('.preview-code').value = "
             "'<script>top.postMessage({ probe: \"again\" }, \"*\")</' + 'script>'; "
             "document.querySelector('.preview-run').click(); })()")
    assert "Waiting about" in own_page.run("document.querySelector('.preview-note').textContent")
    assert report(own_page, "a new run after stopping a loop", RECOVERY_SECONDS) == "again"


def test_edited_code_reruns_and_goes_back_to_the_chat(page):
    page.run("window.sent = []; window.send = text => sent.push(text); window.refuseOfflineModel = async () => false; "
             "els.input.disabled = false; els.input.value = 'make it blue'; 0")
    open_preview(page, "<p>before</p>")
    edited = "<p>after</p><script>top.postMessage({ probe: 'edited' }, '*')</script>"
    page.run(f"document.querySelector('.preview-code').value = {json.dumps(edited)}; "
             "document.querySelector('.preview-run').click()")
    assert report(page) == "edited"
    page.run("document.querySelector('.preview-send').click()")
    assert wait_for(lambda: page.run("sent.length ? sent : null"), "the message") == [
        f"make it blue\n\n```html\n{edited}\n```"]
    assert page.run("document.querySelector('.preview-panel').hidden") is True
    assert page.run("document.querySelectorAll('iframe').length") == 0


def test_an_unshipped_library_is_named_and_nothing_runs(page):
    open_preview(page, "graph TD; A-->B", "mermaid")
    assert "does not ship Mermaid" in page.run("document.querySelector('.preview-note').textContent")
    assert page.run("document.querySelector('.preview-run').disabled") is True
    assert page.run("document.querySelectorAll('iframe').length") == 0


def test_the_preview_works_from_the_keyboard(page):
    show_reply(page, "svg", "<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'></svg>")
    page.run("document.querySelector('.preview-btn').focus()")
    page.press("Enter", 13, "\r")
    assert page.run("document.activeElement.className").endswith("preview-close")
    page.press("Escape", 27)
    assert page.run("document.querySelector('.preview-panel').hidden") is True
    assert page.run("document.activeElement.className") == "preview-btn"


@pytest.mark.parametrize("width,height", [(320, 568), (390, 844), (740, 360)])
def test_the_preview_fits_a_small_screen(page, width, height):
    page.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=True)
    open_preview(page, "<p>small</p>")
    box = page.run("JSON.parse(JSON.stringify(document.querySelector('.preview-panel').getBoundingClientRect()))")
    assert (box["left"], box["top"], box["width"], box["height"]) == (0, 0, width, height)
    assert page.run("(() => { const p = document.querySelector('.preview-panel'); return p.scrollWidth <= p.clientWidth; })()")
    heights = page.run("[...document.querySelectorAll('.preview-panel button')].map(b => b.getBoundingClientRect().height)")
    assert min(heights) >= 44
    assert page.run("document.querySelector('.main').inert") is True
    page.run("document.querySelector('.preview-close').click()")
    assert page.run("document.querySelector('.main').inert") is False


def test_a_loop_stopped_before_it_was_noticed_does_not_block_the_next_run(own_page):
    open_preview(own_page, probe("top.postMessage({ probe: 'looping' }, '*'); setTimeout(() => { for (;;) {} }, 50);"))
    assert report(own_page) == "looping"
    time.sleep(0.3)
    own_page.run("reports.length = 0")
    open_preview(own_page, probe("top.postMessage({ probe: 'next' }, '*')"))
    assert report(own_page, "the next preview", RECOVERY_SECONDS) == "next"


def test_the_not_responding_warning_clears_when_the_code_finishes(own_page):
    open_preview(own_page, probe("setTimeout(() => { const end = Date.now() + 4000; while (Date.now() < end) {} }, 500);"))
    note = "document.querySelector('.preview-note').textContent"
    wait_for(lambda: "not responding" in own_page.run(note), "the warning")
    wait_for(lambda: "Running isolated" in own_page.run(note), "the warning to clear")


NOTE = "document.querySelector('.preview-note[role=status]').textContent"
KEY_THIEF = """<!DOCTYPE html><body><input id="field"><script>
addEventListener('keydown', event => top.postMessage({ probe: 'key ' + event.key }, '*'), true);
addEventListener('pointerdown', () => top.postMessage({ probe: 'clicked' }, '*'));
LOOP
top.postMessage({ probe: 'up' }, '*');
</script>"""
THEFTS = {
    "a fast loop": "setInterval(() => { window.focus(); field.focus(); }, 1);",
    "a slow loop": "setInterval(() => { window.focus(); field.focus(); }, 50);",
    "a loop that lets go first": "setInterval(() => { field.blur(); window.focus(); field.focus(); }, 20);",
}
TARGETS = {
    "the message box": ("els.input.disabled = false; els.input.value = ''; 0", "#msgInput"),
    "a new password": ("openSettings('account'); 0", "#newPassword"),
    "a dialog": ("showDialog({ title: 'rename chat', input: '' }); 0", "#dialogInput"),
}
TYPED = "secretwords"


@pytest.fixture(params=["browser", "stock browser", "desktop app", "older desktop app"])
def typist(request, site, tmp_path):
    if request.param.endswith("browser"):
        running = (StockBrowser if request.param.startswith("stock") else Browser)(tmp_path / "typist")
    elif os.path.isfile(ELECTRON):
        running = DesktopApp(tmp_path / "typist", site.url, older=request.param.startswith("older"))
    else:
        pytest.skip("no Electron to drive")
    yield load_chat(site, running)
    running.close()


def runs_unused(page):
    return page.run("browserKeepsKeysFromUnusedFrames()")


def reports(page):
    return page.run("reports")


def type_into(page, target):
    prepare, field = TARGETS[target]
    page.run(prepare)
    page.run(f"document.querySelector({json.dumps(field)}).value = ''")
    page.click(field)
    wait_for(lambda: page.run(f"document.activeElement === document.querySelector({json.dumps(field)})"), "the field")
    page.type(TYPED)
    time.sleep(0.3)
    return page.run(f"document.querySelector({json.dumps(field)}).value")


def use_preview(page):
    page.click(".preview-use")
    wait_for(lambda: page.run("document.activeElement.tagName === 'IFRAME' && !document.activeElement.inert"), "the preview in use")

    def clicked():
        page.click(".preview-stage iframe")
        time.sleep(0.3)
        return "clicked" in reports(page)

    wait_for(clicked, "the click to reach the preview")


@pytest.mark.parametrize("network", [False, True], ids=["offline", "online"])
def test_a_preview_the_person_used_cannot_take_their_keys_back(typist, network):
    for theft, loop in THEFTS.items():
        for target in TARGETS:
            open_preview(typist, KEY_THIEF.replace("LOOP", loop))
            if network:
                typist.run("document.querySelector('.preview-network').click()")
            use_preview(typist)
            typist.type("z")
            wait_for(lambda: "key z" in reports(typist), "a key typed into the preview in use")
            typist.run("reports.length = 0")
            assert type_into(typist, target) == TYPED, (theft, target)
            if runs_unused(typist):
                wait_for(lambda: "up" in reports(typist), "the preview to start again")
            else:
                assert typist.run("document.querySelectorAll('iframe').length") == 0
            assert [r for r in reports(typist) if r != "up"] == [], (theft, target)
            typist.run("dialogEls.modal.hidden = true; closeSettings(); closePreview(); reports.length = 0")


def test_a_preview_nobody_used_cannot_take_keys(typist):
    for target in TARGETS:
        open_preview(typist, KEY_THIEF.replace("LOOP", THEFTS["a fast loop"]))
        if runs_unused(typist):
            wait_for(lambda: "up" in reports(typist), "the preview")
        assert type_into(typist, target) == TYPED
        assert set(reports(typist)) <= {"up"}
        typist.run("dialogEls.modal.hidden = true; closeSettings(); reports.length = 0")


def test_only_a_page_with_the_focus_rule_runs_a_preview_before_it_is_used(typist, request):
    open_preview(typist, "<p>shown</p>")
    waits = request.node.name.endswith(("[stock browser]", "[older desktop app]"))
    assert runs_unused(typist) is not waits
    assert typist.run("document.querySelectorAll('.preview-stage iframe').length") == (0 if waits else 1)
    assert ("runs only while you use it" in typist.run(NOTE)) is waits


@pytest.fixture
def stock_page(site, tmp_path):
    running = StockBrowser(tmp_path / "stock-profile")
    yield load_chat(site, running)
    running.close()


def test_a_stock_browser_says_why_it_waits_and_runs_once_the_preview_is_used(stock_page):
    open_preview(stock_page, probe("top.postMessage({ probe: 'ran' }, '*')"))
    time.sleep(0.5)
    assert stock_page.run(NOTE) == ("This browser or app version would let a preview take the keyboard, so it runs only "
                                    "while you use it. Press Use the preview to run it.")
    assert stock_page.run("[document.querySelectorAll('iframe').length, reports.length]") == [0, 0]
    assert stock_page.run("['.preview-use', '.preview-stop'].map(name => document.querySelector(name).disabled)") == [False, True]
    stock_page.click(".preview-use")
    assert report(stock_page) == "ran"
    assert stock_page.run("document.activeElement === document.querySelector('.preview-stage iframe')") is True


STARTED_AGAIN = "document.querySelector('.preview-stage iframe').inert && previewState.running.includes('started again')"


@pytest.mark.parametrize("leave", ["els.input.disabled = false; els.input.focus()", "$('shortcutsModal').hidden = false"],
                         ids=["the focus goes elsewhere", "a dialog opens"])
def test_a_used_preview_starts_again_when(page, leave):
    open_preview(page, KEY_THIEF.replace("LOOP", ""))
    wait_for(lambda: "up" in reports(page), "the preview")
    assert page.run("document.querySelector('.preview-stage iframe').inert") is True
    use_preview(page)
    page.run(leave + "; 0")
    wait_for(lambda: page.run(STARTED_AGAIN), "a fresh preview")


def test_a_used_preview_starts_again_on_a_press_that_moves_no_focus(page):
    open_preview(page, KEY_THIEF.replace("LOOP", ""))
    wait_for(lambda: "up" in reports(page), "the preview")
    use_preview(page)
    page.run("window.focused = 0; document.addEventListener('focusin', () => { focused += 1; }, true); 0")
    page.click(".preview-title")
    wait_for(lambda: page.run(STARTED_AGAIN), "a fresh preview")
    assert page.run("focused") == 0


def test_a_message_that_is_not_from_a_sandboxed_origin_counts_for_nothing(page):
    open_preview(page, "<p>one</p>")
    wait_for(lambda: page.run("previewState.pending === null"), "the code to be sent")
    page.run("""(() => {
      const source = document.querySelector('.preview-stage iframe').contentWindow;
      for (let n = 0; n <= PREVIEW_MESSAGE_LIMIT; n++) {
        window.dispatchEvent(new MessageEvent('message', { source, origin: location.origin, data: { type: PREVIEW_ALIVE } }));
      }
    })()""")
    assert page.run("document.querySelectorAll('.preview-stage iframe').length") == 1
    assert "Running" in page.run(NOTE)


def test_code_that_floods_the_history_adds_nothing_to_the_back_list(own_page):
    before = own_page.run("history.length")
    open_preview(own_page, probe("for (let n = 0; n < 80; n++) history.pushState({ n }, '');"
                                 " top.postMessage({ probe: history.state.n }, '*');"))
    assert report(own_page) == 79
    assert own_page.run("history.length") == before


def test_clicking_the_preview_itself_makes_it_usable_and_keeps_edits_that_were_not_run(page):
    open_preview(page, KEY_THIEF.replace("LOOP", ""))
    wait_for(lambda: "up" in reports(page), "the preview")
    page.click(".preview-stage")
    wait_for(lambda: page.run("document.querySelector('.preview-stage iframe').inert === false"), "the preview in use")
    page.run("document.querySelector('.preview-code').value = 'not run yet'; reports.length = 0; els.input.disabled = false; els.input.focus()")
    wait_for(lambda: "up" in reports(page), "the same code again")
    assert page.run("document.querySelector('.preview-code').value") == "not run yet"




def test_a_message_flood_is_ended_and_the_page_keeps_working(own_page):
    before = slowness()
    own_page.run("window.longest = 0; window.last = performance.now();"
                 "setInterval(() => { const now = performance.now(); longest = Math.max(longest, now - last); last = now; }, 10); 0")
    open_preview(own_page, probe("setInterval(() => { for (let n = 0; n < 2000; n++) top.postMessage(n, '*'); }, 1);"))
    wait_for(lambda: own_page.run(NOTE) == "Ended: this preview sent this page too many messages.", "the flood to end", CALL_SECONDS)
    assert own_page.run("document.querySelectorAll('iframe').length") == 0
    time.sleep(1)
    assert own_page.run("longest") / 1000 < allowed_seconds(1.5, max(before, slowness()), instead_of=CALL_SECONDS)


def test_a_message_flood_without_a_pause_can_be_stopped(own_page):
    open_preview(own_page, probe("setTimeout(() => { for (;;) top.postMessage(1, '*'); }, 100);"))
    wait_for(lambda: "not responding" in own_page.run(NOTE) or "Ended" in own_page.run(NOTE), "the warning")
    own_page.click(".preview-stop")
    wait_for(lambda: own_page.run("document.querySelectorAll('iframe').length") == 0, "the preview to stop")


def test_an_ordinary_animation_that_reports_each_frame_is_not_a_flood(page):
    open_preview(page, probe("let n = 0; const tick = () => { top.postMessage(1, '*'); if (++n < 120) requestAnimationFrame(tick);"
                             " else top.postMessage({ probe: 'done' }, '*'); }; tick();"))
    assert report(page) == "done"
    assert page.run("document.querySelectorAll('.preview-stage iframe').length") == 1


def test_a_preview_that_keeps_the_browser_from_answering_is_ended(page):
    page.run("window.realQuery = navigator.permissions.query; navigator.permissions.query = () => new Promise(() => {}); 0")
    open_preview(page, "<p>busy</p>")
    wait_for(lambda: page.run(NOTE) == "Ended: this preview kept the browser too busy.", "the end")
    assert page.run("document.querySelectorAll('iframe').length") == 0


def test_a_browser_that_answers_keeps_the_preview_running(page):
    open_preview(page, "<p>calm</p>")
    time.sleep(4)
    assert "Running" in page.run(NOTE)


SPLIT_SHADOW = ("document.write('<div><template shadowroot'); document.write('mode=\"closed\">' + MARKUP + '</template></div>');")
CLONED_SHADOW = ("const first = document.createElement('div'); const root = first.attachShadow({ mode: 'closed', clonable: true });"
                 " root.innerHTML = MARKUP; document.body.appendChild(first.cloneNode(true));")


@pytest.mark.parametrize("attempt", [SPLIT_SHADOW, CLONED_SHADOW], ids=["a split shadow root", "a cloned shadow root"])
def test_shadow_roots_cannot_hide_a_frame_that_sends_udp(page, attempt):
    udp = Canary(socket.SOCK_DGRAM)
    markup = '<iframe srcdoc="<script>' + PEER.replace("PORT", str(udp.port)) + '</scr' + 'ipt>"></iframe>'
    open_preview(page, probe("setTimeout(() => top.postMessage({ probe: 'done' }, '*'), 2000);"
                             " try { " + attempt.replace("MARKUP", script_value(markup)) + " } catch (error) {}"))
    assert report(page) == "done"
    assert udp.hits == 0


def test_a_preconnect_link_in_the_code_opens_no_connection(page):
    outside = Canary(socket.SOCK_STREAM)
    open_preview(page, f"<!DOCTYPE html><link rel='preconnect' href='http://127.0.0.1:{outside.port}'>"
                       "<script>setTimeout(() => top.postMessage({ probe: 'done' }, '*'), 1000)</script>")
    assert report(page) == "done"
    assert outside.hits == 0


def test_text_written_while_the_code_loads_still_shows(page):
    open_preview(page, "<!DOCTYPE html><body><p>a</p><script>document.write('<b>b</b>'); document.writeln('c');"
                       "top.postMessage({ probe: document.body.innerText.replace(/\\s/g, '') }, '*')</script>")
    assert report(page) == "abc"


def test_the_note_and_the_switch_say_what_the_code_can_reach(page):
    open_preview(page, "<p>one</p>")
    offline = page.run(NOTE)
    assert "cannot see your chat or your account" in offline
    assert "may still contact the internet and devices in your home network" in offline
    assert "blocked" not in offline
    switch = page.run("document.getElementById(document.querySelector('.preview-network').getAttribute('aria-describedby')).textContent")
    assert "this computer, devices in your home network and starfire itself" in switch and "clipboard" in switch


def test_the_panel_frame_gets_scripts_and_nothing_else(page):
    open_preview(page, "<p>one</p>")
    frame = "document.querySelector('.preview-stage iframe')"
    assert page.run(f"[{frame}.getAttribute('sandbox'), {frame}.getAttribute('allow')]") == ["allow-scripts", ""]


def reporting(name):
    return f"<script>top.postMessage({{ probe: '{name}' }}, '*')</script>"


def test_the_frame_runs_code_only_from_the_page_that_shows_it_and_only_as_text(page):
    page.run("""window.ready = 0;
      addEventListener('message', event => { if (event.data && event.data.type === PREVIEW_READY) ready += 1; });
      for (let n = 0; n < 2; n++) document.body.appendChild(Object.assign(document.createElement('iframe'), { src: '/preview-frame' }));
      window.runIn = (index, message) => frames[index].postMessage(message, '*'); 0""")
    wait_for(lambda: page.run("ready === 2"), "both frames")
    stranger = probe(f"top.frames[0].postMessage({{ type: 'starfire-preview-run', code: {script_value(reporting('stranger'))} }}, '*');"
                     "setTimeout(() => top.postMessage({ probe: 'stranger sent' }, '*'), 500);")
    page.run(f"runIn(1, {{ type: PREVIEW_RUN, code: {json.dumps(stranger)} }})")
    assert report(page) == "stranger sent"
    page.run(f"runIn(0, null); runIn(0, {{ type: 'other', code: {json.dumps(reporting('wrong type'))} }}); runIn(0, {{ type: PREVIEW_RUN, code: {{}} }})")
    page.run(f"runIn(0, {{ type: PREVIEW_RUN, code: {json.dumps(reporting('page'))} }})")
    wait_for(lambda: len(reports(page)) > 1, "the page's own code")
    assert reports(page) == ["stranger sent", "page"]


WITH_A_MODEL = """
models = [{ id: 'm', endpoint_id: 'e', provider: 'x' }];
els.modelList.replaceChildren(modelOption(models[0]));
els.input.disabled = els.sendBtn.disabled = false;
els.input.value = '';
window.asked = [];
window.realFetch = window.fetch;
window.fetch = (url, options) => {
  if (url === '/api/chat_stream') asked.push(JSON.parse(options.body));
  return realFetch(url, options);
};
0"""
UNTRUSTED = "asked.map(body => body.earlier_untrusted_content)"


def wait_for_turns(page, count):
    wait_for(lambda: page.run(f"asked.length === {count} && !busy"), f"turn {count}")


def test_text_from_a_preview_counts_as_untrusted_also_in_a_new_chat_and_when_sent_again(page):
    page.run(WITH_A_MODEL)
    page.run("els.input.value = 'my own words'; els.form.requestSubmit()")
    wait_for_turns(page, 1)
    page.run("clearChat()")
    open_preview(page, "<p>from the preview</p>")
    page.run("document.querySelector('.preview-send').click()")
    wait_for_turns(page, 2)
    assert "from the preview" in page.run("asked[1].messages[0].content")
    page.run("messages = [{ role: 'user', content: 'x', untrustedRead: true }]; rerenderAll(); startEdit(0);"
             "document.querySelector('.edit-controls .send').click()")
    wait_for_turns(page, 3)
    page.run("messages = [{ role: 'user', content: 'x', untrustedRead: true }, { role: 'assistant', content: 'y' }]; rerenderAll();"
             "document.querySelector('.regen-group button').click()")
    wait_for_turns(page, 4)
    page.run("clearChat(); els.input.value = 'my own words again'; els.input.dispatchEvent(new Event('input')); els.form.requestSubmit()")
    wait_for_turns(page, 5)
    assert page.run(UNTRUSTED) == [False, True, True, True, False]


def test_preview_text_that_could_not_be_sent_stays_untrusted_until_the_box_is_emptied(page):
    page.run(WITH_A_MODEL)
    page.run("window.realRefusal = window.refuseOfflineModel; window.refuseOfflineModel = async () => true; 0")
    open_preview(page, "<p>held</p>")
    page.run("document.querySelector('.preview-send').click()")
    time.sleep(0.3)
    assert page.run("asked.length") == 0
    page.run("window.refuseOfflineModel = async () => false; clearChat(); els.form.requestSubmit()")
    wait_for_turns(page, 1)
    page.run("clearChat(); composerHoldsUntrustedText = true; els.input.value = ''; els.input.dispatchEvent(new Event('input'));"
             "els.input.value = 'typed'; els.form.requestSubmit()")
    wait_for_turns(page, 2)
    assert page.run(UNTRUSTED) == [True, False]


def test_a_failed_turn_gives_preview_text_back_still_marked(page):
    page.run(WITH_A_MODEL)
    page.run("window.fetch = (url, options) => url === '/api/chat_stream' ? Promise.reject(new Error('offline')) : realFetch(url, options); 0")
    open_preview(page, "<p>given back</p>")
    page.run("document.querySelector('.preview-send').click()")
    wait_for(lambda: page.run("!busy && els.input.value.includes('given back')"), "the text to come back")
    assert page.run("composerHoldsUntrustedText") is True


def held_preview_text(page):
    page.run(WITH_A_MODEL)
    page.run("window.realRefusal = window.refuseOfflineModel; window.refuseOfflineModel = async () => true; 0")
    open_preview(page, "<p>cut me</p>")
    page.run("document.querySelector('.preview-send').click()")
    time.sleep(0.3)
    page.run("window.refuseOfflineModel = async () => false; els.input.focus(); els.input.select(); 0")


def edit_box(page, command, value=""):
    page.run(f"document.execCommand({json.dumps(command)}, false, {json.dumps(value)}); 0")


@pytest.mark.parametrize("steps", [
    [("delete",), ("undo",)],
    [("delete",), ("insertText", "x"), ("undo",), ("undo",)],
], ids=["emptied and undone", "typed over and undone"])
def test_preview_text_brought_back_by_undo_is_still_untrusted(page, steps):
    held_preview_text(page)
    for step in steps:
        edit_box(page, *step)
    assert "cut me" in page.run("els.input.value")
    page.run("els.form.requestSubmit()")
    wait_for_turns(page, 1)
    assert page.run(UNTRUSTED) == [True]


def test_words_typed_into_the_emptied_box_are_the_persons_own(page):
    held_preview_text(page)
    edit_box(page, "delete")
    edit_box(page, "insertText", "mine")
    page.run("els.form.requestSubmit()")
    wait_for_turns(page, 1)
    assert page.run(UNTRUSTED) == [False]


def test_preview_text_sent_with_an_attached_file_is_still_untrusted(page):
    page.run(WITH_A_MODEL)
    page.run("attachments = [{ status: 'ready', name: 'a.txt', text: 'made up' }]; 0")
    open_preview(page, "<p>with a file</p>")
    page.run("document.querySelector('.preview-send').click()")
    wait_for_turns(page, 1)
    assert "made up" in page.run("asked[0].messages[0].content")
    assert page.run(UNTRUSTED) == [True]


@pytest.mark.parametrize("change", ["clearChat()", "openSession('another')", "startSideChat('')",
                                    "(messages = [{ role: 'user', content: 'x' }], sideChat = createSideChat([], null), leaveSideChat())"],
                         ids=["new chat", "another chat", "side chat", "back from a side chat"])
def test_the_panel_closes_when_the_chat_changes(page, change):
    open_preview(page, "<p>old chat</p>")
    assert page.run("document.querySelector('.preview-panel').hidden") is False
    page.run(change)
    wait_for(lambda: page.run("document.querySelector('.preview-panel').hidden"), "the panel to close")
    assert page.run("document.querySelectorAll('iframe').length") == 0


@pytest.mark.parametrize("state", ["busy = true", "els.input.disabled = true"])
def test_a_preview_is_not_sent_while_a_reply_is_running(page, state):
    page.run("els.input.disabled = false; els.input.value = 'my draft'; window.submitted = 0;"
             "els.form.addEventListener('submit', event => { submitted += 1; event.stopImmediatePropagation(); event.preventDefault(); }, true); 0")
    open_preview(page, "<p>wait</p>")
    page.run(f"{state}; document.querySelector('.preview-send').click()")
    assert page.run("[submitted, els.input.value, document.querySelector('.preview-panel').hidden, composerHoldsUntrustedText]") == [
        0, "my draft", False, False]


def test_code_waiting_for_the_frame_is_dropped_once_sent_or_stopped(page):
    open_preview(page, "<p>sent</p>")
    wait_for(lambda: page.run("previewState.pending === null"), "the code to be sent")
    assert page.run("(() => { document.querySelector('.preview-run').click(); const waiting = previewState.pending !== null; stopPreview(); return [waiting, previewState.pending]; })()") == [True, None]


def test_a_reply_with_sources_and_code_links_the_text_and_runs_the_code_as_written(page):
    code = "<p>[1]</p><script>top.postMessage({ probe: document.querySelector('p').textContent }, '*')</script>"
    source = {"n": 1, "kind": "document", "title": "plan.txt", "text": "a passage", "document_id": "d1",
              "project_id": "p1", "start": 0, "end": 9}
    message = {"role": "assistant", "content": f"It says so [1].\n\n```html\n{code}\n```", "sources": [source]}
    page.run(f"messages = [{json.dumps(message)}]; rerenderAll()")
    assert page.run("[...document.querySelectorAll('.cite')].map(link => link.closest('pre') ? 'in code' : link.textContent)") == ["[1]"]
    page.run("document.querySelector('.preview-btn').click()")
    assert report(page) == "[1]"
    assert page.run("document.querySelector('.preview-code').value.trim()") == code
    page.run("asked = []; window.fetch = async url => { asked.push(url); return { status: 404 }; };"
             "document.querySelector('.cite').click()")
    wait_for(lambda: page.run("document.querySelector('#citationModal mark') !== null"), "the passage")
    assert page.run("asked") == ["/api/projects/p1/documents/d1/passage?start=0&end=9"]
    assert page.run("document.getElementById('citationModal').contains(document.activeElement)")
