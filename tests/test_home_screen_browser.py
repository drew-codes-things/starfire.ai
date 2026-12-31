import asyncio
import json
import os
import shutil
import socket
import sys
import threading

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_preview_browser
from test_preview_browser import ROOT, STATIC, Browser, wait_for

sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import security_headers
import static_files

pytestmark = test_preview_browser.pytestmark
IPHONE = {"userAgent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) Safari/604.1", "platform": "iPhone"}
ANDROID = {"userAgent": "Mozilla/5.0 (Linux; Android 16; Pixel 9) Chrome/143.0.0.0 Mobile Safari/537.36", "platform": "Linux armv81"}
COMPUTER = {"userAgent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/143.0.0.0 Safari/537.36", "platform": "Linux x86_64"}
SCREENS = [(375, 667, 20, 0), (390, 844, 47, 34), (360, 800, 24, 24)]
KEYBOARD_PX = 300
SIDEWAYS_KEYBOARD_PX = 200
NO_ROOM = "there isn't enough free disk space for a backup - free some space and try again"
SLOW_FILE_SECONDS = 1.5
KEPT_ADDRESSES = """(async () => {
  const kept = [];
  for (const name of await caches.keys()) {
    for (const request of await (await caches.open(name)).keys()) kept.push(name + ' ' + request.url.replace(location.origin, ''));
  }
  return kept.sort();
})()"""
SHOWN_STANDALONE = """(() => {
  const asked = window.matchMedia.bind(window);
  window.matchMedia = query => (query === '(display-mode: standalone)' ? { matches: true } : asked(query));
})()"""
WORKERS = "navigator.serviceWorker.getRegistrations().then(found => found.length)"


class PhoneSite:

    def __init__(self, folder):
        self.static = str(folder / "static")
        shutil.copytree(STATIC, self.static)
        self.port = 0
        self.gate = None
        self.slow_file = None
        self.service_worker = True
        self.backup_refusal = ""
        self.asked = []
        self.start()

    def app(self):
        app = FastAPI()

        @app.middleware("http")
        async def stand_in_front(request: Request, call_next):
            self.asked.append(request.url.path)
            if self.gate:
                return RedirectResponse(self.gate, status_code=302)
            if request.url.path == self.slow_file:
                await asyncio.sleep(SLOW_FILE_SECONDS)
            return await call_next(request)

        @app.get("/api/backup")
        def backup():
            if self.backup_refusal:
                return JSONResponse({"detail": self.backup_refusal}, status_code=507)
            return Response(b"zip", media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="all.zip"'})

        @app.api_route("/api/{rest:path}", methods=["GET", "POST"])
        def api(rest: str):
            return JSONResponse({"ok": True, "private": "a chat"})

        @app.get("/access")
        def access():
            return HTMLResponse("<!DOCTYPE html><title>access page</title>")

        security_headers.install(app, self.static)
        app.mount("/", static_files.compressed_static(self.static, service_worker=self.service_worker))
        return app

    def start(self):
        listener = socket.socket()
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", self.port))
        self.port = listener.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.server = uvicorn.Server(uvicorn.Config(self.app(), log_level="critical", timeout_graceful_shutdown=1))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [listener]}, daemon=True)
        self.thread.start()
        wait_for(lambda: self.server.started, "the test server")

    def stop(self):
        self.server.should_exit = True
        self.thread.join(20)

    def restart(self, service_worker=True):
        self.stop()
        self.service_worker = service_worker
        self.start()

    def build(self):
        return static_files.build_of(self.static)


@pytest.fixture(scope="module")
def running_browser(tmp_path_factory):
    running = Browser(tmp_path_factory.mktemp("profile"))
    yield running
    running.close()


@pytest.fixture
def site(tmp_path):
    running = PhoneSite(tmp_path)
    yield running
    running.stop()


