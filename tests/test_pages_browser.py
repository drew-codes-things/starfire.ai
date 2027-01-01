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


WIDE_TABLE = """
  models = [];
  messages = [{ role: 'user', content: 'q' }, { role: 'assistant', content: `| Day | Morning | Afternoon | Evening | Cost per person | Notes |
|---|---|---|:---:|---:|---|
| Saturday | Ferry at nine | Lighthouse walk | Dinner at the pier | 42.50 | Book the table a day before |` }];
  rerenderAll();
  0
"""
BROKEN_WORDS = """(() => {
  const broken = [];
  for (const cell of document.querySelectorAll('.line.ai td')) {
    const text = cell.firstChild;
    for (const word of text.data.matchAll(/\\S+/g)) {
      const range = document.createRange();
      range.setStart(text, word.index);
      range.setEnd(text, word.index + word[0].length);
      if (range.getClientRects().length > 1) broken.push(word[0]);
    }
  }
  return broken;
})()"""


def test_a_phone_keeps_the_words_of_a_wide_table_whole_and_scrolls_the_table(phone):
    phone.run(WIDE_TABLE)
    assert phone.run(BROKEN_WORDS) == []
    assert phone.run("(table => table.scrollWidth > table.clientWidth)(document.querySelector('.line.ai table'))") is True
    assert phone.run("document.documentElement.scrollWidth <= innerWidth") is True


def test_a_table_keeps_the_alignment_of_its_columns(page):
    page.run(WIDE_TABLE)
    aligned = "[...document.querySelectorAll('.line.ai %s')].map(cell => getComputedStyle(cell).textAlign)"
    assert page.run(aligned % "td") == page.run(aligned % "th") == ["left", "left", "left", "center", "right", "left"]


def test_a_list_of_tasks_says_what_is_done(page):
    page.run("models = []; messages = [{ role: 'assistant', content: '- [x] Ferry booked\\n- [ ] Table booked' }]; rerenderAll(); 0")
    assert page.run("[...document.querySelectorAll('.line.ai li')].map(item => item.textContent.trim())") == [
        "\u2611 Ferry booked", "\u2610 Table booked"]
    assert page.run("document.querySelectorAll('.line.ai input').length") == 0


SHOWN_LISTS = """(async () => {
  const real = window.fetch;
  const answers = {
    '/api/memory': { memories: [{ id: 'm1', text: 'Likes "tea"', category: 'fact', pinned: false }] },
    '/api/notes': { notes: [{ id: 'n1', title: 'Shopping', note_type: 'checklist', items: [{ text: 'Lentils', done: false }] }] },
  };
  window.fetch = async url => new Response(JSON.stringify(answers[String(url).split('?')[0]] || {}));
  try {
    await refreshMemoryList();
    await refreshNoteList();
  } finally {
    window.fetch = real;
  }
  Object.assign(sidebarState, { sessions: [{ id: 'c1', title: 'Soup' }], folders: [{ id: 'f1', name: 'Travel' }] });
  renderSidebar();
  models = [{ id: 'fern', endpoint_id: 'e', provider: 'ollama' }];
  addCompareColumn();
  const name = selector => document.querySelector(selector).getAttribute('aria-label');
  return [name('#memoryList input'), name('.note-item-row input'), name('.chat-item-menu-btn'), name('#folderList .folder-menu-btn'),
    name('.compare-model-select')];
})()"""


def test_each_control_of_a_list_has_a_name_that_says_what_it_belongs_to(page):
    assert page.run(SHOWN_LISTS) == ['Pin Likes "tea"', "Lentils", "Options for chat Soup", "Options for folder Travel", "Model of this column"]


def test_comparing_models_starts_in_the_prompt_and_goes_back_to_the_button(page):
    page.press("Tab", 9)
    page.run("$('compareBtn').focus(); 0")
    page.press("Enter", ENTER, "\r")
    assert page.run("document.activeElement.id") == "comparePromptInput"
    page.press("Escape", ESCAPE)
    wait_for(lambda: page.run("$('compareModal').hidden && document.activeElement.id === 'compareBtn'"), "the focus on the button again")


MENUS = [("accountMenuBtn", "accountMenu"), ("exportBtn", "exportMenu"), ("modelPickerBtn", "modelMenu")]


@pytest.mark.parametrize("button, menu", MENUS)
def test_a_menu_opened_from_the_keyboard_takes_the_focus_and_escape_gives_it_back(page, button, menu):
    page.run(f"$('{button}').focus(); $('{button}').click(); 0")
    assert page.run(f"$('{menu}').contains(document.activeElement)") is True
    page.press("Escape", ESCAPE)
    assert page.run(f"[$('{menu}').hidden, document.activeElement.id]") == [True, button]


