import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_preview_browser
from test_preview_browser import load_chat, wait_for

pytestmark = test_preview_browser.pytestmark
site = test_preview_browser.site
browser = test_preview_browser.browser
SIZES = [(1200, 800), (1366, 768), (1024, 600), (390, 844), (390, 500)]
PHONE_WIDTH = 390
KEYBOARD_PX = 344
TEXT_SIZES = ["100%", "200%"]
EMPTY_CHAT = "clearChat()"
FULL_CHAT = "messages = [{ role: 'user', content: 'q' }, { role: 'assistant', content: 'A paragraph.\\n\\n'.repeat(200) }]; rerenderAll()"
MANY = "Array.from({ length: 30 }, (_, at) => at)"
SHOWN_SIDEBAR = "document.documentElement.classList.remove('sidebar-closed')"
ANCHORED_AT = "Object.assign(document.body.appendChild(document.createElement('button')), { id: 'anchor', style: 'position:fixed;left:%s;top:%s' })"
CHAT_MENU = f"showContextMenu({ANCHORED_AT}, {MANY}.map(at => ({{ label: 'move to folder ' + at, run() {{}} }})))"
TYPED = "els.input.disabled = false; els.input.value = '%s'; els.input.focus(); updateComposerPopup()"
MENUS = {
    "plus": ("$('plusFolder').hidden = false; $('plusBtn').click()", "#plusMenu"),
    "account": (f"{SHOWN_SIDEBAR}; $('logoutBtn').hidden = false; $('accountMenuBtn').click()", "#accountMenu"),
    "model": (f"models = {MANY}.map(at => ({{ id: 'made-up-model-' + at, endpoint_id: 'e', endpoint_name: 'here', online: true }}));"
              " refreshModelHealth = () => {}; $('modelPickerBtn').click(); $('modelModeChosen').click()", "#modelMenu"),
    "download": ("$('exportBtn').click()", "#exportMenu"),
    "chat at the top": (CHAT_MENU % ("10px", "10px"), "#chatMenu"),
    "chat at the end": (CHAT_MENU % ("calc(100% - 20px)", "calc(100% - 20px)"), "#chatMenu"),
    "prompts": (f"promptCache = {MANY}.map(at => ({{ command: 'made-up-' + at, title: 'made up', content: '' }})); {TYPED % '/'}", "#composerPopup"),
    "models to mention": (f"models = {MANY}.map(at => ({{ id: 'made-up-model-' + at, endpoint_id: 'e', online: true }})); {TYPED % '@'}", "#composerPopup"),
    "commands": ("openPalette()", "#paletteOverlay .palette-box"),
}
LONG_MENUS = {"model", "chat at the top", "chat at the end", "prompts", "models to mention"}
PARTS = "button:not([hidden]), label, li, input"
WAIT_FOR_REST = "Promise.all(document.getAnimations().map(moving => moving.finished.catch(() => 0))).then(() => 0)"
LOOK = """(selector => {
  const menu = document.querySelector(selector);
  const shown = part => part.getClientRects().length > 0;
  if (!menu || !shown(menu)) return null;
  const box = menu.getBoundingClientRect();
  const isReached = part => {
    part.scrollIntoView({ block: 'nearest' });
    const at = part.getBoundingClientRect();
    const hit = document.elementFromPoint(at.x + Math.min(at.width, menu.clientWidth) / 2, at.y + at.height / 2);
    return Boolean(hit) && (part.contains(hit) || hit.contains(part) && hit !== menu && menu.contains(hit));
  };
  const parts = [...menu.querySelectorAll('%s')].filter(shown);
  const missed = parts.filter(part => !isReached(part)).map(part => part.textContent.trim() || part.id);
  const after = menu.getBoundingClientRect();
  return { box: [box.left, box.top, box.right, box.bottom], after: [after.left, after.top, after.right, after.bottom], parts: parts.length, missed };
})(%s)"""


@pytest.fixture
def page(site, browser):
    return load_chat(site, browser)


def set_size(page, width, height, text):
    page.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width == PHONE_WIDTH)
    wait_for(lambda: page.run("[innerWidth, innerHeight]") == [width, height], "the size of the window")
    wait_for(lambda: page.run("wasNarrowScreen === isNarrowScreen()"), "the page to hear about its new size")
    page.run(f"document.documentElement.style.fontSize = '{text}'; 0")