class Phone:

    def __init__(self, site, browser):
        self.site, self.browser, self.run = site, browser, browser.run
        self.standalone = None

    def become(self, device, installed=False, width=390, height=844, top=47, bottom=34):
        on_phone = device is not COMPUTER
        self.browser.call("Emulation.setUserAgentOverride", **device)
        self.browser.call("Emulation.setTouchEmulationEnabled", enabled=on_phone)
        self.browser.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=on_phone)
        self.browser.call("Emulation.setSafeAreaInsetsOverride", insets={"top": top, "bottom": bottom})
        self.forget_standalone()
        if installed:
            self.browser.call("Page.enable")
            self.standalone = self.browser.call("Page.addScriptToEvaluateOnNewDocument", source=SHOWN_STANDALONE)["identifier"]

    def forget_standalone(self):
        if self.standalone:
            self.browser.call("Page.removeScriptToEvaluateOnNewDocument", identifier=self.standalone)
        self.standalone = None

    def open(self, path="/", ready="typeof els === 'object' && typeof loadPrompts === 'function'"):
        self.run("window.left = true; 0")
        self.browser.call("Page.navigate", url=self.site.url + path)
        wait_for(lambda: self.run(f"!window.left && document.readyState === 'complete' && ({ready})"), path)

    def cover_with_keyboard(self, height, keyboard):
        self.run(f"""(() => {{
          Object.defineProperty(visualViewport, 'height', {{ configurable: true, get: () => {height - keyboard} }});
          visualViewport.dispatchEvent(new Event('resize'));
        }})()""")

    def wait_for_toast(self, words):
        wait_for(lambda: words in self.run("toasts.textContent"), f"the message {words!r}")

    def open_with_worker(self):
        self.open()
        wait_for(lambda: self.run("!!navigator.serviceWorker.controller"), "the worker")
        self.open()
        wait_for(lambda: any(kept.endswith(f"/app.js?v={self.site.build()}") for kept in self.run(KEPT_ADDRESSES)), "the kept files")


@pytest.fixture
def phone(site, running_browser):
    device = Phone(site, running_browser)
    device.become(ANDROID)
    yield device
    device.forget_standalone()
    running_browser.call("Storage.clearDataForOrigin", origin=site.url, storageTypes="all")
    running_browser.call("Page.navigate", url="about:blank")


def test_the_worker_keeps_static_files_of_this_version_and_nothing_private(site, phone):
    phone.open_with_worker()
    build = site.build()
    phone.run(f"Promise.all(['/api/chat/sessions', '/api/attachments/a?v={build}', '/homeScreen.js'].map(a => fetch(a))).then(() => 0)")
    kept = phone.run(KEPT_ADDRESSES)
    assert f"starfire-{build} /offline.html?v={build}" in kept
    assert all(entry.startswith(f"starfire-{build} /") and entry.endswith(f"?v={build}") for entry in kept)
    assert not [entry for entry in kept if "/api/" in entry or "index.html" in entry or " /?" in entry]
    assert phone.run("performance.getEntriesByName(document.querySelector('script[src^=\"app.js\"]').src)[0].workerStart > 0")


def test_without_a_connection_the_offline_page_opens_and_try_again_leads_back(site, phone):
    phone.open_with_worker()
    site.stop()
    phone.open("/arty-cli.html", ready="document.title.startsWith('Offline')")
    assert phone.run("document.querySelector('.offline-retry').href") == site.url + "/arty-cli.html"
    assert phone.run("document.querySelector('.login-logo').naturalWidth") > 0
    site.start()
    phone.browser.click(".offline-retry")
    wait_for(lambda: phone.run("document.title.startsWith('Arty CLI')"), "the page after trying again")


def test_try_again_opens_a_server_that_always_needs_longer_than_the_wait(site, phone):
    worker = os.path.join(site.static, "sw.js")
    with open(worker, encoding="utf-8") as script:
        code = script.read()
    assert code.count("PAGE_WAIT_MILLISECONDS = 8000;") == 1
    with open(worker, "w", encoding="utf-8") as script:
        script.write(code.replace("PAGE_WAIT_MILLISECONDS = 8000;", "PAGE_WAIT_MILLISECONDS = 300;"))
    phone.open_with_worker()
    site.slow_file = "/"
    phone.open(ready="document.title.startsWith('Offline')")
    phone.run("window.left = true; 0")
    phone.browser.click(".offline-retry")
    wait_for(lambda: phone.run("!window.left && document.readyState === 'complete'"), "the page after trying again")
    assert phone.run("typeof els === 'object'")
    phone.browser.call("Page.reload")
    wait_for(lambda: phone.run("document.title.startsWith('Offline')"), "the offline page after a reload")