@pytest.mark.parametrize("button, menu", MENUS)
def test_a_menu_closes_when_the_focus_moves_on(page, button, menu):
    page.run(f"$('{button}').focus(); $('{button}').click(); 0")
    assert page.run(f"$('{menu}').hidden") is False
    for _ in range(12):
        page.press("Tab", 9)
    assert page.run(f"[$('{menu}').hidden, $('{menu}').contains(document.activeElement)]") == [True, False]


def test_the_arrow_keys_move_through_the_download_menu(page):
    page.run("$('exportBtn').click(); 0")
    page.press("ArrowDown", 40)
    assert page.run("document.activeElement.dataset.format") == "md"


def test_closing_the_chat_controls_gives_the_focus_back(page):
    page.run("$('controlsBtn').click(); els.sysPrompt.focus(); 0")
    page.press("Escape", ESCAPE)
    assert page.run("[$('controlsPanel').hidden, document.activeElement.id]") == [True, "controlsBtn"]


def test_a_link_that_looks_like_a_button_has_its_words_in_the_middle_on_a_phone(phone):
    phone.run("document.querySelector('.settings-tab[data-tab=accounts]').classList.remove('admin-only'); openSettings('accounts'); 0")
    above, below = phone.run("""(() => {
      const link = document.querySelector('a.btn[href="/arty-devices.html"]');
      const words = document.createRange();
      words.selectNodeContents(link);
      const [box, text] = [link.getBoundingClientRect(), words.getBoundingClientRect()];
      return [text.top - box.top, box.bottom - text.bottom];
    })()""")
    assert abs(above - below) <= 2


SENTENCE = "Something went wrong while tiny was answering, so try again in a moment or pick another model."
ORIGINAL = "500: no room in /srv/models for http://10.1.2.3:9000"
STREAM_WITH = """(() => {
  window.realFetch ||= window.fetch;
  const frames = %s;
  window.fetch = async (url, options) => String(url).endsWith('/chat_stream')
    ? new Response(frames.map(frame => `data: ${JSON.stringify(frame)}\\n\\n`).join(''))
    : window.realFetch(url, options);
  return 0;
})()"""
COMPARED = """(() => {
  openCompare();
  const column = document.querySelector('.compare-column');
  const select = column.querySelector('.compare-model-select');
  select.replaceChildren(new Option('tiny', 'tiny', true, true));
  select.selectedOptions[0].dataset.endpointId = 'e1';
  runCompareColumn(column, 'hello');
  return 0;
})()"""
ASKED_IN_THE_CHAT = """(() => {
  models.push({ id: 'tiny', endpoint_id: 'e1', provider: 'ollama' });
  tempChatToggle.checked = true;
  send('hello', models.at(-1));
  return 0;
})()"""
SHOWN_FAILURE = """(() => {
  const line = document.querySelector('%s .line.err');
  if (!line) return null;
  const original = line.querySelector('details');
  return { sentence: line.firstChild.textContent, open: !!original && original.open,
    original: original ? original.querySelector('pre').textContent : null,
    before: document.querySelector('%s').innerText.includes('Half an answer') };
})()"""


@pytest.mark.parametrize("detail", [ORIGINAL, None])
@pytest.mark.parametrize("ask, place", [(COMPARED, ".compare-column-output"), (ASKED_IN_THE_CHAT, "#output")])
def test_a_failed_answer_keeps_its_text_and_shows_the_original_only_when_it_was_sent_and_unfolded(page, ask, place, detail):
    page.run("document.querySelectorAll('.line.err').forEach(line => line.remove())")
    failure = {"error": SENTENCE, **({"error_detail": detail} if detail else {})}
    page.run(STREAM_WITH % json.dumps([{"delta": "Half an answer"}, failure]))
    page.run(ask)
    shown = wait_for(lambda: page.run(SHOWN_FAILURE % (place, place)), "the sentence")
    assert shown == {"sentence": SENTENCE, "open": False, "original": detail, "before": True}
    if detail:
        page.run(f"document.querySelector('{place} .line.err summary').click()")
        assert page.run(SHOWN_FAILURE % (place, place))["open"] is True


