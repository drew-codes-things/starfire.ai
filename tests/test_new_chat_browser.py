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
OLD, NEW = "old-chat", "made-chat"
SERVER = """
  window.calls = [];
  window.saves = [];
  window.uncaught = [];
  window.holds = {};
  addEventListener('unhandledrejection', event => uncaught.push(String(event.reason)));
  const answer = (body, status = 200) => new Response(JSON.stringify(body), { status });
  window.fetch = async (url, { method = 'GET', body = null, signal } = {}) => {
    const sent = body ? JSON.parse(body) : null;
    calls.push({ url, method, sent });
    if (holds[method + ' ' + url]) await holds[method + ' ' + url];
    if (url === '/api/chat_stream' || url.endsWith('/events')) return new Response(new ReadableStream({ start(controller) {
      if (signal) signal.addEventListener('abort', () => controller.error(new DOMException('gone', 'AbortError')));
      window.tell = event => controller.enqueue(new TextEncoder().encode('data: ' + JSON.stringify(event) + '\\n\\n'));
      window.finishReply = () => controller.close();
      window.breakReply = () => controller.error(new TypeError('network error'));
    } }));
    if (method === 'POST' && url === '/api/chat/sessions') return answer({ id: 'made-chat' });
    if (method === 'PUT') saves.push({ url, messages: sent.messages, fields: Object.keys(sent), folder: sent.folder_id || '' });
    return answer({ kept_answers: [], sessions: [], messages: [] });
  };
  models = [{ id: 'm', endpoint_id: 'e', provider: 'openai' }, { id: 'other', endpoint_id: 'e', provider: 'openai' }];
  els.modelList.replaceChildren(...models.map(modelOption));
  prefs.followUps = prefs.autoTitle = prefs.autoTags = prefs.checkCode = false;
  els.input.disabled = els.sendBtn.disabled = false;
  currentSessionId = 'old-chat';
  messages = [{ role: 'user', content: 'before' }, { role: 'assistant', content: 'earlier reply' }];
  rerenderAll();
  0
"""
BOX = "[busy, els.input.disabled, els.sendBtn.disabled, els.stopBtn.hidden, currentTurn === null]"
FREE = [False, False, False, True, True]
SHOWN = "els.output.innerText + $('artyWaitNote').innerText + (els.chatStats.hidden ? '' : els.chatStats.innerText)"
KEPT = {"reply": {"id": "r1", "reply_index": 3}}
QUESTION = {"question": {"id": "q1", "session_id": OLD, "question": "Which secret colour?", "choices": []}}
ENDINGS = {
    "finishes": "tell({ done: true }); finishReply(); 0",
    "fails": "tell({ error: 'secret failure' }); finishReply(); 0",
    "is stopped here": "els.stopBtn.click(); 0",
    "is stopped elsewhere": "tell({ stopped: true }); finishReply(); 0",
    "breaks off": "breakReply(); 0",
}


@pytest.fixture
def page(site, browser):
    page = load_chat(site, browser)
    page.run(SERVER)
    return page


def ask(page):
    page.run("window.sending = send('secret question'); 0")
    wait_for(lambda: page.run("!!window.tell"), "the reply to start")


def follow(page):
    page.run("messages.push({ role: 'user', content: 'secret question' }); rerenderAll();"
             "followRunningReply({ id: 'r1', reply_index: 3 }); 0")
    wait_for(lambda: page.run("!!window.tell"), "the reply to be followed")


def tell(page, *events):
    page.run("".join(f"tell({json.dumps(event)});" for event in events) + " new Promise(done => setTimeout(done, 50))")


def saved_replies(page):
    return page.run("saves.filter(save => save.messages && save.messages[3]).map(save => [save.url, save.messages[3].content])")


def assert_the_new_chat_is_empty_and_free(page):
    wait_for(lambda: page.run(BOX) == FREE, "the box to be free")
    page.run("new Promise(done => setTimeout(done, 100))")
    assert page.run(BOX) == FREE
    assert "secret" not in page.run(SHOWN) and "error" not in page.run(SHOWN)
    assert page.run("[messages.length, els.output.querySelectorAll('.line-row, .line, .typing, .steps-line').length]") == [0, 0]
    assert page.run("els.chatStats.hidden") is True
    assert page.run("uncaught") == []