def test_a_new_version_opens_whole_at_the_next_opening_and_the_old_files_go(site, phone):
    phone.open_with_worker()
    old = site.build()
    for name in ("app.js", "workspace.js"):
        with open(os.path.join(site.static, name), "a", encoding="utf-8") as script:
            script.write(f"\nwindow.newParts = [...(window.newParts || []), '{name}'];\n")
    new = site.build()
    assert new != old
    phone.open()
    assert phone.run("newParts") == ["app.js", "workspace.js"]
    versions = phone.run("[...document.querySelectorAll('script[src]')].map(s => s.src.split('?v=')[1])")
    assert set(versions) == {new}
    wait_for(lambda: phone.run("caches.keys()") == [f"starfire-{new}"], "the old files to go")


def test_the_server_can_switch_a_worker_off(site, phone):
    phone.open_with_worker()
    site.restart(service_worker=False)
    phone.open()
    wait_for(lambda: phone.run(WORKERS) == 0 and phone.run("caches.keys()") == [], "the worker to leave")


def test_signing_out_leaves_only_what_the_login_page_and_the_offline_page_need(site, phone):
    phone.open_with_worker()
    phone.open("/login.html", ready="typeof safeNextPath === 'function'")

    def left_over():
        public = ("offline.html", "style.css", "fonts.css", "logo.svg", "login.js", "loginNext.js", "passkeyLogic.js",
                  "passkeyLogin.js", "homeScreen.js", "homeScreenLogic.js")
        return [entry for entry in phone.run(KEPT_ADDRESSES) if not entry.split("?")[0].endswith(public)]

    wait_for(lambda: not left_over(), "the kept files to go")


def test_after_signing_out_the_offline_page_still_opens_and_the_chat_page_files_are_gone(site, phone):
    phone.open_with_worker()
    phone.open("/login.html", ready="typeof safeNextPath === 'function'")
    wait_for(lambda: not [entry for entry in phone.run(KEPT_ADDRESSES) if "/app.js" in entry], "the chat page files to go")
    site.stop()
    phone.open("/", ready="document.title.startsWith('Offline')")
    assert phone.run("document.querySelector('.login-logo').naturalWidth") > 0
    assert phone.run("getComputedStyle(document.querySelector('.offline-retry')).display") == "grid"


def test_the_browser_never_takes_the_worker_from_its_own_cache(site, phone):
    phone.open_with_worker()
    assert phone.run("navigator.serviceWorker.getRegistration('/').then(found => found.updateViaCache)") == "none"


def test_a_computer_gets_no_worker_and_no_hint(site, phone):
    phone.become(COMPUTER, width=1280, height=800, top=0, bottom=0)
    phone.open()
    assert phone.run(WORKERS) == 0
    assert phone.run("[homeScreenHint.hidden, homeScreenCard.hidden]") == [True, True]


def test_the_hint_shows_once_on_an_iphone_and_the_settings_keep_the_steps(site, phone):
    phone.become(IPHONE)
    phone.open()
    assert phone.run("homeScreenHint.hidden") is False and "Share" in phone.run("homeScreenHint.textContent")
    phone.open()
    assert phone.run("[homeScreenHint.hidden, homeScreenCard.hidden]") == [True, False]
    phone.run("localStorage.removeItem('sf_home_screen_hint'); 0")
    phone.become(IPHONE, installed=True)
    phone.open()
    assert phone.run("[homeScreenHint.hidden, homeScreenCard.hidden]") == [True, True]


def test_chrome_on_android_asks_its_own_install_question_from_the_button(site, phone):
    phone.open()
    assert phone.run("""(() => {
      const offer = new Event('beforeinstallprompt', { cancelable: true });
      offer.prompt = async () => { window.asked = true; };
      dispatchEvent(offer);
      const shown = !homeScreenHint.hidden;
      document.querySelector('#homeScreenHint [data-home-screen-add]').click();
      return [offer.defaultPrevented, shown, window.asked, homeScreenHint.hidden];
    })()""") == [True, True, True, True]


def test_an_access_page_in_front_gets_a_button_that_opens_it(site, phone):
    phone.open_with_worker()
    site.gate = f"http://localhost:{site.port}/access"
    phone.run("fetch('/api/models').catch(() => 0)")
    wait_for(lambda: phone.run("!!document.querySelector('#accessBanner button')"), "the button")
    assert phone.run("offlineBanner.hidden") is True
    phone.run("window.left = true; document.querySelector('#accessBanner button').click()")
    wait_for(lambda: phone.run("!window.left && !window.els"), "the page to leave for the sign-in")