TIMES_SHOWN = "['taskTime', 'taskDay', 'taskCron'].filter(id => $(id).offsetParent)"
CREATED_TASK = """(async () => {
  const real = window.fetch;
  let sent = null;
  window.fetch = async (url, options = {}) => {
    if (url !== '/api/tasks' || options.method !== 'POST') return new Response('{}');
    sent = JSON.parse(options.body);
    return new Response('{}');
  };
  $('taskPrompt').value = 'say hello';
  try { await $('createTaskBtn').onclick(); } finally { window.fetch = real; }
  return ['scheduled_time', 'scheduled_day', 'cron_expression'].filter(name => name in sent).map(name => sent[name]);
})()"""


def test_an_automation_shows_keeps_and_sends_only_the_times_its_schedule_uses(page):
    page.run("openSettings('automations'); 0")
    wait_for(lambda: page.run("!!$('taskSchedule').offsetParent"), "the form")
    used = {"once": ["taskTime"], "weekly": ["taskTime", "taskDay"], "cron": ["taskCron"], "daily": ["taskTime"]}
    typed = {"taskTime": "07:30", "taskDay": "monday", "taskCron": "0 7 * * 1"}
    page.run("; ".join(f"$('{field}').value = '{value}'" for field, value in typed.items()) + "; 0")
    for schedule in ("once", "weekly", "cron", "daily", "weekly"):
        page.run(f"$('taskSchedule').value = '{schedule}'; $('taskSchedule').dispatchEvent(new Event('change')); 0")
        assert page.run(TIMES_SHOWN) == used[schedule]
        assert page.run(CREATED_TASK) == [typed[field] for field in used[schedule]]


ANSWERED_BY_ARTY_ROUTES = """(async () => {
  const real = window.fetch;
  window.fetch = async () => new Response(JSON.stringify({ detail: 'the sentence' }), { status: 503, headers: %s });
  try { await %s(); } finally { window.fetch = real; }
  return [$('%s').textContent, $('%s').className];
})()"""


@pytest.mark.parametrize("headers, look", [({"X-Arty": "not-connected"}, "settings-hint"), ({}, "settings-hint error")])
@pytest.mark.parametrize("refresh, status", [("refreshArtyMemory", "artyMemoryStatus"), ("refreshArtyRecent", "artyForgetResult"),
                                             ("refreshArtyLater", "artyLaterStatus")])
def test_only_an_arty_somebody_uses_shows_its_problem_in_red(page, refresh, status, headers, look):
    assert page.run(ANSWERED_BY_ARTY_ROUTES % (json.dumps(headers), refresh, status, status)) == ["the sentence", look]


def test_the_words_of_connections_and_hardware_are_plain(page):
    texts = page.run("['providers', 'hardware'].map(tab => document.querySelector(`.settings-panel[data-panel=${tab}]`).textContent)")
    assert not any(jargon in text for text in texts for jargon in ("Configured endpoints", "nvidia-smi", "`", "VRAM", "inference"))


@pytest.mark.parametrize("light", [True, False])
def test_an_error_line_can_be_read_on_every_surface(page, light):
    page.run(f"document.documentElement.classList.toggle('light', {str(light).lower()}); 0")
    contrasts = page.run(f"""(() => {{ {LUMINANCE}
      const line = els.output.appendChild(document.createElement('div'));
      line.className = 'line err';
      const shown = getComputedStyle(line);
      const measured = ['--bg', '--bg-sunken', '--surface', '--raised'].map(name => {{
        paint.fillStyle = getComputedStyle(document.documentElement).getPropertyValue(name); paint.fillRect(0, 0, 1, 1);
        const box = luminance(shown.backgroundColor);
        const ink = luminance(shown.color);
        return (Math.max(ink, box) + .05) / (Math.min(ink, box) + .05);
      }});
      line.remove();
      return measured;
    }})()""")
    page.run("document.documentElement.classList.remove('light'); 0")
    assert min(contrasts) >= 4.5, contrasts


def test_the_name_of_a_folder_is_shown_as_text_and_never_read_as_markup(page):
    name = '"><b id="planted">Trips & <i>more</i>'
    shown = page.run(f"""(() => {{
      sidebarState.folders = [{{ id: 'f1', name: {json.dumps(name)} }}];
      renderSidebar();
      const row = document.querySelector('#folderList .folder-row');
      const seen = [row.querySelector('.chat-item-title').textContent, row.querySelector('.folder-menu-btn').getAttribute('aria-label'),
                    row.querySelectorAll('b, i#planted').length];
      sidebarState.folders = [];
      renderSidebar();
      return seen;
    }})()""")
    assert shown == [name, f"Options for folder {name}", 0]
