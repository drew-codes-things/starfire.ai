import http.server
import json
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_preview_browser
from test_preview_browser import load_chat, wait_for

pytestmark = test_preview_browser.pytestmark
site = test_preview_browser.site
browser = test_preview_browser.browser
ESCAPE = 27
SEARCH = {"id": 2, "kind": "search", "label": "Searched <b>the</b> web", "state": "done", "start_ms": 5, "ms": 1200,
          "detail": "<img src=x onerror=window.hacked=1>", "results": 1,
          "pages": [{"site": "fake.example", "title": "<i>All</i>", "url": "https://sea.example/list"},
                    {"site": "x", "title": "bad", "url": "javascript:window.hacked=1"}]}
FAILED = {"id": 3, "kind": "read", "label": "Reading a page", "state": "failed", "start_ms": 9, "ms": 100}
START_REPLY = """
  window.pageMs = 0;
  performance.now = () => pageMs;
  window.sent = null;
  messages = [{ role: 'user', content: 'q' }];
  rerenderAll();
  persistSession = async () => { window.saved = JSON.parse(JSON.stringify(messages)); };
  window.reply = streamReply({
    turn: { stopped: false, setReplyId() {}, signal: null }, model: { id: 'm', endpoint_id: 'e', provider: '' }, aiIdx: 1,
    startsNewChat: false, giveBack() {},
    open: async () => new Response(new ReadableStream({ start(controller) {
      window.tell = event => controller.enqueue(new TextEncoder().encode('data: ' + JSON.stringify(event) + '\\n\\n'));
      window.finishReply = () => controller.close();
    } })),
  });
  0
"""


class ArtyBoxStandIn:
    PAGE = """<!DOCTYPE html><script>
      addEventListener('message', event => {
        fetch('/heard', { method: 'POST', body: JSON.stringify({ origin: event.origin, data: event.data, hash: location.hash }) })
          .then(() => event.source.postMessage({ type: 'artybox.continue.taken', version: 1 }, event.origin));
      });
      opener.postMessage({ type: 'artybox.continue.ready', version: 1 }, '*');
    </script>"""

    def __init__(self):
        self.heard = heard = []

        class Handler(http.server.BaseHTTPRequestHandler):

            def answer(self, body):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.answer(ArtyBoxStandIn.PAGE.encode())

            def do_POST(self):
                heard.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.answer(b"")

            def log_message(self, *args):
                return None

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def page(site, browser):
    return load_chat(site, browser)


@pytest.fixture
def running(page):
    page.run(START_REPLY)
    wait_for(lambda: page.run("!!window.tell && !!document.querySelector('.steps-line')"), "the line of the running reply")
    return page


def expanded(page):
    return page.run("document.querySelector('.steps-line').getAttribute('aria-expanded')")