@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize("start", [ask, follow])
def test_the_box_is_free_when_a_reply_the_page_keeps_ends_after_a_new_chat(page, start, ending):
    if start is follow:
        page.run("const begin = beginTurn; beginTurn = () => begin({}); 0")
    start(page)
    tell(page, {"delta": "secret first half"})
    page.run("document.getElementById('newChatBtn').click(); 0")
    tell(page, {"tool_start": "secret_tool"}, {"model_choice": {"endpoint_id": "e", "model": "other", "persist": True}}, QUESTION,
         {"delta": " and second"})
    assert "secret" not in page.run(SHOWN)
    assert page.run("els.modelList.value") == "m"
    page.run(ENDINGS[ending])
    assert_the_new_chat_is_empty_and_free(page)
    assert {url for url, _ in saved_replies(page)} == {f"/api/chat/sessions/{OLD}"}
    assert saved_replies(page)[-1][1] == "secret first half and second"
    assert page.run("saves.at(-1).fields") == ["messages", "removed_answers"]
    assert page.run("calls.filter(call => call.method === 'POST' && call.url === '/api/chat/sessions').length") == 0


def test_the_first_words_of_a_reply_do_not_show_in_a_chat_begun_before_them(page):
    ask(page)
    page.run("clearChat(); 0")
    tell(page, {"delta": "secret words"})
    assert "secret" not in page.run(SHOWN)
    page.run(ENDINGS["finishes"])
    assert_the_new_chat_is_empty_and_free(page)
    assert saved_replies(page) == [[f"/api/chat/sessions/{OLD}", "secret words"]]


@pytest.mark.parametrize("start", [ask, follow])
def test_a_new_chat_lets_go_of_a_reply_the_server_keeps_and_frees_the_box_at_once(page, start):
    start(page)
    tell(page, *([KEPT] if start is ask else []), {"delta": "secret first half"}, QUESTION)
    page.run("clearChat(); 0")
    assert_the_new_chat_is_empty_and_free(page)
    assert saved_replies(page) == []
    assert page.run("calls.some(call => call.url.endsWith('/stop'))") is False


def test_the_left_chat_can_be_opened_again_at_once_and_shows_its_reply_going_on(page):
    ask(page)
    tell(page, KEPT, {"delta": "secret first half"})
    page.run("clearChat(); 0")
    wait_for(lambda: page.run(BOX) == FREE, "the box to be free")
    page.run("""const asked = window.fetch; window.fetch = async (url, options) => url !== '/api/chat/sessions/old-chat' ? asked(url, options)
      : new Response(JSON.stringify({ id: 'old-chat', messages: [...'abc'].map((content, at) => ({ role: at % 2 ? 'assistant' : 'user', content })),
        running_reply: { id: 'r1', reply_index: 3 }, running_reply_ms: 5000 }));
      window.tell = null; openSession('old-chat'); 0""")
    wait_for(lambda: page.run("!!window.tell"), "the reply to be followed")
    assert page.run("calls.at(-1).url") == "/api/chat/replies/r1/events"
    tell(page, {"delta": "secret first half"}, {"delta": " and second"}, {"done": True})
    page.run("finishReply(); 0")
    wait_for(lambda: page.run(BOX) == FREE, "the box to be free")
    assert page.run("messages[3].content") == "secret first half and second"
    assert "secret first half and second" in page.run(SHOWN)


def test_a_new_chat_before_the_server_keeps_the_reply_waits_only_until_it_does(page):
    ask(page)
    page.run("clearChat(); 0")
    assert page.run("busy") is True
    tell(page, KEPT)
    assert_the_new_chat_is_empty_and_free(page)


