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
    assert page.run("document.querySelector('.steps-line').textContent") == "Thought for 14s · 1 step didn't work"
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
    assert page.run("document.querySelector('.line-row .steps-line').textContent") == "Thought for 1s"
    assert page.run("document.querySelectorAll('.steps-line.running, .steps-seconds').length") == 0
    assert page.run("messages[1].stepList.steps.map(step => step.state)") == ["stopped"]


def test_the_number_of_tools_a_reply_used_is_still_saved_next_to_its_steps(running):
    page = running
    page.run(f"tell({{ tool_start: 'search_web' }}); tell({{ steps: {{ steps: {json.dumps([SEARCH])}, ms: 1 }} }}); tell({{ delta: 'Hi' }}); tell({{ done: true }}); finishReply(); reply")
    assert page.run("[saved[1].steps, saved[1].stepList.steps.length]") == [1, 1]


REASON = "the search site refuses searches from starfire"
REFUSED_SEARCH = {"id": 2, "kind": "search", "label": "Searching the web", "state": "failed", "start_ms": 5, "ms": 1200, "detail": "tall lighthouse"}
SHOWN_LINES = "[...document.querySelectorAll('#output > .line')].map(line => line.textContent)"


def tell_a_refused_search(page, *more):
    events = [{"steps": {"steps": [{**SEARCH, "id": 1, "kind": "thinking", "label": "Thinking", "pages": [], "detail": ""}], "ms": 1}},
              {"tool_start": "search_web"}, {"step": {**REFUSED_SEARCH, "state": "running", "ms": None}}, {"step": REFUSED_SEARCH},
              {"tool_result": {"name": "search_web", "result": "error: " + REASON}}, *more]
    page.run("".join(f"tell({json.dumps(event)});" for event in events) + "finishReply(); reply")


@pytest.mark.parametrize("width", [1280, 390])
def test_a_failed_tool_is_told_in_the_line_and_its_reason_in_the_summary_and_in_no_other_line(running, width):
    page = running
    page.call("Emulation.setDeviceMetricsOverride", width=width, height=844, deviceScaleFactor=1, mobile=width < 800)
    folder = {"folder_step": "Read a.txt (done)"}
    tell_a_refused_search(page, folder, {"delta": "I could not search."}, {"done": True})
    assert page.run(SHOWN_LINES) == []
    assert "calling" not in page.run("els.output.textContent")
    line = "document.querySelector('.line-row .steps-line')"
    assert page.run(f"{line}.textContent") == "Thought for 1s · 1 step didn't work"
    assert page.run(f"{line}.getBoundingClientRect().right <= innerWidth && document.documentElement.scrollWidth <= innerWidth")
    page.run(f"{line}.click()")
    shown = page.run("document.querySelector('.steps-list').textContent")
    assert "Searching the web didn't work" in shown and REASON in shown and "Read a.txt" in shown
    assert REASON not in page.run("JSON.stringify(saved)") and "a.txt" not in page.run("JSON.stringify(saved)")
    page.run("closeSteps(); 0")


def test_a_reply_that_ends_without_words_keeps_the_line_of_the_tools_it_ran(running):
    page = running
    tell_a_refused_search(page, {"error": "gone"})
    assert page.run("document.querySelector('#output > .steps-line').textContent") == "Thought for 1s · 1 step didn't work"
    assert page.run("document.querySelectorAll('.steps-line.running, .steps-seconds').length") == 0


def test_the_steps_are_there_again_after_a_reload_and_outside_text_stays_text(page):
    saved = {"ms": 14000, "steps": [SEARCH, FAILED]}
    page.run(f"messages = [{{ role: 'assistant', content: 'old' }}, {{ role: 'assistant', content: 'a', stepList: {json.dumps(saved)} }}]; rerenderAll()")
    assert page.run("document.querySelectorAll('.steps-line').length") == 1
    assert page.run("document.querySelector('.steps-line').textContent") == "Thought for 14s · 1 step didn't work"
    page.run("document.querySelector('.steps-line').click()")
    text = page.run("document.querySelector('.steps-list').textContent")
    assert "Searched <b>the</b> web" in text and "<img src=x" in text and "Reading a page didn't work" in text and "failed" not in text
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
    page.run(f"messages = [{{ role: 'assistant', content: 'a', stepList: {{ ms: 1, steps: {json.dumps([{**FAILED, "state": "stopped"}, {**FAILED, "id": 4}])} }} }}]; rerenderAll(); document.querySelector('.steps-line').click()")
    colours = """(() => { const of = (s, p) => getComputedStyle(document.querySelector(s))[p];
      return [of('.step-label', 'color'), of('.step-state', 'color'), of('.steps-modal', 'backgroundColor'), of('[data-state=failed] .step-label', 'color')]; })()"""
    dark = page.run(colours)
    page.run("document.documentElement.classList.toggle('light'); document.body.classList.toggle('light')")
    light = page.run(colours)
    page.run("document.documentElement.classList.toggle('light'); document.body.classList.toggle('light')")
    assert len({*dark}) == 4 and len({*light}) == 4 and dark != light


