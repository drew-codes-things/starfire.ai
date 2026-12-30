import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_preview_browser
from test_preview_browser import load_chat, wait_for

pytestmark = test_preview_browser.pytestmark
site = test_preview_browser.site
browser = test_preview_browser.browser
ESCAPE = 27
ENTER = 13
LONG_CHAT = """
  models = [];
  messages = [{ role: 'user', content: 'q' }, { role: 'assistant', content: 'A paragraph of a reply.\\n\\n'.repeat(200) }];
  rerenderAll();
  0
"""
FROM_THE_END = "els.output.scrollHeight - els.output.scrollTop - els.output.clientHeight"


@pytest.fixture
def page(site, browser):
    return load_chat(site, browser)


def test_a_chat_opens_at_its_end_and_stays_there_when_the_reply_is_drawn_again(page):
    page.run(LONG_CHAT)
    assert page.run("els.output.scrollHeight > 3 * els.output.clientHeight") is True
    assert page.run(FROM_THE_END) < 40
    page.run("rerenderInPlace(); 0")
    assert page.run(FROM_THE_END) < 40


def test_a_chat_that_is_drawn_again_stays_where_the_reader_scrolled_to(page):
    page.run(LONG_CHAT)
    page.run("els.output.style.scrollBehavior = 'auto'; els.output.scrollTop = 900; rerenderInPlace(); 0")
    assert page.run("els.output.scrollTop") == 900


CATCH_UP = """(async () => {
  const real = window.fetch;
  const running = %s;
  const frames = [{ delta: 'More words.\\n\\n'.repeat(40) }, { tool_result: { name: 'run_shell', result: 'exit code 0' } }, { delta: 'The end.' }, { done: true }];
  const later = [...messages, { role: 'user', content: 'asked on the phone' }];
  const session = running ? { messages: later, running_reply: { id: 'r1', reply_index: 3 } }
    : { messages: [...later, { role: 'assistant', content: 'answered there' }] };
  currentSessionId = 'c1';
  window.fetch = async url => String(url).endsWith('/events')
    ? new Response(frames.map(frame => `data: ${JSON.stringify(frame)}\\n\\n`).join(''))
    : new Response(JSON.stringify(String(url).includes('/sessions/') ? session : {}));
  els.output.style.scrollBehavior = 'auto';
  els.output.scrollTop = %s;
  try {
    await catchUpWithServer();
    for (let turn = 0; busy && turn < 200; turn += 1) await new Promise(done => setTimeout(done, 20));
    return [messages.length, busy, els.output.scrollTop, Math.round(%s)];
  } finally {
    window.fetch = real;
    currentSessionId = null;
  }
})()"""


@pytest.mark.parametrize("running", ["false", "true"])
def test_catching_up_with_the_server_leaves_a_reader_far_above_in_place(page, running):
    page.run(LONG_CHAT)
    count, busy, top, _ = page.run(CATCH_UP % (running, 900, FROM_THE_END))
    assert [count, busy, top] == [4, False, 900]


@pytest.mark.parametrize("running", ["false", "true"])
def test_catching_up_with_the_server_shows_the_newest_message_to_a_reader_at_the_end(page, running):
    page.run(LONG_CHAT)
    count, busy, _, distance = page.run(CATCH_UP % (running, "els.output.scrollHeight", FROM_THE_END))
    assert [count, busy] == [4, False] and distance < 40


@pytest.mark.parametrize("name", ["Good response", "Bad response"])
def test_rating_from_the_keyboard_keeps_the_focus_on_the_button(page, name):
    page.run(LONG_CHAT)
    button = f"document.querySelector('.line-action-btn[title=\"{name}\"]')"
    page.run(f"{button}.focus(); 0")
    page.press("Enter", ENTER, "\r")
    assert page.run("messages[1].rating") in (1, -1)
    assert page.run(f"document.activeElement === {button}") is True


def test_the_button_to_the_newest_message_goes_away_with_the_chat(page):
    page.run(LONG_CHAT)
    page.run("els.output.scrollTop = 0; 0")
    wait_for(lambda: page.run("!$('scrollBottomBtn').hidden"), "the button to the newest message")
    page.run("clearChat(); 0")
    wait_for(lambda: page.run("$('scrollBottomBtn').hidden"), "the button to go away")