def test_a_new_chat_while_the_question_is_still_being_saved_sends_it_from_its_own_chat(page):
    page.run("""currentSessionId = null; messages = []; els.sysPrompt.value = 'be brief'; let go;
      holds['POST /api/chat/sessions'] = new Promise(done => { go = done; }); window.letGo = () => go();
      send('secret question'); 0""")
    wait_for(lambda: page.run("calls.some(call => call.method === 'POST')"), "the chat to be made")
    page.run("clearChat(); els.sysPrompt.value = 'new words'; letGo(); 0")
    wait_for(lambda: page.run("!!window.tell"), "the reply to start")
    sent = page.run("calls.find(call => call.url === '/api/chat_stream').sent")
    assert [sent["session_id"], sent["reply_index"], sent["system"]] == [NEW, 1, "be brief"]
    assert [message["content"] for message in sent["messages"]] == ["secret question"]
    assert page.run("saves.map(save => [save.url, save.messages.length])") == [[f"/api/chat/sessions/{NEW}", 1]]
    assert page.run("currentSessionId") is None
    tell(page, KEPT)
    assert_the_new_chat_is_empty_and_free(page)


def test_a_temporary_chat_that_is_left_ends_its_reply_and_is_never_saved(page):
    page.run("$('tempChatToggle').checked = true; currentSessionId = null; messages = []; 0")
    ask(page)
    tell(page, {"delta": "secret first half"})
    page.run("$('tempChatToggle').checked = false; $('tempChatToggle').dispatchEvent(new Event('change')); 0")
    assert_the_new_chat_is_empty_and_free(page)
    assert page.run("calls.filter(call => call.method !== 'GET' && call.url.startsWith('/api/chat/sessions')).length") == 0


def test_deleting_the_chat_during_its_reply_frees_the_box(page):
    ask(page)
    tell(page, KEPT, {"delta": "secret first half"})
    page.run("showDialog = async () => true; deleteChat({ id: 'old-chat', title: 't' }); 0")
    assert_the_new_chat_is_empty_and_free(page)


def test_a_page_that_is_hidden_during_a_reply_has_a_free_box_when_it_comes_back(page):
    follow(page)
    tell(page, {"delta": "half"})
    page.run("dispatchEvent(new Event('pagehide')); breakReply(); new Promise(done => setTimeout(done, 50))")
    page.run("dispatchEvent(new Event('pageshow')); 0")
    assert page.run(BOX) == FREE


@pytest.mark.parametrize("broken", ["liveChatStats.stop", "forgetOpenQuestions", "showTypingIndicator", "showLiveSteps", "beginTurn",
                                    "keepThePlaceOfAReaderAbove"])
def test_an_error_on_the_way_of_a_followed_reply_does_not_lock_the_box(page, broken):
    page.run(f"{broken} = () => {{ throw new Error('broken part'); }}; 0")
    page.run("messages.push({ role: 'user', content: 'q' }); followRunningReply({ id: 'r1', reply_index: 3 }); 0")
    page.run("new Promise(done => setTimeout(done, 100))")
    page.run("if (window.tell) { tell({ delta: 'x' }); tell({ done: true }); finishReply(); } new Promise(done => setTimeout(done, 100))")
    assert page.run(BOX) == FREE
    assert page.run("uncaught") == []


def test_a_chat_that_was_asked_for_before_a_reply_began_does_not_take_its_place(page):
    page.run("""let go; holds['GET /api/chat/sessions/other-chat'] = new Promise(done => { go = done; }); window.letGo = () => go();
      openSession('other-chat'); 0""")
    ask(page)
    page.run("letGo(); new Promise(done => setTimeout(done, 100))")
    assert page.run("[currentSessionId, messages.length]") == [OLD, 3]
    page.run("tell({ delta: 'reply' }); tell({ done: true }); finishReply(); sending")
    assert saved_replies(page) == [[f"/api/chat/sessions/{OLD}", "reply"]]
    assert page.run(BOX) == FREE


LEFT_REPLIES = "saves.filter(save => save.messages[3]).map(save => save.messages[3])"


@pytest.mark.parametrize("ending, is_stopped", [("finishes", False), ("is stopped here", True), ("is stopped elsewhere", True)])
def test_a_reply_that_was_left_is_saved_with_its_stopped_mark_and_what_it_had_read(page, ending, is_stopped):
    ask(page)
    page.run("clearChat(); 0")
    tell(page, {"untrusted_read": True}, {"delta": "secret words"})
    page.run(ENDINGS[ending])
    assert_the_new_chat_is_empty_and_free(page)
    reply = page.run(LEFT_REPLIES)[-1]
    assert [reply["content"], reply.get("stopped", False), reply.get("untrustedRead", False)] == ["secret words", is_stopped, True]


