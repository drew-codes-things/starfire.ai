import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_preview_browser
from test_preview_browser import load_chat, wait_for

pytestmark = test_preview_browser.pytestmark
site = test_preview_browser.site
browser = test_preview_browser.browser
TAB, SHIFT = 9, 8
TOUCH_PX = 44
TOP_INSET, BOTTOM_INSET = 47, 34
GAP_PX = 8
PHONE_WIDTHS = [320, 360, 390, 430]
TITLES = ["Explain a concept", "Write some code", "Summarise text", "Plan something"]
NEW_CHAT = """
  models = [{ id: 'llama3', endpoint_id: 'e', provider: 'openai' }];
  els.modelList.replaceChildren(...models.map(modelOption));
  els.input.disabled = els.sendBtn.disabled = false;
  messages = [];
  rerenderAll();
  0
"""
SHAPE = """(() => {
  const box = node => node.getBoundingClientRect();
  const row = $('suggestions'), buttons = [...row.children];
  return {
    shown: getComputedStyle(row).display !== 'none',
    rowTop: box(row).top, rowBottom: box(row).bottom, rowLeft: box(row).left, rowRight: box(row).right,
    tops: buttons.map(b => box(b).top), heights: buttons.map(b => box(b).height),
    subs: buttons.map(b => box(b.querySelector('.suggestion-sub')).width),
    titlesCut: buttons.filter(b => b.scrollWidth > b.clientWidth).length,
    more: row.scrollWidth - row.clientWidth, scrollbar: row.offsetHeight - row.clientHeight,
    fade: getComputedStyle(row).maskImage,
    formTop: box(els.form).top, formBottom: box(els.form).bottom,
    wrapTop: box(document.querySelector('.composer-wrap')).top,
    before: !!(row.compareDocumentPosition(els.form) & Node.DOCUMENT_POSITION_FOLLOWING),
    width: innerWidth, height: innerHeight,
    pageWidth: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth,
      document.querySelector('.main').scrollWidth, document.querySelector('.composer-wrap').scrollWidth),
  };
})()"""
FOCUSED = """(() => {
  const at = document.activeElement, row = $('suggestions');
  const box = at.getBoundingClientRect(), around = row.getBoundingClientRect(), style = getComputedStyle(at);
  const reach = parseFloat(style.outlineOffset) + parseFloat(style.outlineWidth);
  const fade = side => parseFloat(getComputedStyle(row).getPropertyValue('--fade-' + side)) || 0;
  return {
    name: at.id || (at.querySelector('.suggestion-title') || {}).textContent || at.tagName,
    ring: style.outlineStyle, inside: box.left - reach >= around.left && box.right + reach <= around.right
      && box.top - reach >= around.top && box.bottom + reach <= around.bottom,
    clearOfFade: box.left >= around.left + fade('left') - 1 && box.right <= around.right - fade('right') + 1,
  };
})()"""


def settle(page):
    page.run("new Promise(done => setTimeout(done, 150))")


def show(page, **look):
    arrange_screen(page, **look)
    settle(page)


def arrange_screen(page, width=390, height=844, phone=True, theme="dark", text="100%", keyboard=0, top=TOP_INSET):
    page.call("Emulation.setTouchEmulationEnabled", enabled=phone)
    page.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=phone)
    page.call("Emulation.setSafeAreaInsetsOverride", insets={"top": top, "bottom": BOTTOM_INSET} if phone and top else {})
    page.run(f"document.documentElement.classList.toggle('light', {str(theme == 'light').lower()});"
             f"document.documentElement.style.fontSize = '{text}'; 0")
    if keyboard:
        page.run(f"Object.defineProperty(visualViewport, 'height', {{ configurable: true, get: () => {height - keyboard} }});"
                 "fitAboveKeyboard(); 0")


@pytest.fixture
def page(site, browser):
    page = load_chat(site, browser)
    page.run(NEW_CHAT)
    yield page
    page.call("Emulation.setTouchEmulationEnabled", enabled=False)
    page.call("Emulation.setSafeAreaInsetsOverride", insets={})
    page.call("Emulation.setEmulatedMedia", features=[])