def test_the_model_access_window_holds_the_focus_and_escape_closes_only_that_window(page):
    page.run("openSettings('usage'); openModelAccess({ title: 'Models', url: '', report: console.error,"
             " request: async () => ({ models: null, kept: [], available: [] }) }); 0")
    wait_for(lambda: page.run("!$('modelAccessModal').hidden"), "the model access window")
    page.run("focusableIn($('modelAccessModal')).at(-1).focus(); 0")
    page.press("Tab", 9)
    assert page.run("$('modelAccessModal').contains(document.activeElement)") is True
    page.run("document.activeElement.blur(); 0")
    page.press("Escape", ESCAPE)
    assert page.run("[$('modelAccessModal').hidden, $('settingsModal').hidden]") == [True, False]


@pytest.mark.parametrize("outcome", ["finish({ models: [] })", "fail(new Error('no'))"])
def test_a_late_save_leaves_the_access_window_opened_since_alone(page, outcome):
    shown = page.run(f"""(async () => {{
      let finish, fail;
      const saving = new Promise((resolve, reject) => {{ finish = resolve; fail = reject; }});
      const told = [];
      const access = (who, title, put) => openModelAccess({{ title, who, url: '', report: text => told.push(text),
        request: async method => (method === 'GET' ? {{ models: null, kept: [], available: [] }} : put) }});
      await access('Ada', 'Models of Ada', saving);
      $('modelAccessSave').click();
      $('modelAccessCancel').click();
      await access('Sam', 'Models of Sam', new Promise(() => {{}}));
      {outcome};
      await new Promise(done => setTimeout(done, 20));
      const shown = [$('modelAccessModal').hidden, $('modelAccessTitle').textContent, $('modelAccessResult').textContent,
        $('modelAccessSave').disabled, told.length];
      closeModelAccess();
      return shown;
    }})()""")
    assert shown == [False, "Models of Sam", "", False, 1]


@pytest.mark.parametrize("start", ["startEdit(0)", "startEditReply(1)"])
def test_the_box_to_edit_a_message_has_a_name(page, start):
    page.run(LONG_CHAT)
    page.run(f"{start}; 0")
    assert page.run("(document.querySelector('.edit-textarea').getAttribute('aria-label') || '').startsWith('Edit ')") is True


def test_a_request_that_reaches_nobody_says_so_in_plain_words(page):
    page.call("Network.enable")
    page.call("Network.setBlockedURLs", urls=["*/api/tags"])
    try:
        assert page.run("fetch('/api/tags').catch(error => error.message)") == "starfire cannot be reached. Check your connection and try again."
    finally:
        page.call("Network.setBlockedURLs", urls=[])
    assert page.run("fetch('/api/tags', { signal: AbortSignal.abort() }).catch(error => error.name)") == "AbortError"


def test_a_refusal_that_is_not_a_sentence_is_not_printed_as_an_object(page):
    refused = "new Response(JSON.stringify({ detail: [{ loc: ['body'] }] }), { status: 422 })"
    said = page.run(f"(async () => {{ const real = window.fetch; window.fetch = async () => {refused};"
                    " try { return await apiJson('/x').catch(error => error.message); } finally { window.fetch = real; } })()")
    assert said == "server error 422"


@pytest.mark.parametrize("tab, button, result", [
    ("providers", "testLocalBtn", "localTestResult"), ("providers", "addLocalBtn", "localTestResult"),
    ("providers", "testApiBtn", "apiTestResult"), ("providers", "addApiBtn", "apiTestResult"),
    ("tools", "mcpSignInUrlBtn", "mcpSignInResult"), ("tools", "addMcpCustomBtn", "mcpCustomResult"),
    ("documents", "uploadDocumentBtn", "documentUploadResult"), ("memory", "addMemoryEntryBtn", "memoryAddResult"),
    ("automations", "createTaskBtn", "taskCreateResult"), ("notes", "createNoteBtn", "noteCreateResult"),
    ("email", "createRuleBtn", "ruleCreateResult"), ("presets", "savePresetBtn", "presetSaveResult"),
    ("localgen", "comfyPullBtn", "comfyPullStatus"), ("localgen", "piperPullBtn", "piperPullStatus"),
    ("hardware", "restoreBackupBtn", "restoreResult"),
])
def test_a_button_with_nothing_filled_in_says_what_is_missing(page, tab, button, result):
    page.run(f"""(() => {{
      document.body.classList.add('is-admin');
      document.querySelectorAll('[data-needs]').forEach(element => element.classList.remove('admin-only'));
      openSettings('{tab}');
      settingsEls.apiBaseUrl.value = '';
      $('{button}').closest('.settings-panel').hidden = false;
      $('{button}').click();
    }})()""")
    assert page.run(f"$('{result}').textContent").endswith(" first.")
    assert page.run(f"$('{result}').className") == "settings-hint error"
    assert page.run("['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)") is True