CONTINUED = "earlier reply secret more"
LEAVINGS = {
    "new chat": "$('newChatBtn').click(); 0",
    "new chat twice": "clearChat(); clearChat(); 0",
    "new chat and then another chat": "clearChat(); openSession('other-chat'); 0",
}


def continue_the_reply(page, words=" secret more"):
    page.run("window.tell = null; window.continuing = continueResponse(1); 0")
    wait_for(lambda: page.run("!!window.tell"), "the continuation to start")
    if words:
        tell(page, {"delta": words.strip()})


def saved_continuations(page):
    return page.run("saves.map(save => [save.url, save.messages.map(message => message.content)])")


@pytest.mark.parametrize("ending", ["finishes", "fails", "is stopped here", "breaks off"])
@pytest.mark.parametrize("leaving", LEAVINGS)
def test_text_added_by_continue_is_saved_in_its_own_chat_after_it_was_left(page, leaving, ending):
    continue_the_reply(page)
    page.run(LEAVINGS[leaving])
    tell(page, {"tool_start": "secret_tool"}, {"usage": {"prompt_tokens": 5, "completion_tokens": 5}}, {"delta": " at last"})
    assert "secret" not in page.run(SHOWN)
    page.run(ENDINGS[ending])
    assert_the_new_chat_is_empty_and_free(page)
    assert saved_continuations(page) == [[f"/api/chat/sessions/{OLD}", ["before", CONTINUED + " at last"]]]
    assert page.run("calls.filter(call => call.method === 'POST' && call.url === '/api/chat/sessions').length") == 0
    assert page.run("calls.some(call => call.url === '/api/chat/sessions/other-chat')") is False
    assert page.run("currentSessionId") is None


def test_a_new_chat_before_the_first_added_word_saves_no_empty_chat(page):
    continue_the_reply(page, words="")
    page.run("clearChat(); 0")
    page.run(ENDINGS["finishes"])
    assert_the_new_chat_is_empty_and_free(page)
    assert saved_continuations(page) == [[f"/api/chat/sessions/{OLD}", ["before", "earlier reply"]]]
    assert page.run("calls.filter(call => call.method === 'POST' && call.url === '/api/chat/sessions').length") == 0


def test_a_second_continue_adds_to_the_first_and_is_kept_after_new_chat_too(page):
    continue_the_reply(page)
    page.run(ENDINGS["finishes"] + "; continuing")
    continue_the_reply(page, words=" again")
    page.run("clearChat(); 0")
    page.run(ENDINGS["finishes"])
    assert_the_new_chat_is_empty_and_free(page)
    assert saved_continuations(page)[-1] == [f"/api/chat/sessions/{OLD}", ["before", CONTINUED + " again"]]


@pytest.mark.parametrize("private", ["$('tempChatToggle').checked = true; currentSessionId = null; 0",
                                     "enterSideChat(); messages = [{ role: 'user', content: 'before' },"
                                     " { role: 'assistant', content: 'earlier reply' }]; rerenderAll(); 0"])
def test_continue_in_a_private_chat_ends_when_the_chat_is_left(page, private):
    page.run(private)
    continue_the_reply(page)
    page.run("$('tempChatToggle').checked = false; clearChat(); 0")
    assert_the_new_chat_is_empty_and_free(page)
    assert saved_continuations(page) == []


def test_a_dropped_reply_whose_reload_hangs_does_not_lock_a_new_chat(page):
    page.run("""const asked = window.fetch; window.fetch = (url, options = {}) => url !== '/api/chat/sessions/old-chat' || options.method
      ? asked(url, options) : new Promise((done, fail) => { window.reloading = true;
        if (options.signal) options.signal.addEventListener('abort', () => fail(new DOMException('gone', 'AbortError'))); }); 0""")
    ask(page)
    tell(page, KEPT, {"delta": "secret first half"})
    page.run(ENDINGS["breaks off"])
    wait_for(lambda: page.run("!!window.reloading"), "the chat to be asked for again")
    page.run("clearChat(); 0")
    assert_the_new_chat_is_empty_and_free(page)
    assert saved_replies(page) == []


