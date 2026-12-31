import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_preview_browser
import test_suggestions_browser
from test_suggestions_browser import CHAT_UNDER_WAY, TWO_FRAMES, arrange_screen, show

pytestmark = test_preview_browser.pytestmark
site = test_preview_browser.site
browser = test_preview_browser.browser
page = test_suggestions_browser.page
SCREENS = [(320, 568), (390, 640), (1280, 800)]
TEXT_SIZES = ["100%", "150%", "200%"]
HELD = [{"id": "a", "kind": "send", "state": "waiting", "seconds_left": 6, "summary": "Email to Robin: " + "lunch on friday " * 6},
        {"id": "b", "kind": "delete", "state": "waiting", "seconds_left": None, "summary": "Delete " + "x" * 60}]
HOLD_STEPS = f"artyLiveAsk = async () => ({{ held: {json.dumps(HELD)} }}); refreshArtyHeld(artyHeldWatch)"
NOTICES = {
    "homeScreenHint": "$('homeScreenHintText').textContent = `Use starfire as an app: ${APPLE_STEPS}`; $('homeScreenHint').hidden = false",
    "projectBanner": "$('projectBanner').textContent = projectBannerText({ name: 'x'.repeat(60) }, 'p', true); $('projectBanner').hidden = false",
    "artyHeldBar": HOLD_STEPS,
}
PLACES = """(() => {
  const box = node => { const { left, top, right, bottom } = node.getBoundingClientRect(); return { left, top, right, bottom }; };
  const notice = $('NOTICE');
  return {
    notice: box(notice), header: box(document.querySelector('.chat-header')), output: box(els.output), form: box(els.form),
    wide: notice.scrollWidth - notice.clientWidth, hidden: notice.scrollHeight - notice.clientHeight,
    scrolls: getComputedStyle(notice).overflowY === 'auto', pageWidth: document.documentElement.scrollWidth,
  };
})()"""


@pytest.mark.parametrize("chat", ["new", "under way"])
@pytest.mark.parametrize("text", TEXT_SIZES)
@pytest.mark.parametrize("width, height", SCREENS)
@pytest.mark.parametrize("notice", NOTICES)
def test_a_long_notice_stays_in_its_place_and_leaves_the_message_box_on_the_screen(page, notice, width, height, text, chat):
    if chat == "under way":
        page.run(CHAT_UNDER_WAY)
    page.run(f"(async () => {{ await 0; {NOTICES[notice]}; }})()")
    show(page, width=width, height=height, text=text, phone=width != 1280)
    seen = page.run(PLACES.replace("NOTICE", notice))
    assert seen["header"]["bottom"] <= seen["notice"]["top"] < seen["notice"]["bottom"] <= seen["output"]["top"]
    assert seen["form"]["bottom"] <= height
    assert seen["wide"] <= 0 and seen["pageWidth"] <= width
    assert seen["hidden"] <= 0 or seen["scrolls"]


COMPUTERS = [(900, 560), (1024, 640), (1280, 600), (1280, 800), (1366, 768)]
PHONES = [(320, 360), (320, 568), (390, 640), (390, 844), (844, 390)]
HOLD_THREE_STEPS = "renderArtyHeld(Array(3).fill(HELD), '')".replace("HELD", json.dumps(HELD[0]))
SEVERAL_NOTICES = {
    "three held steps": HOLD_THREE_STEPS,
    "three notices": "; ".join([NOTICES["homeScreenHint"], NOTICES["projectBanner"], "$('offlineBanner').hidden = false"]),
}
SEVERAL_NOTICES["four notices"] = SEVERAL_NOTICES["three notices"] + "; " + HOLD_THREE_STEPS
SEND_BUTTON = """(() => {
  els.sendBtn.disabled = false;
  const box = els.sendBtn.getBoundingClientRect();
  return {
    bottom: els.form.getBoundingClientRect().bottom,
    onTop: els.sendBtn.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)),
    lines: [...document.querySelectorAll('.main > :is(.temp-banner, .offline-banner):not([hidden])')]
      .map(notice => (notice.clientHeight - 16) / parseFloat(getComputedStyle(notice).lineHeight)),
  };
})()"""


@pytest.mark.parametrize("chat", ["new", "under way"])
@pytest.mark.parametrize("notices", SEVERAL_NOTICES)
def test_the_send_button_stays_in_reach_under_several_notices_that_each_keep_a_line(page, notices, chat):
    if chat == "under way":
        page.run(CHAT_UNDER_WAY)
    page.run(SEVERAL_NOTICES[notices] + "; 0")
    for width, height in COMPUTERS + PHONES:
        for text in ("100%", "200%"):
            arrange_screen(page, width=width, height=height, text=text, phone=(width, height) in PHONES)
            page.run(TWO_FRAMES)
            seen = page.run(SEND_BUTTON)
            assert seen["bottom"] <= height and seen["onTop"], (width, height, text)
            assert height <= 480 or min(seen["lines"]) > 0.95, (width, height, text)


HELD_STEPS = """(() => {
  const bar = $('artyHeldBar'), around = bar.getBoundingClientRect();
  return [...bar.children].map(part => {
    part.scrollIntoView({ block: 'nearest' });
    const box = part.getBoundingClientRect();
    const at = document.elementFromPoint(box.x + box.width / 2, box.y + Math.min(box.height, around.height) / 2);
    return { words: part.textContent, onTop: part.contains(at) };
  });
})()"""


@pytest.mark.parametrize("width, height", SCREENS)
def test_the_bar_of_held_steps_shows_each_step_with_its_undo_and_covers_no_text(page, width, height):
    page.run(CHAT_UNDER_WAY)
    page.run(HOLD_STEPS)
    show(page, width=width, height=height, phone=width != 1280)
    steps = page.run(HELD_STEPS)
    assert [step["words"] for step in steps] == [f"Sending in 6 s: {HELD[0]['summary']}", "Undo",
                                                 f"Deleting as soon as the reply ends: {HELD[1]['summary']}", "Undo"]
    assert all(step["onTop"] for step in steps)
    seen = page.run(PLACES.replace("NOTICE", "artyHeldBar"))
    assert seen["header"]["bottom"] <= seen["notice"]["top"] < seen["notice"]["bottom"] <= seen["output"]["top"]