HOST_TOOLS = ["toggleGithubCli", "toggleGenerateVideo", "toggleEditFile", "toggleRunShell"]


@pytest.mark.parametrize("role, permissions, offered", [("member", ["chat.use", "automations.read"], False),
                                                        ("admin", ["chat.use", "automations.read", "host.control"], True)])
def test_tools_that_run_on_the_server_are_shown_only_to_who_may_use_them(page, role, permissions, offered):
    page.run(f"applyUserScope({{ id: 'u', role: '{role}', permissions: {permissions} }}); openSettings('tools'); 0")
    assert page.run(f"{HOST_TOOLS}.map(id => !!$(id).offsetParent)") == [offered] * 4
    page.run("showSettingsTab([...settingsEls.tabs].find(tab => tab.dataset.tab === 'automations')); 0")
    assert page.run("!!document.querySelector('#taskToolCheckboxes input[value=run_shell]').offsetParent") is offered
    page.run("closeSettings(); $('toggleRunShell').checked = true; $('plusBtn').click(); refreshActiveTools(); 0")
    assert page.run("$('plusMenuTools').textContent.includes('Run shell')") is offered
    assert page.run("$('plusMenuTools').textContent.includes('Web search')") is True
    assert page.run("$('activeTools').textContent.includes('Run shell')") is offered


def test_a_server_tool_that_is_on_is_listed_as_soon_as_the_account_is_known(page):
    page.run("""(async () => {
      const real = window.fetch;
      $('toggleRunShell').checked = true;
      window.fetch = async () => new Response(JSON.stringify({ id: 'u', email: 'owner@example.test', role: 'admin', permissions: ['host.control'] }));
      try { await setUpLogout(); } finally { window.fetch = real; }
    })()""")
    assert page.run("$('activeTools').textContent.includes('Run shell')") is True


ADMIN = "{ id: 'u', role: 'admin', permissions: ['chat.use', 'library.read', 'connections.manage', 'accounts.manage', 'keys.own', 'host.control'] }"
CUT_PLACEHOLDERS = """(() => {
  const pen = document.createElement('canvas').getContext('2d');
  $('compareModal').hidden = false;
  settingsEls.modal.hidden = false;
  document.querySelectorAll('.settings-panel, .settings-panel .settings-row').forEach(part => { part.hidden = false; });
  return [...document.querySelectorAll('.settings-row > input[placeholder], #sidebarSearch, #comparePromptInput')].filter(field => {
    const style = getComputedStyle(field);
    pen.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    const room = field.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    return field.offsetParent && pen.measureText(field.placeholder).width > room;
  }).map(field => field.id);
})()"""


@pytest.fixture
def phone(page):
    page.run(f"applyUserScope({ADMIN}); 0")
    page.call("Emulation.setDeviceMetricsOverride", width=360, height=740, deviceScaleFactor=1, mobile=True)
    wait_for(lambda: page.run("innerWidth") == 360, "the width of a phone")
    return page


def height(page, selector):
    return page.run(f"document.querySelector('{selector}').getBoundingClientRect().height")


def test_a_phone_shows_the_hint_in_every_empty_field_whole(phone):
    assert phone.run("document.fonts.ready.then(() => document.fonts.size > 0)") is True
    assert phone.run(CUT_PLACEHOLDERS) == []


@pytest.mark.parametrize("tab", ["documents", "email", "accounts", "analytics"])
def test_a_phone_shows_the_name_of_the_open_settings_page_whole(phone, tab):
    phone.run(f"document.querySelectorAll('.settings-tab').forEach(each => each.classList.remove('admin-only'));"
              f" const wanted = document.querySelector('.settings-tab[data-tab={tab}]'); openSettings('general');"
              " const strip = document.querySelector('.settings-sidebar');"
              " strip.scrollLeft = wanted.offsetLeft - strip.offsetLeft - strip.clientWidth + 30; wanted.click(); 0")
    assert phone.run("""(() => {
      const tab = document.querySelector('.settings-tab.active').getBoundingClientRect();
      return tab.left >= 0 && tab.right <= innerWidth;
    })()""") is True


def test_a_phone_shows_whole_commands_in_the_list_above_the_composer(phone):
    phone.run("""$('composerPopup').hidden = false; $('composerPopup').innerHTML = '<ul><li><span class="popup-key">/side</span>'
      + '<span class="popup-sub">ask something on the side, with this chat as background, without keeping the answer in this chat</span></li></ul>'; 0""")
    assert phone.run("(key => key.scrollWidth <= key.clientWidth)(document.querySelector('.popup-key'))") is True
    assert phone.run("document.querySelector('.composer-popup li').scrollWidth <= document.querySelector('.composer-popup li').clientWidth") is True