def test_the_line_runs_opens_a_dialog_and_stays_on_the_finished_reply(running):
    page = running
    assert page.run("document.querySelector('.steps-line').tagName") == "BUTTON"
    assert page.run("document.querySelector('.steps-words').textContent") == "Thinking..."
    assert page.run("document.querySelector('.steps-seconds').getAttribute('aria-hidden')") == "true"
    assert page.run("document.querySelector('.steps-line').closest('[aria-live], [role=status]')") is None
    page.run("pageMs = 1000; 0")
    wait_for(lambda: page.run("document.querySelector('.steps-seconds').textContent") == "1s", "the seconds to run")
    page.click(".steps-line")
    wait_for(lambda: not page.run("document.getElementById('stepsModal').hidden"), "the panel")
    assert expanded(page) == "true"
    assert page.run("document.querySelector('.steps-modal').getAttribute('role')") == "dialog"
    assert page.run("document.getElementById(document.querySelector('.steps-modal').getAttribute('aria-labelledby')).textContent") == "Summary"
    assert page.run("document.getElementById('stepsModal').contains(document.activeElement)") is True
    page.run(f"tell({{ step: {json.dumps(SEARCH)}, ms: 1300 }}); 0")
    wait_for(lambda: page.run("document.querySelectorAll('.step').length") == 1, "the step to come in while it is open")
    page.run(f"tell({{ step: {json.dumps(FAILED)}, ms: 1400 }}); tell({{ delta: 'Hello' }}); 0")
    wait_for(lambda: page.run("!!document.querySelector('.line-row .steps-line')"), "the line to move above the reply")
    assert page.run("document.querySelector('.line-row .steps-line').nextElementSibling.className").startswith("line ai")
    page.press("Escape", ESCAPE)
    assert page.run("document.getElementById('stepsModal').hidden") is True
    assert expanded(page) == "false"
    assert page.run("document.activeElement.className").startswith("steps-line")
    page.run(f"tell({{ steps: {{ steps: {json.dumps([SEARCH, FAILED])}, ms: 14100 }} }}); tell({{ done: true }}); finishReply(); reply")
    assert page.run("document.querySelector('.steps-line').textContent") == "Worked for 14s"
    assert page.run("saved[1].stepList.steps.length") == 2


def test_the_line_names_the_step_that_runs_and_changes_only_with_the_step(running):
    page = running
    words = "document.querySelector('.steps-words').textContent"
    page.run("""window.wordChanges = 0;
      new MutationObserver(seen => { wordChanges += seen.length; })
        .observe(document.querySelector('.steps-words'), { childList: true, characterData: true, subtree: true }); 0""")
    searching = {**SEARCH, "label": "Searching <b>the</b> web", "state": "running", "ms": None}
    page.run(f"tell({{ step: {json.dumps(searching)}, ms: 6 }}); 0")
    wait_for(lambda: page.run(words) == "Searching <b>the</b> web", "the running step in the line")
    page.run(f"tell({{ step: {json.dumps({**searching, 'results': 1})}, ms: 7 }}); 0")
    page.run("pageMs = 3000; 0")
    wait_for(lambda: page.run("document.querySelector('.steps-seconds').textContent") == "3s", "the seconds to go on")
    page.run(f"tell({{ step: {json.dumps(SEARCH)}, ms: 1300 }}); 0")
    writing = {"id": 4, "kind": "writing", "label": "Writing the reply", "state": "running", "start_ms": 1300, "ms": None}
    page.run(f"tell({{ step: {json.dumps(writing)}, ms: 1301 }}); 0")
    wait_for(lambda: page.run(words) == "Writing the reply", "the next step in the line")
    assert page.run("wordChanges") == 2
    page.run("finishReply(); reply")


@pytest.mark.parametrize("ending", [{"error": "gone"}, {"stopped": True}])
def test_a_reply_that_breaks_off_or_is_stopped_keeps_its_steps(running, ending):
    page = running
    searching = {**SEARCH, "state": "running", "ms": None}
    page.run(f"tell({{ step: {json.dumps(searching)}, ms: 6 }}); tell({{ delta: 'Half' }}); tell({json.dumps(ending)}); finishReply(); reply")
    assert page.run("document.querySelector('.line-row .steps-line').textContent") == "Worked for 1s"
    assert page.run("document.querySelectorAll('.steps-line.running, .steps-seconds').length") == 0
    assert page.run("messages[1].stepList.steps.map(step => step.state)") == ["stopped"]


def test_the_number_of_tools_a_reply_used_is_still_saved_next_to_its_steps(running):
    page = running
    page.run(f"tell({{ tool_start: 'search_web' }}); tell({{ steps: {{ steps: {json.dumps([SEARCH])}, ms: 1 }} }}); tell({{ delta: 'Hi' }}); tell({{ done: true }}); finishReply(); reply")
    assert page.run("[saved[1].steps, saved[1].stepList.steps.length]") == [1, 1]