def send_in_folder_x_while_the_chat_is_being_made(page):
    page.run("""let go; holds['POST /api/chat/sessions'] = new Promise(done => { go = done; }); window.letGo = () => go();
      startChatInFolder('folder-x'); send('secret question'); 0""")
    wait_for(lambda: page.run("calls.some(call => call.method === 'POST')"), "the chat to be made")


def test_a_chat_keeps_the_folder_it_was_started_in(page):
    send_in_folder_x_while_the_chat_is_being_made(page)
    page.run("startChatInFolder('folder-y'); letGo(); 0")
    wait_for(lambda: page.run("saves.length > 0"), "the chat to be saved")
    assert page.run("saves.map(save => save.folder)") == ["folder-x"]
    assert page.run("takePendingFolderId()") == "folder-y"


def test_a_chat_that_could_not_be_made_keeps_its_folder_for_the_next_save(page):
    page.run("""const asked = window.fetch; let refused = false; window.fetch = async (url, options) => {
      if (refused || url !== '/api/chat/sessions') return asked(url, options);
      refused = true; return new Response('{}', { status: 500 }); };
      startChatInFolder('folder-x'); messages = [{ role: 'user', content: 'q' }]; persistSession().then(() => persistSession()); 0""")
    wait_for(lambda: page.run("saves.length > 0"), "the chat to be saved")
    assert page.run("saves.map(save => save.folder)") == ["folder-x"]


FAILING_ONCE = """const asked = window.fetch; let refused = false; window.fetch = async (url, options) => {
  if (refused || url !== '/api/chat/sessions') return asked(url, options);
  refused = true; return new Response('{}', { status: 500 }); };"""


def folders_of_the_saves(page, words):
    return page.run(f"saves.filter(save => save.messages[0].content === '{words}').map(save => save.folder)")


def test_a_chat_whose_first_save_failed_does_not_give_its_folder_to_the_next_chat(page):
    page.run(FAILING_ONCE + """startChatInFolder('folder-x'); messages = [{ role: 'user', content: 'q' }];
      persistSession().then(() => { clearChat(); messages = [{ role: 'user', content: 'other' }]; return persistSession(); }); 0""")
    wait_for(lambda: page.run("saves.length > 0"), "the next chat to be saved")
    assert folders_of_the_saves(page, "other") == [""]


def test_a_chat_that_was_left_after_its_first_save_failed_is_saved_in_its_own_folder(page):
    page.run(FAILING_ONCE + """startChatInFolder('folder-x'); messages = [{ role: 'user', content: 'q' }]; const left = openChat();
      persistSession(left).then(() => { startChatInFolder('folder-y'); return persistSession(left); }); 0""")
    wait_for(lambda: page.run("saves.length > 0"), "the left chat to be saved")
    assert folders_of_the_saves(page, "q") == ["folder-x"]
    assert page.run("takePendingFolderId()") == "folder-y"


def test_a_chat_without_a_folder_never_takes_the_one_of_the_next_chat(page):
    page.run("""clearChat(); messages = [{ role: 'user', content: 'q' }]; const left = openChat();
      startChatInFolder('folder-y'); persistSession(left); 0""")
    wait_for(lambda: page.run("saves.length > 0"), "the left chat to be saved")
    assert folders_of_the_saves(page, "q") == [""]
    assert page.run("takePendingFolderId()") == "folder-y"


def test_opening_a_saved_chat_ends_the_choice_of_a_folder(page):
    page.run("""startChatInFolder('folder-x'); currentSessionId = 'old-chat'; onChatChanged();
      clearChat(); messages = [{ role: 'user', content: 'q' }]; persistSession(); 0""")
    wait_for(lambda: page.run("saves.length > 0"), "the chat to be saved")
    assert folders_of_the_saves(page, "q") == [""]


def test_a_saved_chat_never_carries_the_folder_chosen_for_a_new_one(page):
    assert page.run("startChatInFolder('folder-x'); openChat().folderId") == "folder-x"
    assert page.run("currentSessionId = 'old-chat'; openChat().folderId") == ""