def test_a_phone_puts_a_role_of_arty_auto_above_its_list(phone):
    phone.run("""openSettings('providers'); $('autoModelRoles').closest('.settings-card').hidden = false;
      showAutoModelRoles({ picks: {}, roles: {}, local_models: [] }); 0""")
    assert phone.run("""[...document.querySelectorAll('#autoModelRoles .settings-row')].every(row =>
      row.firstChild.getBoundingClientRect().bottom <= row.lastChild.getBoundingClientRect().top)""") is True


def test_a_phone_keeps_a_day_of_the_analytics_on_one_line(phone):
    phone.run("""const table = document.createElement('table'); table.className = 'analytics-table';
      table.innerHTML = '<tr><th>2026-12-24</th>' + '<td>123456</td>'.repeat(6) + '</tr><tr><th>x</th></tr>';
      const scroll = document.createElement('div'); scroll.className = 'analytics-scroll'; scroll.append(table);
      els.output.replaceChildren(scroll); 0""")
    assert abs(height(phone, ".analytics-table tr:first-child") - height(phone, ".analytics-table tr:last-child")) < 1


@pytest.mark.parametrize("width", [360, 768])
def test_what_a_finger_presses_is_big_enough(phone, width):
    phone.call("Emulation.setDeviceMetricsOverride", width=width, height=740, deviceScaleFactor=1, mobile=True)
    phone.run("""models = []; openSettings('appearance');
      messages = [{ role: 'user', content: 'q' }, { role: 'assistant', content: 'a', stepList: { ms: 1, steps: [{ id: 1, kind: 'read', label: 'Read', state: 'done', start_ms: 0, ms: 1 }] } }];
      rerenderAll();
      const tags = document.createElement('div'); tags.className = 'tag-cloud'; tags.innerHTML = '<button class="chip">tag</button>';
      els.output.append(tags);
      const mode = document.createElement('div'); mode.className = 'segmented model-mode'; mode.innerHTML = '<button>Arty</button>';
      els.output.append(mode); 0""")
    for selector in ("#output .tag-cloud .chip", "#output .model-mode button", ".segmented label", ".steps-line", ".role-user .line-action-btn"):
        assert height(phone, selector) >= 44, selector
    assert phone.run("""[...document.querySelectorAll('.role-user .line-action-btn')].every(button =>
      button.getBoundingClientRect().width >= 44)""") is True


CUT_WORDS = """(() => {
  const outside = (words, box) => words.right > box.right + 1 || words.left < box.left - 1 || words.bottom > box.bottom + 1 || words.top < box.top - 1;
  return [...document.querySelectorAll('.settings-panel:not([hidden]) :is(.btn, .segmented label, .theme-toggle, .settings-hint)')].filter(part => {
    const range = document.createRange();
    range.selectNodeContents(part);
    const words = range.getBoundingClientRect();
    const box = part.getBoundingClientRect();
    return part.offsetParent && words.width && (outside(words, box) || box.right > innerWidth || box.left < 0);
  }).map(part => part.textContent.trim());
})()"""


@pytest.mark.parametrize("tab", ["appearance", "accounts", "tools"])
def test_a_small_phone_with_text_twice_as_large_cuts_no_words_off(phone, tab):
    phone.call("Emulation.setDeviceMetricsOverride", width=320, height=740, deviceScaleFactor=1, mobile=True)
    phone.run(f"document.documentElement.style.fontSize = '200%'; openSettings('{tab}'); 0")
    assert phone.run("$('newAccountModelsBtn').textContent") == "Default models for new accounts"
    assert phone.run(CUT_WORDS) == []


def test_the_limits_of_an_app_key_have_visible_names(page):
    page.run(f"applyUserScope({ADMIN}); openSettings('accounts'); 0")
    assert page.run("['appKeyDailyLimit', 'appKeyExpiryDays'].map(id => $(id).closest('label').innerText.trim())") == [
        "Replies a day", "Expires after this many days"]


LUMINANCE = """
  const paint = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const luminance = color => {
    paint.fillStyle = color; paint.fillRect(0, 0, 1, 1);
    const [r, g, b] = [...paint.getImageData(0, 0, 1, 1).data].map(c => c / 255).map(c => c <= .03928 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
    return .2126 * r + .7152 * g + .0722 * b;
  };
"""