def cover_with_keyboard(page, height):
    page.run(f"Object.defineProperty(visualViewport, 'height', {{ configurable: true, get: () => {height} }});"
             " fitAboveKeyboard(); visualViewport.dispatchEvent(new Event('resize')); 0")


def look_at(page, opened, selector):
    page.run(f"{opened}; 0")
    wait_for(lambda: page.run(f"!!document.querySelector('{selector}').getClientRects().length"), selector)
    page.run(WAIT_FOR_REST)
    seen = page.run(LOOK % (PARTS, json.dumps(selector)))
    page.run("closeAllMenus(); closeComposerPopup(); closePalette(); els.input.value = ''; document.activeElement.blur();"
             " document.getElementById('anchor')?.remove(); document.documentElement.classList.add('sidebar-closed'); 0")
    return seen


def faults(seen, menu, width, height):
    is_inside = all(box[0] >= 0 and box[1] >= 0 and box[2] <= width and box[3] <= height for box in (seen["box"], seen["after"]))
    return [*([] if is_inside else [f"box {seen['box']}, {seen['after']}"]), *([f"out of reach {seen['missed']}"] if seen["missed"] else []),
            *([] if seen["parts"] >= (30 if menu in LONG_MENUS else 3) else [f"only {seen['parts']} lines in it"])]


@pytest.mark.parametrize("menu", MENUS)
@pytest.mark.parametrize("width, height", SIZES)
def test_a_menu_stays_in_the_window_and_every_line_of_it_can_be_reached(page, menu, width, height):
    opened, selector = MENUS[menu]
    if menu == "download" and width == PHONE_WIDTH:
        pytest.skip("the download menu is not shown on a phone")
    found = {}
    for text in TEXT_SIZES:
        set_size(page, width, height, text)
        for name, chat in (("empty chat", EMPTY_CHAT), ("full chat", FULL_CHAT)):
            page.run(f"{chat}; 0")
            wrong = faults(look_at(page, opened, selector), menu, width, height)
            if wrong:
                found[f"{name}, text {text}"] = wrong
    assert found == {}


@pytest.mark.parametrize("menu", [name for name in MENUS if name not in ("download", "chat at the end")])
def test_a_menu_stays_above_the_keyboard_of_a_phone(page, menu):
    opened, selector = MENUS[menu]
    found = {}
    for text in TEXT_SIZES:
        set_size(page, PHONE_WIDTH, 844, text)
        cover_with_keyboard(page, 844 - KEYBOARD_PX)
        wrong = faults(look_at(page, opened, selector), menu, PHONE_WIDTH, 844 - KEYBOARD_PX)
        if wrong:
            found[text] = wrong
    assert found == {}


def test_a_menu_that_is_open_follows_a_window_that_gets_smaller(page):
    set_size(page, 1200, 800, "100%")
    page.run(f"{FULL_CHAT}; $('plusBtn').click(); 0")
    page.call("Emulation.setDeviceMetricsOverride", width=1000, height=420, deviceScaleFactor=1, mobile=False)
    wait_for(lambda: page.run("innerHeight") == 420, "the size of the window")
    wait_for(lambda: page.run("$('plusMenu').getBoundingClientRect().top") >= 0, "the menu back in the window")


def test_a_menu_opens_to_the_side_with_more_room_and_to_its_usual_side_when_it_fits(page):
    set_size(page, 1200, 800, "100%")
    sides = []
    for top in ("90px", "650px"):
        page.run(f"document.querySelector('.composer-wrap').style.cssText = 'position:fixed;left:200px;width:700px;top:{top}'; $('plusBtn').click(); 0")
        sides.append(page.run("$('plusMenu').getBoundingClientRect().top > $('plusBtn').getBoundingClientRect().top"))
        page.run("closeAllMenus(); 0")
    assert sides == [True, False]


def test_a_chat_menu_stays_where_it_is_when_its_button_is_gone_and_the_window_changes(page):
    set_size(page, 1200, 800, "100%")
    page.run(f"{CHAT_MENU % ('300px', '200px')}; $('anchor').remove(); window.problems = []; addEventListener('error', e => problems.push(e.message)); 0")
    place = page.run("$('chatMenu').style.left + $('chatMenu').style.top")
    page.run("dispatchEvent(new Event('resize')); contextMenuAnchor = null; dispatchEvent(new Event('resize')); 0")
    assert page.run("[problems, $('chatMenu').style.left + $('chatMenu').style.top]") == [[], place]