def test_the_steps_are_there_again_after_a_reload_and_outside_text_stays_text(page):
    saved = {"ms": 14000, "steps": [SEARCH, FAILED]}
    page.run(f"messages = [{{ role: 'assistant', content: 'old' }}, {{ role: 'assistant', content: 'a', stepList: {json.dumps(saved)} }}]; rerenderAll()")
    assert page.run("document.querySelectorAll('.steps-line').length") == 1
    page.run("document.querySelector('.steps-line').click()")
    text = page.run("document.querySelector('.steps-list').textContent")
    assert "Searched <b>the</b> web" in text and "<img src=x" in text and "failed" in text
    assert page.run("document.querySelectorAll('.steps-list img, .steps-list b, .steps-list i').length") == 0
    links = page.run("[...document.querySelectorAll('.steps-list a')].map(a => [a.href, a.rel, a.target])")
    assert links == [["https://sea.example/list", "noopener noreferrer", "_blank"]]
    assert page.run("document.querySelector('.step-site').textContent") == "sea.example"
    page.run("rerenderAll(); closeSteps()")
    assert page.run("document.activeElement.className") == "steps-line"
    assert page.run("typeof window.hacked") == "undefined"


def test_the_panel_fits_a_small_screen_and_the_line_keeps_still_when_motion_is_reduced(running):
    page = running
    page.call("Emulation.setDeviceMetricsOverride", width=360, height=640, deviceScaleFactor=1, mobile=True)
    page.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
    try:
        assert page.run("getComputedStyle(document.querySelector('.steps-words')).animationName") == "none"
        assert page.run("document.querySelector('.steps-line').getBoundingClientRect().height") >= 44
        page.run(f"tell({{ step: {json.dumps({**SEARCH, 'detail': 'w' * 200})}, ms: 1 }}); document.querySelector('.steps-line').click()")
        wait_for(lambda: page.run("document.querySelectorAll('.step').length") == 1, "the step")
        assert page.run("document.querySelector('.steps-modal').scrollWidth <= innerWidth && document.documentElement.scrollWidth <= innerWidth")
    finally:
        page.call("Emulation.setEmulatedMedia", features=[])
        page.run("closeSteps(); finishReply(); reply")


def test_a_long_step_stays_on_one_line_next_to_the_seconds_on_a_phone(running):
    page = running
    page.call("Emulation.setDeviceMetricsOverride", width=360, height=640, deviceScaleFactor=1, mobile=True)
    long_step = {**SEARCH, "label": "Searching " * 12, "state": "running", "ms": None}
    page.run(f"tell({{ step: {json.dumps(long_step)}, ms: 6 }}); 0")
    wait_for(lambda: page.run("document.querySelector('.steps-words').textContent").startswith("Searching"), "the step")
    line, seconds = page.run("""['.steps-line', '.steps-seconds'].map(name => {
      const box = document.querySelector(name).getBoundingClientRect(); return { height: box.height, right: box.right }; })""")
    assert line["height"] == 44
    assert seconds["right"] <= line["right"] <= 360
    page.run("finishReply(); reply")


HOSTILE_LABELS = ["<img src=x onerror=window.hacked=1><script>window.hacked=1</script>", "Searching " * 500, "w" * 5000, "\u200b\u2060\u2800",
                  "\u202eSearching \u2067the web\u200f " * 20, "\u05d7\u05d9\u05e4\u05d5\u05e9 " * 60, "a" + "\u0301" * 100]