@pytest.mark.parametrize("light", [True, False])
def test_the_quiet_words_of_a_pressed_row_can_be_read(page, light):
    page.run(f"document.documentElement.classList.toggle('light', {str(light).lower()}); 0")
    contrasts = page.run(f"""(() => {{ {LUMINANCE}
      const token = name => getComputedStyle(document.documentElement).getPropertyValue(name);
      const over = (color, behind) => {{ paint.fillStyle = behind; paint.fillRect(0, 0, 1, 1); return luminance(color); }};
      $('pinnedList').innerHTML = '<li class="chat-item active"><span class="chat-item-branch">x</span><span class="chat-item-tags">x</span></li>';
      $('composerPopup').innerHTML = '<ul><li class="active"><span class="popup-sub">x</span></li></ul>';
      const measured = [['.chat-item-branch', '--bg-sunken'], ['.chat-item-tags', '--bg-sunken'], ['.popup-sub', '--surface']].map(([selector, behind]) => {{
        const words = document.querySelector('.active ' + selector);
        const row = over(getComputedStyle(words.closest('.active')).backgroundColor, token(behind));
        const ink = luminance(getComputedStyle(words).color);
        return (Math.max(ink, row) + .05) / (Math.min(ink, row) + .05);
      }});
      $('pinnedList').innerHTML = '';
      return measured;
    }})()""")
    page.run("document.documentElement.classList.remove('light'); 0")
    assert min(contrasts) >= 4.5, contrasts


@pytest.mark.parametrize("light", [True, False])
def test_coloured_code_can_be_read(page, light):
    page.run(f"document.documentElement.classList.toggle('light', {str(light).lower()}); 0")
    too_faint = page.run(f"""(() => {{ {LUMINANCE}
      els.output.innerHTML = '<div class="line ai"><pre><code class="hljs"></code></pre></div>';
      const code = els.output.querySelector('code');
      const names = ['keyword', 'type', 'title', 'number', 'string', 'built_in', 'symbol', 'comment', 'name', 'bullet', 'section'];
      code.innerHTML = names.map(name => `<span class="hljs-${{name}}">x</span>`).join('');
      const behind = luminance(getComputedStyle(document.documentElement).getPropertyValue('--bg-sunken'));
      return [...code.children].filter(span => {{
        const text = luminance(getComputedStyle(span).color);
        return (Math.max(text, behind) + .05) / (Math.min(text, behind) + .05) < 4.5;
      }}).map(span => span.className);
    }})()""")
    page.run("document.documentElement.classList.remove('light'); 0")
    assert too_faint == []


def test_a_phone_keeps_the_tools_that_are_on_clear_of_the_buttons_next_to_them(phone):
    phone.run("""['micBtn', 'callBtn'].forEach(id => { $(id).hidden = false; });
      $('activeTools').innerHTML = '<span class="chip tool"><span class="chip-label">Questions from the model</span><button>×</button></span>'.repeat(3); 0""")
    assert phone.run("""(() => {
      const chips = [...document.querySelectorAll('#activeTools .chip')].map(chip => chip.getBoundingClientRect());
      return ['plusBtn', 'micBtn', 'callBtn', 'sendBtn'].map(id => $(id).getBoundingClientRect()).every(button =>
        chips.every(chip => chip.right <= button.left || chip.left >= button.right || chip.bottom <= button.top || chip.top >= button.bottom));
    })()""") is True


@pytest.mark.parametrize("due, said, kind", [
    ("blurgh", 'Added, but starfire cannot read the due date "blurgh". Try tomorrow at 9am, next friday or 2026-12-31.', "error"),
    ("2026-12-31", "added", "ok"), ("", "added", "ok")])
def test_a_note_says_when_its_due_date_cannot_be_read(page, due, said, kind):
    result = page.run(f"""(async () => {{
      const real = window.fetch;
      openSettings('notes');
      settingsEls.noteTitle.value = 'Call';
      window.fetch = async () => new Response(JSON.stringify({{ due_date: '{due}', notes: [] }}));
      try {{ await settingsEls.createNoteBtn.onclick(); }} finally {{ window.fetch = real; }}
      return [settingsEls.noteCreateResult.textContent, settingsEls.noteCreateResult.className];
    }})()""")
    assert result == [said, f"settings-hint {kind}"]


def test_the_cross_that_turns_a_tool_off_is_as_clear_as_its_name(page):
    page.run("""$('activeTools').innerHTML = '<span class="chip tool"><span class="chip-label">Web search</span><button>×</button></span>'; 0""")
    assert page.run("getComputedStyle(document.querySelector('#activeTools .chip button')).opacity") == "1"