def open_plus_menu(page):
    set_size(page, 1200, 500, "100%")
    page.run(f"{FULL_CHAT}; $('plusFolder').hidden = false; $('plusBtn').click(); 0")
    page.run(WAIT_FOR_REST)


def room_of_the_plus_menu(page):
    return page.run("parseFloat($('plusMenu').style.getPropertyValue('--menu-room'))")


@pytest.mark.parametrize("told_by", ["window", "visualViewport"])
def test_an_open_menu_is_placed_again_by_either_of_the_two_that_tell_of_a_new_size(page, told_by):
    open_plus_menu(page)
    before = room_of_the_plus_menu(page)
    page.run(f"""document.querySelector('.app').style.height = '380px'; {told_by}.dispatchEvent(new Event('resize')); 0""")
    after = room_of_the_plus_menu(page)
    page.run("document.querySelector('.app').style.height = ''; closeAllMenus(); 0")
    assert after == before - 120


def test_a_menu_leaves_the_safe_area_of_the_screen_free(page):
    open_plus_menu(page)
    before = room_of_the_plus_menu(page)
    page.run("document.documentElement.style.setProperty('--safe-top', '47px'); dispatchEvent(new Event('resize')); 0")
    after = room_of_the_plus_menu(page)
    page.run("document.documentElement.style.removeProperty('--safe-top'); closeAllMenus(); 0")
    assert after == before - 47


SHORT_WINDOW = (1200, 260)
SCROLLED_LIST = """(([box, list, head]) => {
  const at = part => document.querySelector(part).getBoundingClientRect();
  const lines = document.querySelector(list);
  lines.lastElementChild.scrollIntoView({ block: 'nearest' });
  const last = lines.lastElementChild.getBoundingClientRect();
  return { top: at(box).top, bottom: at(box).bottom, last: last.bottom, head: at(head).height, scrolls: lines.scrollHeight > lines.clientHeight };
})(%s)"""


@pytest.mark.parametrize("name, parts", [("commands", ["#paletteOverlay .palette-box", "#paletteOverlay ul", "#paletteOverlay input"]),
                                         ("model", ["#modelMenu", "#modelMenu ul", "#modelMenu input"])])
def test_the_list_of_a_menu_shrinks_in_a_short_window_and_its_search_field_does_not(page, name, parts):
    opened, selector = MENUS[name]
    heads = []
    for width, height in ((1200, 900), SHORT_WINDOW):
        set_size(page, width, height, "100%")
        page.run(f"{FULL_CHAT}; {opened}; 0")
        wait_for(lambda: page.run(f"!!document.querySelector('{selector}').getClientRects().length"), selector)
        page.run(WAIT_FOR_REST)
        seen = page.run(SCROLLED_LIST % json.dumps(parts))
        heads.append(seen["head"])
        page.run("closeAllMenus(); closePalette(); 0")
    assert seen["scrolls"] and 0 <= seen["top"] and seen["last"] <= seen["bottom"] <= SHORT_WINDOW[1]
    assert heads[0] == heads[1]


@pytest.mark.parametrize("key, times", [("ArrowDown", 9), ("ArrowUp", 1), ("ArrowUp", 20)])
def test_the_highlighted_line_above_the_message_field_stays_in_view(page, key, times):
    opened, selector = MENUS["prompts"]
    set_size(page, 1200, 800, "100%")
    page.run(f"{opened}; 0")
    wait_for(lambda: page.run(f"!!document.querySelector('{selector}').getClientRects().length"), selector)
    for _ in range(times):
        page.press(key, {"ArrowDown": 40, "ArrowUp": 38}[key])
    seen = page.run("""(() => {
      const list = $('composerPopupList').getBoundingClientRect();
      const line = document.querySelector('#composerPopupList .active').getBoundingClientRect();
      return [popupIndex, line.top >= list.top - 1, line.bottom <= list.bottom + 1];
    })()""")
    page.run("closeComposerPopup(); els.input.value = ''; 0")
    lines = page.run("promptCache.length + sideChatCommandsMatching('').length")
    assert seen == [(times if key == "ArrowDown" else -times) % lines, True, True]