def assert_one_row_above_the_box(shape):
    assert shape["shown"] and shape["before"]
    assert len(set(shape["tops"])) == 1
    assert shape["rowBottom"] <= shape["formTop"]
    assert min(shape["heights"]) >= TOUCH_PX
    assert max(shape["subs"]) <= 1
    assert shape["titlesCut"] == 0
    assert shape["scrollbar"] == 0
    assert shape["pageWidth"] <= shape["width"]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("text", ["100%", "200%"])
@pytest.mark.parametrize("width", PHONE_WIDTHS)
def test_a_phone_shows_one_swipeable_row_above_the_box_at_the_bottom(page, width, text, theme):
    show(page, width=width, text=text, theme=theme)
    shape = page.run(SHAPE)
    assert shape["width"] == width
    assert_one_row_above_the_box(shape)
    assert shape["more"] > 0
    assert "gradient" in shape["fade"]
    assert shape["height"] - shape["formBottom"] == pytest.approx(BOTTOM_INSET + GAP_PX, abs=1)


@pytest.mark.parametrize("text", ["100%", "200%"])
@pytest.mark.parametrize("width", PHONE_WIDTHS)
def test_the_row_and_box_stay_above_an_open_keyboard(page, width, text):
    keyboard = 336
    show(page, width=width, text=text, keyboard=keyboard)
    shape = page.run(SHAPE)
    assert_one_row_above_the_box(shape)
    assert shape["formBottom"] == pytest.approx(shape["height"] - keyboard - GAP_PX, abs=1)


def test_a_computer_keeps_the_boxes_with_both_lines_under_the_message_box(page):
    show(page, width=1280, height=800, phone=False)
    shape = page.run(SHAPE)
    assert not shape["before"] and shape["rowTop"] >= shape["formBottom"]
    assert min(shape["subs"]) > 20 and len(set(shape["tops"])) == 1 and shape["fade"] == "none"
    assert page.run("getComputedStyle($('suggestions')).display") == "grid"
    assert page.run("$('suggestions').previousElementSibling.id") == "chatStats"


def test_the_second_line_is_still_read_out(page):
    show(page)
    page.call("Accessibility.enable")
    names = [node["name"]["value"] for node in page.call("Accessibility.getFullAXTree")["nodes"]
             if node.get("role", {}).get("value") == "button" and node.get("name", {}).get("value", "").startswith(tuple(TITLES))]
    assert names == ["Explain a concept like I'm new to it", "Write some code with tests",
                     "Summarise text paste or attach it", "Plan something a week, a trip, a project"]


@pytest.mark.parametrize("width", [320, 390])
def test_the_keyboard_walks_the_row_then_the_box_and_the_focus_ring_stays_whole(page, width):
    show(page, width=width, text="200%")
    page.run("els.input.focus(); 0")
    for _ in TITLES:
        press_tab(page, SHIFT)
    for title in TITLES:
        settle(page)
        at = page.run(FOCUSED)
        assert at == {"name": title, "ring": "solid", "inside": True, "clearOfFade": True}
        press_tab(page)
    assert page.run("document.activeElement.id") == "msgInput"


def press_tab(page, modifiers=0):
    for kind in ("keyDown", "keyUp"):
        page.call("Input.dispatchKeyEvent", type=kind, key="Tab", code="Tab", windowsVirtualKeyCode=TAB, modifiers=modifiers)