def test_a_server_that_is_down_is_not_taken_for_an_access_page(site, phone):
    phone.open()
    site.stop()
    phone.run("fetch('/api/models').catch(() => 0)")
    phone.run("new Promise(done => setTimeout(done, 500))")
    assert phone.run("document.getElementById('accessBanner')") is None
    site.start()


@pytest.mark.parametrize("width, height, top, bottom", SCREENS)
def test_nothing_is_under_the_notch_the_home_bar_or_the_keyboard(site, phone, width, height, top, bottom):
    phone.become(IPHONE, installed=True, width=width, height=height, top=top, bottom=bottom)
    phone.open()
    boxes = """(() => {
      const box = selector => document.querySelector(selector).getBoundingClientRect();
      return [box('#sidebarOpenBtn').top, box('#form').bottom, document.documentElement.scrollWidth, box('#msgInput').top];
    })()"""
    first, last, wide, _ = phone.run(boxes)
    assert first >= top and last <= height - bottom and wide <= width
    phone.run(f"""(() => {{
      Object.defineProperty(visualViewport, 'height', {{ configurable: true, get: () => {height - KEYBOARD_PX} }});
      visualViewport.dispatchEvent(new Event('resize'));
    }})()""")
    _, last, _, message_top = phone.run(boxes)
    assert last <= height - KEYBOARD_PX and message_top > top
    phone.run("openSettings('general'); 0")
    phone.run("Promise.all(document.getAnimations().map(moving => moving.finished.catch(() => 0))).then(() => 0)")
    assert phone.run("document.querySelector('.settings-modal').getBoundingClientRect().bottom") <= height - KEYBOARD_PX
    phone.run(f"""(() => {{
      Object.defineProperty(visualViewport, 'height', {{ configurable: true, get: () => {height} }});
      visualViewport.dispatchEvent(new Event('resize'));
      closeSettings();
    }})()""")
    assert phone.run("document.querySelector('.app').getBoundingClientRect().height") == height


@pytest.mark.parametrize("width, height", [(844, 390), (667, 375), (800, 360)])
def test_the_message_box_of_a_phone_on_its_side_stays_above_the_keyboard(site, phone, width, height):
    phone.become(IPHONE, installed=True, width=width, height=height, top=0, bottom=21)
    phone.open()
    phone.cover_with_keyboard(height, SIDEWAYS_KEYBOARD_PX)
    assert phone.run("document.getElementById('form').getBoundingClientRect().bottom") <= height - SIDEWAYS_KEYBOARD_PX


@pytest.mark.parametrize("shown, edge", [
    ("#controlsPanel", "#controlsPanel .controls-body"), ("#previewPanel", "#previewPanel"), ("#plusMenu", "#plusMenu"),
    ("#modelMenu", "#modelMenu"), ("#chatMenu", "#chatMenu"), ("#dialogModal", "#dialogModal"),
    ("#paletteOverlay", "#paletteOverlay"),
])
def test_panels_and_sheets_end_above_the_keyboard(site, phone, shown, edge):
    phone.become(IPHONE, installed=True)
    phone.open()
    phone.cover_with_keyboard(844, KEYBOARD_PX)
    phone.run("buildPreviewPanel(); 0")
    phone.run(f"document.querySelector('{shown}').hidden = false; 0")
    phone.run("Promise.all(document.getAnimations().map(moving => moving.finished.catch(() => 0))).then(() => 0)")
    top, bottom = phone.run(f"(() => {{ const box = document.querySelector('{edge}').getBoundingClientRect(); return [box.top, box.bottom]; }})()")
    assert top < bottom and abs(bottom - (844 - KEYBOARD_PX)) < 1


def test_typing_does_not_zoom_and_pulling_down_does_not_reload(site, phone):
    phone.become(IPHONE, installed=True)
    phone.open()
    too_small = """[...document.querySelectorAll('input:not([type=checkbox], [type=radio], [type=range], [type=file]), select, textarea')]
      .filter(field => parseFloat(getComputedStyle(field).fontSize) < 16).map(field => field.id)"""
    assert phone.run(too_small) == []
    assert phone.run("getComputedStyle(document.body).overscrollBehaviorY") == "none"
    assert phone.run("getComputedStyle(document.getElementById('sendBtn')).touchAction") == "manipulation"