def test_only_a_step_that_did_not_work_is_red(page):
    page.run(f"messages = [{{ role: 'assistant', content: 'a', stepList: {json.dumps({'ms': 3000, 'steps': [{**FAILED, 'state': 'done'}]})} }}]; rerenderAll(); els.input.focus(); 0")
    page.press("Tab", 9)
    page.run("document.querySelector('.steps-line').focus(); 0")
    left, top = page.run("(({ x, y }) => [x + 9, y + 9])(document.querySelector('.steps-line').getBoundingClientRect())")
    page.call("Input.dispatchMouseEvent", type="mouseMoved", x=left, y=top)
    line, text = page.run("""(() => { const line = getComputedStyle(document.querySelector('.steps-line'));
      const plain = document.body.appendChild(document.createElement('i'));
      plain.style.cssText = 'background: var(--hover); color: var(--text)';
      const { color, backgroundColor } = getComputedStyle(plain);
      return [[line.outlineStyle, line.outlineColor, line.backgroundColor, line.color], ['solid', color, backgroundColor, color]]; })()""")
    assert page.run("document.querySelector('.steps-line').textContent") == "Thought for 3s"
    assert line == text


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


PHONE = {"width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True}
SAVED = {"ms": 12000, "steps": [SEARCH, FAILED]}
OPEN_SAVED = f"""messages = [{{ role: 'assistant', content: 'a', stepList: {json.dumps(SAVED)} }}]; rerenderAll();
  document.querySelector('.steps-line').focus(); document.querySelector('.steps-line').click(); 0"""
IS_CLOSED = "document.getElementById('stepsModal').hidden && document.activeElement.className === 'steps-line'"


@pytest.fixture
def phone(page):
    page.call("Page.bringToFront")
    page.call("Emulation.setDeviceMetricsOverride", **PHONE)
    page.call("Emulation.setTouchEmulationEnabled", enabled=True)
    page.run(OPEN_SAVED)
    wait_for(lambda: page.run("document.querySelector('.steps-modal').getAnimations().every(each => each.playState === 'finished')"), "the sheet to stand still")
    yield page
    page.call("Emulation.setTouchEmulationEnabled", enabled=False)


def swipe(page, selector, distance):
    x, y = page.run(f"(() => {{ const box = document.querySelector({json.dumps(selector)}).getBoundingClientRect(); return [box.x + 40, box.y + 10]; }})()")
    page.call("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": x, "y": y}])
    for part in range(1, 6):
        page.call("Input.dispatchTouchEvent", type="touchMove", touchPoints=[{"x": x, "y": y + distance * part / 5}])
    page.call("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])


def test_on_a_phone_the_summary_sits_at_the_bottom_and_a_swipe_down_takes_it_away(phone):
    box = phone.run("(() => { const box = document.querySelector('.steps-modal').getBoundingClientRect(); return [box.left, box.right, box.bottom]; })()")
    assert box == [0, 390, 844]
    swipe(phone, ".steps-modal .modal-header", 40)
    assert phone.run("document.getElementById('stepsModal').hidden") is False
    assert phone.run("document.querySelector('.steps-modal').style.transform") == ""
    swipe(phone, ".steps-list", 200)
    wait_for(lambda: phone.run(IS_CLOSED), "the sheet to go and the focus to come back")


def test_on_a_phone_the_mark_of_a_step_stands_beside_its_words(phone):
    apart = phone.run("""[...document.querySelectorAll('.step')].map(step => {
      const mark = getComputedStyle(step, '::before');
      const words = step.querySelector('.step-label').getBoundingClientRect();
      return Math.abs(step.getBoundingClientRect().top + parseFloat(mark.top) + parseFloat(mark.height) / 2 - (words.top + words.height / 2));
    })""")
    assert len(apart) == 2 and max(apart) < 2


def test_the_back_button_of_a_phone_closes_the_summary_and_leaves_the_chat_open(phone):
    entries = phone.run("history.length")
    phone.run("history.back(); 0")
    wait_for(lambda: phone.run(IS_CLOSED), "the sheet to go")
    phone.run("currentSessionId = 'c1'; document.querySelector('.steps-line').click(); onChatChanged(); 0")
    assert phone.run("history.state?.showsSteps") is True
    phone.press("Escape", ESCAPE)
    wait_for(lambda: phone.run("!history.state && location.hash === '#chat=c1'"), "the entry to be given back and the address to stay")
    assert phone.run("history.length") == entries
    assert phone.run(IS_CLOSED)


def touch(page, kind, *points):
    page.call("Input.dispatchTouchEvent", type=kind, touchPoints=[{"x": x, "y": y} for x, y in points])


STANDS_STILL = "document.querySelector('.steps-modal').style.transform === '' && !document.querySelector('.steps-modal').classList.contains('pulled')"


@pytest.mark.parametrize("ending", ["touchEnd", "touchCancel", "close"])
def test_a_swipe_on_a_step_that_is_drawn_again_still_belongs_to_the_sheet(phone, ending):
    x, y = phone.run("(() => { const box = document.querySelector('.step-label').getBoundingClientRect(); return [box.x + 20, box.y + 8]; })()")
    touch(phone, "touchStart", (x, y))
    touch(phone, "touchMove", (x, y + 20))
    touch(phone, "touchMove", (x, y + 40))
    assert phone.run("document.querySelector('.steps-modal').style.transform") == "translateY(40px)"
    phone.run("stepsPanel.drawn = []; redrawOpenSteps(); 0")
    if ending == "close":
        phone.press("Escape", ESCAPE)
        assert phone.run(STANDS_STILL) is True
        touch(phone, "touchMove", (x, y + 60))
        touch(phone, "touchEnd")
    else:
        touch(phone, ending)
        assert phone.run("document.getElementById('stepsModal').hidden") is False
    assert phone.run(STANDS_STILL) is True


def test_a_second_finger_ends_a_swipe_and_two_fingers_do_not_pull_the_sheet(phone):
    x, y = phone.run("(() => { const box = document.querySelector('.steps-modal .modal-header').getBoundingClientRect(); return [box.x + 40, box.y + 10]; })()")
    touch(phone, "touchStart", (x, y))
    touch(phone, "touchMove", (x, y + 40))
    assert phone.run(STANDS_STILL) is False
    touch(phone, "touchStart", (x, y + 40), (x + 90, y + 40))
    assert phone.run(STANDS_STILL) is True
    touch(phone, "touchMove", (x, y + 90), (x + 90, y + 90))
    assert phone.run(STANDS_STILL) is True
    touch(phone, "touchEnd")
    assert phone.run("document.getElementById('stepsModal').hidden") is False


def test_a_finger_that_went_up_first_does_not_pull_the_sheet_down(phone):
    x, y = phone.run("(() => { const box = document.querySelector('.steps-modal .modal-header').getBoundingClientRect(); return [box.x + 40, box.y + 10]; })()")
    touch(phone, "touchStart", (x, y))
    touch(phone, "touchMove", (x, y - 30))
    touch(phone, "touchMove", (x, y + 120))
    assert phone.run(STANDS_STILL) is True
    touch(phone, "touchEnd")
    assert phone.run("document.getElementById('stepsModal').hidden") is False


def test_forward_after_the_summary_was_closed_leaves_no_dead_press_of_back(phone):
    phone.press("Escape", ESCAPE)
    wait_for(lambda: phone.run("!history.state"), "the entry to be given back")
    phone.run("window.pops = 0; addEventListener('popstate', () => { pops += 1; }); history.forward(); 0")
    wait_for(lambda: phone.run("pops > 1 && !history.state"), "the empty entry to be left again")
    phone.run("new Promise(done => setTimeout(done, 300))")
    assert phone.run("[pops, location.pathname, document.getElementById('stepsModal').hidden]") == [2, "/", True]
    phone.run("document.querySelector('.steps-line').click(); 0")
    assert phone.run("[history.state?.showsSteps, document.getElementById('stepsModal').hidden]") == [True, False]


def test_a_swipe_down_in_a_scrolled_summary_scrolls_and_does_not_close_it(phone):
    steps = [{**FAILED, "id": at, "label": f"Step {at}"} for at in range(40)]
    phone.run(f"stepsPanel.line.steps = () => usableSteps({{ steps: {json.dumps(steps)} }}).steps; redrawOpenSteps(); document.querySelector('.steps-modal .modal-body').scrollTop = 600; 0")
    swipe(phone, ".steps-modal .modal-body", 200)
    assert phone.run("document.getElementById('stepsModal').hidden") is False
    assert phone.run(STANDS_STILL) is True


CHAT_AFTER_A_RELOAD = f"""(() => {{
  window.pops = 0;
  addEventListener('popstate', () => {{ pops += 1; }});
  const real = window.fetch;
  const chat = {{ id: 'c1', title: 'kept', messages: [{{ role: 'assistant', content: 'kept answer', stepList: {json.dumps(SAVED)} }}] }};
  const answers = {{ '/api/auth/me': {{ id: 'u1', role: 'user' }}, '/api/chat/sessions/c1': chat }};
  window.fetch = async (url, options) => (answers[url] ? new Response(JSON.stringify(answers[url])) : real(url, options));
}})()"""


def test_a_reload_with_the_summary_open_leaves_no_dead_press_of_back(phone):
    phone.call("Page.enable")
    counter = phone.call("Page.addScriptToEvaluateOnNewDocument", source=CHAT_AFTER_A_RELOAD)["identifier"]
    try:
        phone.run("closeSteps(); 0")
        wait_for(lambda: phone.run("!history.state"), "the entry to be given back")
        phone.run("history.replaceState(null, '', '/#chat=c1'); localStorage.setItem('sf_user', 'u1'); document.querySelector('.steps-line').click(); window.old = true; 0")
        entries = phone.run("history.length")
        phone.call("Page.reload")
        wait_for(lambda: phone.run("!window.old && document.readyState === 'complete' && !history.state && document.querySelector('.steps-line') && pops > 0"), "the chat and the entry to be given back after the reload")
        phone.run("new Promise(done => setTimeout(done, 300))")
        assert phone.run("[pops, location.pathname + location.hash, history.length, currentSessionId]") == [1, "/#chat=c1", entries, "c1"]
        assert "kept answer" in phone.run("els.output.textContent")
        phone.run("document.querySelector('.steps-line').click(); closeSteps(); 0")
        wait_for(lambda: phone.run("pops === 2 && !history.state && location.hash === '#chat=c1'"), "the next Summary to give its entry back too")
    finally:
        phone.call("Page.removeScriptToEvaluateOnNewDocument", identifier=counter)
        phone.run("localStorage.clear(); 0")


def test_a_shorter_list_leaves_no_old_step_and_a_new_opening_unfolds_all_pages(page):
    page.run(OPEN_SAVED)
    page.run("document.querySelector('.step-fold').click(); closeSteps(); document.querySelector('.steps-line').click(); 0")
    assert page.run("document.querySelector('.step-fold').getAttribute('aria-expanded')") == "true"
    page.run("stepsPanel.line.steps = () => usableSteps({ steps: [{ id: 9, label: 'Only one' }] }).steps; redrawOpenSteps(); 0")
    assert page.run("[...document.querySelectorAll('.step-label')].map(label => label.textContent)") == ["Only one"]


def test_the_page_of_a_shared_session_fits_a_small_phone_with_large_text(site, browser):
    browser.call("Emulation.setDeviceMetricsOverride", width=320, height=640, deviceScaleFactor=1, mobile=True)
    browser.call("Page.navigate", url=site.url + "/arty-cli.html?session=0123456789abcdef")
    wait_for(lambda: browser.run("document.readyState === 'complete' && !!document.querySelector('.arty-cli-state')"), "the session")
    browser.run("document.documentElement.style.fontSize = '200%'; 0")
    page_width, buttons, box_width = browser.run("""(() => {
      const buttons = [...document.querySelectorAll('.arty-cli-composer button')];
      buttons.forEach(button => { button.hidden = false; });
      return [document.documentElement.scrollWidth, buttons.filter(button => button.checkVisibility()).length,
        document.querySelector('.arty-cli-composer textarea').getBoundingClientRect().width];
    })()""")
    assert page_width <= 320 and buttons == 2
    assert box_width > 150


def test_the_pages_of_a_search_fold_and_stay_folded_when_a_step_comes_in(running):
    page = running
    page.run(f"tell({{ step: {json.dumps(SEARCH)}, ms: 1300 }}); document.querySelector('.steps-line').click(); 0")
    wait_for(lambda: page.run("document.querySelectorAll('.step-card').length") == 1, "the page found")
    state = "[document.querySelector('.step-fold').getAttribute('aria-expanded'), document.querySelector('.step-pages').checkVisibility()]"
    assert page.run(state) == ["true", True]
    page.run("document.querySelector('.step-fold').focus(); document.querySelector('.step-fold').click(); 0")
    assert page.run(state) == ["false", False]
    page.run(f"tell({{ step: {json.dumps({**SEARCH, 'ms': 2600})}, ms: 2700 }}); 0")
    wait_for(lambda: page.run("document.querySelector('.step-facts').textContent") == "1 result · 3s", "the step to change")
    assert page.run(state) == ["false", False]
    assert page.run("document.activeElement.className") == "step-head step-fold"
    page.run("closeSteps(); finishReply(); reply")


def test_a_compared_reply_shows_its_steps_and_the_keyboard_stays_in_the_summary(page):
    frames = [{"step": SEARCH, "ms": 6}, {"delta": "Hi"}, {"steps": SAVED}, {"done": True}]
    page.run("""(() => {
      window.fetch = async (url, options) => { window.asked = JSON.parse(options.body);
        return new Response(%s.map(frame => `data: ${JSON.stringify(frame)}\\n\\n`).join('')); };
      openCompare();
      const select = document.querySelector('.compare-model-select');
      select.replaceChildren(new Option('tiny', 'tiny', true, true));
      select.selectedOptions[0].dataset.endpointId = 'e1';
      runCompareColumn(document.querySelector('.compare-column'), 'hello');
      return 0;
    })()""" % json.dumps(frames))
    wait_for(lambda: page.run("document.querySelector('.compare-column > .steps-line')?.textContent") == "Thought for 12s · 1 step didn't work", "the line of the compared reply")
    assert page.run("asked.show_steps") is True
    page.run("document.querySelector('.compare-column > .steps-line').click(); 0")
    for _ in range(5):
        page.press("Tab", 9)
        assert page.run("document.getElementById('stepsModal').contains(document.activeElement)") is True
    page.press("Escape", ESCAPE)
    assert page.run("[document.getElementById('stepsModal').hidden, compareEls.modal.hidden, document.activeElement.className]") == [True, False, "steps-line"]


def test_the_steps_of_a_thread_open_in_the_summary_and_follow_it(page):
    page.run("""(() => {
      window.thread = { id: 't1', kind: 'reply', title: 'work', status: 'running', started: new Date().toISOString(), finished: '', approvals: [],
        steps: [{ tool: 'run_shell', state: 'running' }], delivered: [], answer: '', question: '', note: '', chat_id: 'c1', asked_title: '' };
      window.fetch = async url => new Response(JSON.stringify(url === '/api/threads' ? { threads: [thread] } : { sessions: [] }));
      openThreads();
      return 0;
    })()""")
    wait_for(lambda: page.run("!!document.querySelector('.thread-card .steps-line')"), "the line of the thread")
    page.run("document.querySelector('.thread-card .steps-line').click(); 0")
    labels = "[...document.querySelectorAll('.step-label')].map(label => label.textContent)"
    assert page.run(labels) == ["Run shell"]
    page.run("thread = { ...thread, steps: [{ tool: 'run_shell', state: 'done' }, { tool: 'read_file', state: 'running' }] }; 0")
    wait_for(lambda: page.run(labels) == ["Run shell", "Read file"], "the next step of the thread")
    page.press("Escape", ESCAPE)
    assert page.run("[document.getElementById('stepsModal').hidden, $('threadsModal').hidden]") == [True, False]
    assert page.run("document.activeElement === document.querySelector('.thread-card .steps-line')") is True