@pytest.mark.parametrize("label", HOSTILE_LABELS)
def test_a_hostile_label_of_arty_stays_one_line_of_text_on_a_small_phone(page, label):
    page.call("Emulation.setDeviceMetricsOverride", width=320, height=640, deviceScaleFactor=1, mobile=True)
    page.run(START_REPLY.replace("provider: ''", "provider: '', is_arty: true"))
    wait_for(lambda: page.run("!!window.tell && !!document.querySelector('.steps-line')"), "the line of the running reply")
    page.run(f"pageMs = 754000; tell({{ step: {json.dumps({**SEARCH, 'label': label, 'state': 'running', 'ms': None})}, ms: 6 }}); 0")
    wait_for(lambda: page.run("document.querySelector('.steps-words').textContent") != "Thinking...", "the step")
    wait_for(lambda: page.run("document.querySelector('.steps-seconds').textContent") == "12m 34s", "the seconds")
    line, words, seconds = page.run("""['.steps-line', '.steps-words', '.steps-seconds'].map(name => {
      const box = document.querySelector(name).getBoundingClientRect(); return { height: box.height, left: box.left, right: box.right }; })""")
    assert line["height"] == 44
    assert 0 < words["right"] - words["left"] and words["right"] <= seconds["left"] < seconds["right"] <= line["right"] <= 320
    assert page.run("document.documentElement.scrollWidth") <= 320
    assert page.run("document.querySelectorAll('.steps-line img, .steps-line script').length") == 0
    assert page.run("typeof window.hacked") == "undefined"
    page.run("finishReply(); reply")


def test_a_new_chat_takes_the_line_of_arty_away_and_stops_its_clock(page):
    page.run("""window.clocks = new Set();
      const startClock = window.setInterval, stopClock = window.clearInterval;
      window.setInterval = (run, ms) => { const clock = startClock(run, ms); clocks.add(clock); return clock; };
      window.clearInterval = clock => { clocks.delete(clock); stopClock(clock); }; 0""")
    page.run(START_REPLY.replace("provider: ''", "provider: '', is_arty: true"))
    wait_for(lambda: page.run("clocks.size") == 1, "the clock of the line")
    page.run("clearChat(); 0")
    wait_for(lambda: page.run("clocks.size") == 0, "the clock to stop")
    page.run("finishReply(); reply")


def test_the_words_can_be_read_in_both_themes(page):
    page.run(f"messages = [{{ role: 'assistant', content: 'a', stepList: {{ ms: 1, steps: [{json.dumps(FAILED)}] }} }}]; rerenderAll(); document.querySelector('.steps-line').click()")
    colours = """(() => { const of = (s, p) => getComputedStyle(document.querySelector(s))[p];
      return [of('.step-label', 'color'), of('.step-state', 'color'), of('.steps-modal', 'backgroundColor')]; })()"""
    dark = page.run(colours)
    page.run("document.documentElement.classList.toggle('light'); document.body.classList.toggle('light')")
    light = page.run(colours)
    page.run("document.documentElement.classList.toggle('light'); document.body.classList.toggle('light')")
    assert len({*dark}) == 3 and len({*light}) == 3 and dark != light


def test_a_click_hands_only_this_chat_to_artybox_in_a_new_tab(page, site):
    artybox = ArtyBoxStandIn()
    steps = {"ms": 1, "steps": [SEARCH]}
    page.run(f"messages = [{{ role: 'user', content: 'hidden file text', display: 'hello' }}, {{ role: 'assistant', content: 'hi' + CUT_OFF_NOTE, stepList: {json.dumps(steps)} }}]; rerenderAll()")
    assert page.run("[...document.querySelectorAll('[data-artybox-continue]')].every(button => button.hidden)") is True
    page.run(f"showArtyBoxAddress({json.dumps(artybox.address)}); $('exportMenu').hidden = false; 0")
    assert artybox.heard == []
    page.click("#exportMenu [data-artybox-continue]")
    wait_for(lambda: artybox.heard, "the chat in ArtyBox")
    wait_for(lambda: "ArtyBox took this chat." in page.run("document.getElementById('toasts').textContent"), "the page to say so")
    assert artybox.heard == [{"origin": site.url, "hash": "#continue", "data": {
        "type": "artybox.continue.offer", "version": 1, "title": "hello",
        "messages": [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}]}}]