HANGING_RELOAD = """const asked = window.fetch; window.fetch = (url, options = {}) => url !== '/api/chat/sessions/old-chat' || options.method
  ? asked(url, options) : new Promise((done, fail) => { window.reloading = true;
    if (options.signal) options.signal.addEventListener('abort', () => fail(new DOMException('gone', 'AbortError'))); }); 0"""


def test_stop_during_a_hanging_reload_and_an_instant_send_keep_the_partial_reply(page):
    page.run(HANGING_RELOAD)
    ask(page)
    tell(page, KEPT, {"delta": "secret first half"})
    page.run(ENDINGS["breaks off"])
    wait_for(lambda: page.run("!!window.reloading"), "the chat to be asked for again")
    page.run("els.stopBtn.click(); new Promise(done => setTimeout(() => { send('and now?'); done(); }, 0))")
    wait_for(lambda: page.run("saves.some(save => save.messages.length === 5)"), "the next question to be saved")
    kept = page.run("saves.at(-1).messages.map(message => [message.content, message.stopped === true])")
    assert kept[2:] == [["secret question", False], ["secret first half", True], ["and now?", False]]
    assert page.run("els.output.innerText.includes('secret first half')")


def watch_the_figures(page):
    page.run("""window.followed = 0; const follow = liveChatStats.follow; liveChatStats.follow = meter => { followed += 1; return follow(meter); };
      window.redrawn = 0; const again = rerenderAll; rerenderAll = () => { redrawn += 1; return again(); }; 0""")


def test_a_left_continuation_neither_moves_the_figures_nor_draws_the_new_chat_again(page):
    continue_the_reply(page)
    page.run("clearChat(); 0")
    watch_the_figures(page)
    tell(page, {"delta": " at last"})
    assert page.run("followed") == 0
    page.run(ENDINGS["finishes"])
    assert_the_new_chat_is_empty_and_free(page)
    assert page.run("redrawn") == 0
    assert saved_continuations(page) == [[f"/api/chat/sessions/{OLD}", ["before", CONTINUED + " at last"]]]


def test_after_a_left_continuation_the_status_tells_of_the_model_of_the_new_chat(page):
    page.run("Object.assign(models[1], { offline: true, health: { error_kind: 'timeout', last_checked: 1 } }); 0")
    continue_the_reply(page)
    page.run("clearChat(); els.modelList.value = 'other'; 0")
    page.run(ENDINGS["finishes"])
    assert_the_new_chat_is_empty_and_free(page)
    assert page.run("els.dot.className") == "dot error"


def test_a_chat_first_saved_during_a_continuation_is_not_made_a_second_time(page):
    page.run("currentSessionId = null; 0")
    continue_the_reply(page)
    page.run("persistSession()")
    page.run(ENDINGS["finishes"] + "; continuing")
    wait_for(lambda: page.run("saves.length === 2"), "the continuation to be saved")
    assert page.run("saves.map(save => save.url)") == [f"/api/chat/sessions/{NEW}"] * 2
    assert page.run("calls.filter(call => call.method === 'POST' && call.url === '/api/chat/sessions').length") == 1


DRAFTS = "JSON.stringify({ ...localStorage }).includes('secret')"


@pytest.mark.parametrize("is_temporary", [True, False])
def test_a_reload_brings_back_only_a_chat_that_may_be_kept(page, site, is_temporary):
    page.run(f"$('tempChatToggle').checked = {json.dumps(is_temporary)}; currentSessionId = null; messages = [];"
             "holds['POST /api/chat/sessions'] = new Promise(() => {}); 0")
    page.run("window.sending = send('secret question'); 0")
    wait_for(lambda: page.run("messages.length > 0"), "the message to be sent")
    assert page.run(DRAFTS) is not is_temporary
    page.run("messages = []; currentSessionId = null; restoreSession()")
    assert page.run("messages.map(message => message.content)") == ([] if is_temporary else ["secret question"])


def test_a_draft_kept_by_an_older_version_does_not_come_back(page):
    page.run("localStorage.setItem('sf_draft_messages', JSON.stringify([{ role: 'user', content: 'secret question' }]));"
             "messages = []; currentSessionId = null; restoreSession()")
    assert page.run("messages.length") == 0
    assert page.run(DRAFTS) is False