def test_in_the_app_other_sites_open_outside_and_pictures_have_a_way_back(site, phone):
    phone.become(ANDROID, installed=True)
    phone.open()
    assert phone.run("""(() => {
      els.output.innerHTML = '<a id="far" href="https://news.example/">a</a><a id="near" href="/arty-cli.html">b</a>';
      addEventListener('click', event => event.preventDefault());
      return ['far', 'near'].map(id => { const link = document.getElementById(id); link.click(); return link.target; });
    })()""") == ["_blank", ""]
    phone.run("openPicture('/assets/icon-192.png', 'a picture')")
    assert phone.run("document.querySelector('.picture-view').open") is True
    phone.browser.click(".picture-view button")
    wait_for(lambda: phone.run("!document.querySelector('.picture-view')"), "the picture to close")


def test_downloads_in_the_iphone_app_go_through_the_share_sheet(site, phone):
    phone.become(IPHONE, installed=True)
    phone.open()
    phone.run("""window.shared = [];
      navigator.canShare = () => true;
      navigator.share = async ({ files }) => { shared.push([files[0].name, await files[0].text()]); }; 0""")
    phone.run("downloadText('chat.md', 'hello', 'text/plain')")
    phone.run("window.backup = downloadAddress('/api/backup'); 0")
    wait_for(lambda: phone.run("!dialogModal.hidden"), "the question")
    phone.run("dialogEls.ok.click(); window.backup")
    assert phone.run("shared") == [["chat.md", "hello"], ["all.zip", "zip"]]


def test_a_download_link_in_the_iphone_app_goes_through_the_share_sheet(site, phone):
    phone.become(IPHONE, installed=True)
    phone.open()
    phone.run("""window.shared = [];
      navigator.canShare = () => true;
      navigator.share = async ({ files }) => { shared.push([files[0].name, await files[0].text()]); };
      document.body.insertAdjacentHTML('beforeend',
        '<a id="named" href="/api/backup" download="mine.zip">a</a><a id="unnamed" href="/api/backup" download>b</a>'); 0""")
    for link, name in (("named", "mine.zip"), ("unnamed", "all.zip")):
        phone.run(f"shared.length = 0; document.getElementById('{link}').click()")
        wait_for(lambda: phone.run("!dialogModal.hidden"), "the question")
        phone.run("dialogEls.ok.click()")
        wait_for(lambda: phone.run("shared") == [[name, "zip"]], "the share sheet")


@pytest.mark.parametrize("problem, told", [("NotAllowedError", True), ("AbortError", False)])
def test_a_share_sheet_that_fails_says_so_and_a_closed_one_stays_quiet(site, phone, problem, told):
    phone.become(IPHONE, installed=True)
    phone.open()
    phone.run(f"""navigator.canShare = () => true;
      navigator.share = async () => {{ throw new DOMException('not now', '{problem}'); }}; 0""")
    phone.run("downloadText('chat.md', 'hello', 'text/plain')")
    assert ("Could not save chat.md: not now" in phone.run("toasts.textContent")) is told


def test_a_download_link_without_a_connection_says_so_in_the_iphone_app(site, phone):
    phone.become(IPHONE, installed=True)
    phone.open()
    phone.run("""document.body.insertAdjacentHTML('beforeend', '<a id="file" href="/api/backup" download>a</a>')""")
    site.stop()
    phone.run("document.getElementById('file').click()")
    phone.wait_for_toast("Could not download the file")
    site.start()


def test_a_refused_backup_says_why_in_the_iphone_app(site, phone):
    phone.become(IPHONE, installed=True)
    phone.open()
    site.backup_refusal = NO_ROOM
    phone.run("settingsEls.downloadBackupBtn.click()")
    phone.wait_for_toast(NO_ROOM)


@pytest.mark.parametrize("device, installed", [(COMPUTER, False), (ANDROID, True)])
def test_a_refused_backup_says_why_on_a_computer_and_on_android(site, phone, device, installed):
    phone.become(device, installed=installed)
    phone.open()
    site.backup_refusal = NO_ROOM
    phone.run("settingsEls.downloadBackupBtn.click()")
    wait_for(lambda: NO_ROOM in phone.run("document.body ? document.body.innerText : ''"), "the reason")


