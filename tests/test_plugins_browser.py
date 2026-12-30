import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_preview_browser
import test_steps_browser
from test_preview_browser import wait_for

pytestmark = test_preview_browser.pytestmark
site = test_preview_browser.site
browser = test_preview_browser.browser
page = test_steps_browser.page
running = test_steps_browser.running
HOSTILE = "<img src=x onerror=window.hacked=1>"
HELD = [{"id": "p1", "name": HOSTILE, "version": "1.0", "enabled": True, "everyone": True, "account_ids": [],
         "changes": ["Adds under each reply: “x”", "Shows ••• in a reply instead of what matches the pattern “" + "a" * 300 + "”"],
         "problem": {"text": "a pattern took longer than 1 s on one line", "at": "2026-01-02T03:04:05+00:00", "count": 2}},
        {"id": "p2", "name": "Second", "version": "2", "enabled": False, "everyone": True, "account_ids": [], "changes": [],
         "problem": None}]
ACCOUNTS = [{"id": "u1", "name": "Sam", "email": "sam@example.com"}]
ANSWERED = """
  currentUser = { role: 'admin', permissions: ['plugins.manage'] };
  window.asked = [];
  accountRequest = async (method, url, body) => {
    asked.push([method, url, body]);
    return method === 'GET' ? HELD : {};
  };
  openSettings('plugins');
  0
"""
NOTE = {"id": "n1", "title": "Doctor", "content": "call 555-1234", "items": [], "note_type": "note"}
IMPROVED = """
  window.saved = [];
  concreteModel = () => ({ id: 'm', endpoint_id: 'e' });
  window.fetch = async (url, options = {}) => {
    if (options.method === 'PUT') saved.push(JSON.parse(options.body).content);
    const answer = url === '/api/quick-complete' ? ANSWER : { notes: [NOTE] };
    return { ok: true, json: async () => answer };
  };
  refreshNoteList().then(() => settingsEls.noteList.querySelector('[data-act="ai-improve"]').onclick())
"""


def test_the_note_under_a_changed_reply_is_seen_while_it_is_written_and_after_a_reload(running):
    page = running
    page.run(f"tell({{ plugins: {{ reply: [{json.dumps(HOSTILE)}] }} }}); tell({{ delta: 'a dog' }}); 0")
    wait_for(lambda: page.run("!!document.querySelector('.plugin-note')"), "the note")
    assert page.run("document.querySelector('.line.ai').nextElementSibling.className") == "plugin-note"
    page.run("tell({ done: true }); finishReply(); reply")
    page.run("messages = saved; rerenderAll()")
    assert page.run("[...document.querySelectorAll('.plugin-note')].map(note => note.textContent)") == [
        f"Changed after the model wrote it by: {HOSTILE}."]
    assert page.run("[document.querySelectorAll('.plugin-note img').length, typeof window.hacked]") == [0, "undefined"]


@pytest.mark.parametrize("width", [1280, 375])
def test_the_settings_list_the_plugins_in_order_as_text_and_fit_the_screen(page, width):
    page.call("Emulation.setDeviceMetricsOverride", width=width, height=800, deviceScaleFactor=1, mobile=width < 500)
    page.run(ANSWERED.replace("HELD", json.dumps({"plugins": HELD, "accounts": ACCOUNTS})))
    wait_for(lambda: page.run("document.querySelectorAll('#pluginList > li').length") == 2, "the plugins")
    assert page.run("!document.querySelector('[data-panel=plugins]').hidden && !document.querySelector('[data-tab=plugins]').hidden")
    assert page.run("document.querySelector('#pluginList .endpoint-label').textContent").startswith(f"1. {HOSTILE} 1.0")
    assert page.run("[document.querySelectorAll('#pluginList img').length, typeof window.hacked]") == [0, "undefined"]
    assert page.run("(panel => panel.scrollWidth <= panel.clientWidth)(document.querySelector('[data-panel=plugins]'))")
    page.click("[aria-label='Run Second earlier']")
    wait_for(lambda: page.run("asked.some(([method]) => method === 'PATCH')"), "the move")
    assert page.run("asked.find(([method]) => method === 'PATCH')") == ["PATCH", "/api/plugins/p2", {"position": 0}]


@pytest.mark.parametrize("answer, saved", [({"text": "Call 555-1234."}, ["Call 555-1234."]),
                                           ({"text": "Call •••.", "changed_by_plugins": True}, [])])
def test_an_improved_note_that_a_plugin_changed_does_not_replace_the_note(page, answer, saved):
    page.run(IMPROVED.replace("ANSWER", json.dumps(answer)).replace("NOTE", json.dumps(NOTE)))
    assert page.run("saved") == saved