def swipe(page, x=0, y=0, steps=10):
    left, top = page.run("(() => { const r = $('suggestions').getBoundingClientRect(); return [r.right - 40, r.top + r.height / 2]; })()")
    page.call("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": left, "y": top}])
    for step in range(1, steps + 1):
        page.call("Input.dispatchTouchEvent", type="touchMove",
                  touchPoints=[{"x": left + x * step / steps, "y": top + y * step / steps}])
    page.call("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])


PLACES = "[scrollX, scrollY, els.output.scrollTop, document.querySelector('.main').scrollLeft, visualViewport.offsetLeft]"


def test_a_swipe_in_the_row_moves_the_row_and_never_the_page(page):
    show(page, width=320, height=568)
    before = page.run(PLACES)
    swipe(page, x=-200)
    wait_for(lambda: page.run("$('suggestions').scrollLeft > 0"), "the row to move")
    for distance in (-200, -200, -200):
        swipe(page, x=distance)
    swipe(page, y=-200)
    swipe(page, y=200)
    page.run("new Promise(done => setTimeout(done, 300))")
    assert page.run(PLACES) == before
    assert page.run("getComputedStyle($('suggestions')).overscrollBehaviorX") == "contain"
    assert page.run("getComputedStyle($('suggestions')).touchAction") == "pan-x pinch-zoom"


@pytest.mark.parametrize("leave", ["messages = [{ role: 'user', content: 'q' }]; rerenderAll()",
                                   "prefs.showSuggestions = false; rerenderAll()"])
def test_a_chat_that_has_begun_or_the_setting_off_leaves_no_row_and_no_gap(page, leave):
    show(page)
    assert page.run(SHAPE)["shown"]
    page.run(leave + "; 0")
    shape = page.run(SHAPE)
    page.run("prefs.showSuggestions = true; 0")
    assert not shape["shown"]
    assert shape["wrapTop"] == pytest.approx(shape["formTop"], abs=1)


def test_the_slash_popup_and_attached_files_do_not_cover_the_row_or_the_box(page):
    show(page)
    page.run("attachmentsBox = $('attachChips'); attachmentsBox.innerHTML = '<span class=\"chip\">notes.txt</span>';"
             "promptCache = [{ command: 'plan', title: 'Plan' }]; els.input.value = '/'; els.input.focus();"
             "els.input.setSelectionRange(1, 1); updateComposerPopup()")
    shape = page.run(SHAPE)
    assert_one_row_above_the_box(shape)
    assert page.run("!$('composerPopup').hidden")
    assert page.run("$('composerPopup').getBoundingClientRect().bottom") <= shape["rowTop"]
    assert page.run("$('attachChips').getBoundingClientRect().top") >= shape["formTop"]


def test_turning_or_widening_the_screen_moves_the_row_and_keeps_the_focus(page):
    show(page)
    page.run("$('suggestions').children[1].focus(); 0")
    for width, height, phone, before in ((1280, 800, False, False), (390, 844, True, True)):
        show(page, width=width, height=height, phone=phone)
        wait_for(lambda: page.run(SHAPE)["before"] is before, "the row to move")
        assert page.run("document.activeElement === $('suggestions').children[1]")


def tap(page, selector):
    x, y = page.run(f"(() => {{ const r = document.querySelector('{selector}').getBoundingClientRect();"
                    "return [r.x + Math.min(r.width, 60) / 2, r.y + r.height / 2]; })()")
    page.call("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": x, "y": y}])
    page.call("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    settle(page)


FADES = """(() => {
  const style = getComputedStyle($('suggestions'));
  return ['left', 'right'].map(side => parseFloat(style.getPropertyValue('--fade-' + side)) || 0);
})()"""


def scroll_row(page, share):
    page.run(f"(() => {{ const row = $('suggestions'), sign = getComputedStyle(row).direction === 'rtl' ? -1 : 1;"
             f"row.scrollLeft = sign * (row.scrollWidth - row.clientWidth) * {share}; }})()")
    settle(page)


@pytest.mark.parametrize("direction,start,end", [("ltr", [0, 32], [32, 0]), ("rtl", [32, 0], [0, 32])])
def test_the_row_fades_only_on_a_side_that_hides_something(page, direction, start, end):
    page.run(f"document.documentElement.dir = '{direction}'; 0")
    show(page, width=320)
    seen = []
    for share in (0, 0.5, 1):
        scroll_row(page, share)
        seen.append(page.run(FADES))
    assert seen == [start, [32, 32], end]
    assert "32px" in page.run("getComputedStyle($('suggestions')).maskImage")


def test_a_row_that_shows_everything_does_not_fade(page):
    show(page, width=600, text="80%")
    assert page.run("$('suggestions').scrollWidth <= $('suggestions').clientWidth")
    assert page.run(FADES) == [0, 0]


def test_a_tap_on_a_button_puts_its_words_in_the_box(page):
    show(page)
    tap(page, ".suggestion")
    assert page.run("els.input.value") == "Explain how DNS resolution works, step by step, like I'm new to networking."
    assert page.run("document.activeElement === els.input && els.input.selectionStart === els.input.value.length")


def test_a_press_on_a_half_shown_button_does_not_move_the_row(page):
    show(page, width=320)
    x, y = page.run("(() => { const r = $('suggestions').children[1].getBoundingClientRect();"
                    "return [r.left + 10, r.top + r.height / 2]; })()")
    page.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1)
    settle(page)
    assert page.run("document.activeElement === $('suggestions').children[1]")
    assert page.run("$('suggestions').scrollLeft") == 0
    page.call("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)


def test_the_fade_follows_buttons_that_grow_inside_an_unchanged_row(page):
    show(page, width=600, text="80%")
    assert page.run(FADES) == [0, 0]
    page.run("[...$('suggestions').querySelectorAll('.suggestion-title')].forEach(title => title.textContent += ' and a good deal more to read'); 0")
    settle(page)
    assert page.run(FADES) == [0, 32]


SIZES = [(320, 480), (320, 568), (320, 840), (360, 640), (375, 667), (390, 844), (430, 932), (600, 900),
         (320, 800), (360, 800), (568, 320), (667, 375), (740, 360), (844, 390), (932, 430), (1280, 800)]
KEYBOARDS = [0, 130, 216, 300]
STATES = """[
  { chat: 'new' }, { chat: 'new', files: 1 }, { chat: 'new', files: 5 }, { chat: 'new', files: 9, lines: 20 },
  { chat: 'new', lines: 1 }, { chat: 'new', lines: 20 }, { chat: 'new', files: 5, lines: 20 },
  { chat: 'new', tools: 3 }, { chat: 'new', files: 5, tools: 3, lines: 20 },
  { chat: 'new', notices: 1 }, { chat: 'new', notices: 1, files: 5, lines: 20 }, { chat: 'new', notices: 2 },
  { chat: 'new', project: true }, { chat: 'new', project: true, files: 1 }, { chat: 'new', notices: 1, replying: true },
  { chat: 'new', replying: true },
  { chat: 'under way' }, { chat: 'under way', files: 1 }, { chat: 'under way', files: 5 },
  { chat: 'under way', replying: true },
]"""
PLACES_IN_EVERY_STATE = """(() => {
  const place = id => { const r = $(id).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  const composer = () => ['sendBtn', 'stopBtn', 'plusBtn', 'msgInput', 'form'].map(place);
  const reachable = part => {
    const r = part.getBoundingClientRect();
    return part.contains(document.elementFromPoint(r.x + Math.min(r.width, 60) / 2, r.y + r.height / 2));
  };
  const visible = document.querySelector('.app').getBoundingClientRect().bottom;
  const arrange = state => {
    messages = state.chat === 'new' ? [] : [{ role: 'user', content: 'q' }, { role: 'assistant', content: 'A reply.' }];
    rerenderAll();
    showChatStats();
    attachments = Array.from({ length: state.files || 0 }, (_, i) => ({ name: `a rather long file name for some notes ${i}.txt`, status: 'ready' }));
    renderAttachments();
    $('activeTools').innerHTML = '<span class="chip">Web search<button type="button">x</button></span>'.repeat(state.tools || 0);
    $('micBtn').hidden = $('callBtn').hidden = false;
    $('homeScreenHintText').textContent = `Use starfire as an app: ${APPLE_STEPS}`;
    $('homeScreenHint').hidden = !(state.notices > 0);
    $('offlineBanner').hidden = !(state.notices > 1);
    $('projectBanner').textContent = projectBannerText({ name: 'Everyone '.repeat(7).slice(0, 60) }, 'p', true);
    $('projectBanner').hidden = !state.project;
    $('stopBtn').hidden = !state.replying;
    els.input.value = Array(state.lines || 0).fill('line').join('\\n');
    els.input.dispatchEvent(new Event('input'));
  };
  return STATES.map(state => {
    arrange(state);
    const row = $('suggestions'), shown = row.getBoundingClientRect().height > 0;
    const seen = { state: JSON.stringify(state), shown, composer: composer() };
    if (shown && row.compareDocumentPosition(els.form) & Node.DOCUMENT_POSITION_FOLLOWING) {
      const button = state.replying ? $('stopBtn') : els.sendBtn;
      const around = row.getBoundingClientRect(), form = els.form.getBoundingClientRect();
      seen.whole = [button, $('plusBtn'), els.input, row.children[0]].every(reachable)
        && Math.max(form.bottom, around.bottom) <= visible
        && around.top >= document.querySelector('.chat-header').getBoundingClientRect().bottom
        && [...row.children].every(each => each.getBoundingClientRect().bottom <= around.bottom + 0.5);
    }
    if (innerWidth <= 600 || matchMedia('(pointer: coarse)').matches) row.replaceChildren();
    seen.without = composer();
    return seen;
  });
})()""".replace("STATES", STATES)


TWO_FRAMES = "new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(0))))"


def looks(size, text, keyboards=KEYBOARDS):
    width, height = size
    phone = width != 1280
    for keyboard in keyboards if phone else [0]:
        for how in ("covers", "shrinks") if keyboard else ("shrinks",):
            for top in (0, TOP_INSET):
                covered = how == "covers"
                yield {"width": width, "height": height if covered else height - keyboard, "phone": phone, "text": text,
                       "keyboard": keyboard if covered else 0, "top": top}


@pytest.mark.parametrize("text", ["100%", "200%"])
@pytest.mark.parametrize("size", SIZES, ids=str)
def test_the_row_never_moves_the_box_and_shows_only_when_everything_fits(page, size, text):
    page.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
    show(page, width=size[0], height=size[1])
    for look in looks(size, text):
        page.run("delete visualViewport.height; fitAboveKeyboard(); 0")
        arrange_screen(page, **look)
        page.run(TWO_FRAMES)
        for seen in page.run(PLACES_IN_EVERY_STATE):
            assert seen["composer"] == seen["without"], (look, seen["state"])
            assert seen.get("whole", True), (look, seen["state"])


SHOWN = "$('suggestions').getBoundingClientRect().height > 0"


@pytest.mark.parametrize("width,height,shown", [(320, 499, False), (320, 500, True), (600, 500, True), (844, 390, False), (932, 430, False)])
def test_a_low_screen_has_no_row(page, width, height, shown):
    show(page, width=width, height=height)
    assert page.run(SHOWN) is shown


@pytest.mark.parametrize("fill", ["attachments = [{ name: 'notes.txt', status: 'ready' }]; renderAttachments()",
                                  "els.input.value = 'hello'", "$('capabilityWarning').hidden = false"], ids=["a file", "words", "a warning of any length"])
@pytest.mark.parametrize("height,keyboard,shown", [(839, 0, False), (840, 0, True), (844, 300, False)])
def test_a_box_that_holds_something_needs_a_higher_screen_for_the_row(page, height, keyboard, shown, fill):
    page.run(fill + "; 0")
    show(page, height=height, keyboard=keyboard)
    assert page.run(SHOWN) is shown


@pytest.mark.parametrize("notice", ["projectBanner", "homeScreenHint", "tempBanner", "offlineBanner"])
@pytest.mark.parametrize("height,shown", [(799, False), (800, True)])
def test_a_short_notice_over_an_empty_box_leaves_room_for_the_row_from_800_pixels(page, height, shown, notice):
    page.run(f"$('{notice}').hidden = false; 0")
    show(page, width=360, height=height)
    assert page.run(SHOWN) is shown


@pytest.mark.parametrize("height,keyboard,shown", [(844, 344, True), (844, 345, False), (667, 260, False)])
def test_the_height_the_keyboard_leaves_decides_about_the_row(page, height, keyboard, shown):
    show(page, height=height, keyboard=keyboard)
    assert page.run(SHOWN) is shown
    page.run("delete visualViewport.height; fitAboveKeyboard(); 0")
    assert page.run(SHOWN)


FRAMES = """new Promise(done => {
  const places = new Set();
  let left = 60;
  const look = () => {
    places.add(JSON.stringify(['sendBtn', 'plusBtn', 'msgInput', 'suggestions'].map(id => $(id).getBoundingClientRect())));
    if (left--) requestAnimationFrame(look); else done(places.size);
  };
  requestAnimationFrame(look);
})"""
CHAT_UNDER_WAY = """
  messages = [{ role: 'user', content: 'q' }, { role: 'assistant', content: 'A reply.' }];
  rerenderAll();
  showChatStats();
  0
"""


@pytest.mark.parametrize("chat", ["new", "under way"])
@pytest.mark.parametrize("width,height", [(844, 190), (932, 220), (320, 352), (320, 500), (390, 844), (1280, 800)])
def test_nothing_moves_over_sixty_frames(page, width, height, chat):
    if chat == "under way":
        page.run(CHAT_UNDER_WAY)
    show(page, width=width, height=height, phone=width != 1280, top=0)
    assert page.run(FRAMES) == 1