@pytest.mark.parametrize("missing", ["homeScreen.js", "homeScreenLogic.js"])
def test_messages_and_downloads_go_on_when_a_home_screen_script_did_not_load(site, phone, missing):
    os.remove(os.path.join(site.static, missing))
    phone.become(IPHONE)
    phone.open()
    phone.run("""window.sent = []; window.saved = [];
      send = text => { sent.push(text); };
      refuseOfflineModel = async () => false;
      HTMLAnchorElement.prototype.click = function () { saved.push(this.download); };
      prefs.autoSpeak = true;
      els.input.value = 'hello'; els.form.requestSubmit(); 0""")
    wait_for(lambda: phone.run("sent") == ["hello"], "the message to be sent")
    phone.run("downloadText('chat.md', 'hello', 'text/plain'); 0")
    assert phone.run("saved") == ["chat.md"]
    for button, address in (("downloadBackupBtn", "/api/backup"), ("exportAllChatsBtn", "/api/chat/sessions/export")):
        phone.run(f"document.getElementById('{button}').click()")
        wait_for(lambda: address in site.asked, address)


def test_a_refused_microphone_in_the_iphone_app_says_what_to_do_instead(site, phone):
    phone.become(IPHONE, installed=True)
    phone.open()
    phone.run("callActive = true; callRecognition.onerror({ error: 'service-not-allowed' })")
    assert "microphone on the keyboard" in phone.run("toasts.textContent") and phone.run("callOverlay.hidden") is True


def test_a_refused_microphone_while_dictating_says_what_to_do_instead(site, phone):
    phone.become(IPHONE, installed=True)
    phone.open()
    phone.run("""SpeechRecognitionCtor.prototype.start = function () {
        this.dispatchEvent(Object.assign(new Event('error'), { error: 'not-allowed' }));
      };
      els.micBtn.click(); 0""")
    assert "microphone on the keyboard" in phone.run("toasts.textContent")
    assert phone.run("els.micBtn.classList.contains('recording')") is False


@pytest.mark.parametrize("tap", ["els.input.value = 'hello'; els.form.requestSubmit()", "callBtn.click()"])
def test_sending_a_message_and_starting_a_call_open_the_sound(site, phone, tap):
    phone.become(IPHONE, installed=True)
    phone.open()
    assert phone.run(f"""(() => {{
      send = () => {{}};
      currentModel = () => ({{ id: 'm' }});
      prefs.autoSpeak = true;
      const before = !!audioOpenedByTap;
      {tap};
      return [before, !!audioOpenedByTap];
    }})()""") == [False, True]


def test_a_tap_opens_the_sound_on_an_iphone_for_answers_that_come_later(site, phone):
    phone.become(IPHONE, installed=True)
    phone.open()
    phone.run("""window.played = []; const NoSound = HTMLMediaElement.prototype;
      NoSound.play = async function () { played.push([this === audioOpenedByTap, this.src.slice(0, 5)]); this.onended && this.onended(); };
      const plainFetch = window.fetch;
      window.fetch = (address, init) => address === '/api/speak' ? Promise.resolve(new Response('sound')) : plainFetch(address, init);
      allowSpokenAnswers(); allowSpokenAnswers(); 0""")
    phone.run("(() => { const speaker = createServerSpeaker({ id: 'm' }); speaker.push('Hello there.'); return speaker.finish(); })()")
    assert phone.run("played") == [[True, "data:"], [True, "blob:"]]


def test_the_chat_starts_only_after_every_script_arrived_on_a_slow_connection(site, phone):
    site.slow_file = "/modelPicker.js"
    phone.open()
    wait_for(lambda: phone.run("els.dot.className !== 'dot'"), "the first model check")
    assert "is not defined" not in phone.run("document.body.innerText")


def test_the_browser_accepts_the_manifest(site, phone):
    phone.open()
    found = phone.browser.call("Page.getAppManifest")
    assert found["url"] == site.url + "/manifest.webmanifest" and found["errors"] == []
    assert json.loads(found["data"])["display"] == "standalone"
    assert phone.browser.call("Page.getInstallabilityErrors")["installabilityErrors"] == []
