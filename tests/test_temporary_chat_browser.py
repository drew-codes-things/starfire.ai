import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_preview_browser
from test_new_chat_browser import SERVER
from test_preview_browser import load_chat, wait_for

pytestmark = test_preview_browser.pytestmark
site = test_preview_browser.site
browser = test_preview_browser.browser
FILES = """
  const answerOfTheServer = window.fetch;
  window.fetch = async (url, init = {}) => {
    if (!(init.body instanceof FormData)) return answerOfTheServer(url, init);
    calls.push({ url, method: init.method, sent: Object.fromEntries([...init.body].filter(([name]) => name !== 'file')) });
    const body = url.endsWith('/read') ? { filename: 'plan.pdf', text: 'the plan', truncated: false } : { id: 'f1', kind: 'image', name: 'a.png' };
    return new Response(JSON.stringify(body));
  };
  const attach = (name, type) => addAttachmentFiles([new File(['x'], name, { type })]);
  const sentTo = (url, method = 'POST') => calls.filter(call => call.url.startsWith(url) && call.method === method);
  const ended = () => sentTo('/api/chat/temporary/', 'DELETE').map(call => call.url.split('/').pop());
  const switchTemporary = on => { $('tempChatToggle').checked = on; $('tempChatToggle').dispatchEvent(new Event('change')); };
  0
"""
LEAVING = "window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: %s })); 0"
TEMPORARY = "switchTemporary(true); 0"
SIDE = "startSideChat(''); 0"


@pytest.fixture
def page(site, browser):
    page = load_chat(site, browser)
    page.run(SERVER)
    page.run(FILES)
    return page


def attach_a_picture(page):
    return page.run("attach('a.png', 'image/png').then(() => sentTo('/api/attachments').at(-1).sent.temporary_chat || '')")


def ask(page, extra="{}"):
    page.run(f"window.tell = null; window.sending = send('secret question', undefined, {extra}); 0")
    wait_for(lambda: page.run("!!window.tell"), "the reply to start")
    page.run("tell({ delta: 'an answer' }); tell({ done: true }); finishReply(); window.sending.then(() => 0)")
    return page.run("sentTo('/api/chat_stream').at(-1).sent")


@pytest.mark.parametrize("opened, closed", [
    (TEMPORARY, "switchTemporary(false); 0"), (TEMPORARY, "$('newChatBtn').click(); 0"), (TEMPORARY, "openSession('old-chat').then(() => 0)"),
    (TEMPORARY, LEAVING % "false"), (SIDE, "leaveSideChat(); 0"), (SIDE, "clearChat(); 0"), (SIDE, LEAVING % "false")])
def test_a_private_chat_has_one_name_and_ends_it_when_it_is_closed(page, opened, closed):
    page.run(opened)
    uploaded = attach_a_picture(page)
    sent = ask(page, "takeComposerExtras('').extra")
    assert len(uploaded) == 32 and sent["temporary_chat"] == uploaded and sent["temporary_attachments"] == ["f1"]
    attach_a_picture(page)
    assert page.run("ended()") == []
    page.run(closed)
    assert page.run("ended()") == [uploaded]
    assert page.run("attachments.length") == 0
    page.run(closed)
    assert page.run("ended()") == [uploaded]


def test_the_next_private_chat_has_another_name(page):
    page.run(TEMPORARY)
    first = ask(page)["temporary_chat"]
    page.run("clearChat(); 0")
    second = ask(page)["temporary_chat"]
    assert first != second and page.run("ended()") == [first]


def test_a_side_chat_of_a_temporary_chat_does_not_end_it(page):
    page.run(TEMPORARY)
    outer = ask(page)["temporary_chat"]
    page.run(SIDE)
    inner = ask(page)["temporary_chat"]
    page.run("leaveSideChat(); 0")
    assert inner != outer and page.run("ended()") == [inner]
    assert ask(page)["temporary_chat"] == outer


def test_a_page_the_browser_keeps_for_going_back_keeps_its_chat(page):
    page.run(TEMPORARY)
    ask(page)
    page.run(LEAVING % "true")
    assert page.run("ended()") == []


def test_a_private_chat_that_sent_nothing_asks_for_nothing(page):
    page.run(TEMPORARY)
    page.run("clearChat(); 0")
    assert page.run("ended()") == []


def test_a_saved_chat_keeps_its_files_and_names_no_private_chat(page):
    assert attach_a_picture(page) == ""
    sent = ask(page, "takeComposerExtras('').extra")
    assert "temporary_chat" not in sent and "temporary_attachments" not in sent
    attach_a_picture(page)
    page.run("clearChat(); 0")
    assert page.run("ended()") == [] and page.run("attachments.length") == 1


def test_going_on_with_a_reply_and_helper_requests_name_the_private_chat(page):
    page.run(TEMPORARY)
    name = ask(page)["temporary_chat"]
    page.run("window.tell = null; window.going = continueResponse(1); 0")
    wait_for(lambda: page.run("!!window.tell"), "the reply to go on")
    page.run("tell({ done: true }); finishReply(); window.going.then(() => 0)")
    page.run("askHelper(models[0], 'p', []).then(() => requestCodeFix(models[0], { lang: 'js', code: 'x', fenceLine: '', closeLine: '' }, {}))"
             ".then(() => 0)")
    assert page.run("sentTo('/api/chat_stream').at(-1).sent.temporary_chat") == name
    assert page.run("sentTo('/api/quick-complete').map(call => call.sent.temporary_chat)") == [name, name]


@pytest.mark.parametrize("opened, address", [(TEMPORARY, "/api/documents/read"), (SIDE, "/api/documents/read"), ("0", "/api/documents")])
def test_a_pdf_joins_knowledge_only_in_a_saved_chat(page, opened, address):
    page.run(opened)
    page.run("attach('plan.pdf', 'application/pdf').then(() => 0)")
    assert page.run("calls.filter(call => call.url.startsWith('/api/documents') && call.method === 'POST').map(call => call.url)") == [address]
    if opened != "0":
        assert page.run("[attachments[0].text, attachments[0].note]") == ["the plan", "read, not kept"]


def test_the_browser_does_not_bring_back_what_was_typed_in_a_private_chat(page):
    typed = "els.input.autocomplete"
    assert page.run("$('tempChatToggle').autocomplete") == "off"
    assert page.run(typed) != "off"
    for opened, closed in ((TEMPORARY, "switchTemporary(false); 0"), (SIDE, "leaveSideChat(); 0"), (SIDE, "clearChat(); 0")):
        page.run(opened)
        assert page.run(typed) == "off"
        page.run(closed)
        assert page.run(typed) != "off"


def test_the_card_says_that_an_approved_save_stays(page):
    page.run("renderShellApprovalCard({ pending_id: 'p1', tool: 'manage_notes', command: '{}', temporary: true }); 0")
    assert "stays after this temporary chat" in page.run("els.output.innerText")
    page.run("renderShellApprovalCard({ pending_id: 'p2', tool: 'manage_notes', command: '{}' }); 0")
    assert page.run("els.output.innerText.split('stays after this temporary chat').length") == 2


SLOW_UPLOADS = """
  const answerOfUploads = window.fetch;
  window.uploads = [];
  window.fetch = async (url, init = {}) => {
    const answer = await answerOfUploads(url, init);
    if (init.body instanceof FormData) await new Promise(done => uploads.push(done));
    return answer;
  };
  0
"""
TWO_PICTURES = "window.adding = addAttachmentFiles(['a.png', 'b.png'].map(name => new File(['x'], name, { type: 'image/png' }))); 0"


@pytest.mark.parametrize("opened, closed", [(TEMPORARY, "switchTemporary(false); 0"), (SIDE, "leaveSideChat(); 0"),
                                            (TEMPORARY, "openSession('old-chat').then(() => 0)")])
def test_pictures_still_being_uploaded_do_not_follow_into_the_next_chat(page, opened, closed):
    page.run(SLOW_UPLOADS)
    page.run(opened)
    page.run(TWO_PICTURES)
    wait_for(lambda: page.run("uploads.length") == 1, "the first upload")
    name = page.run("sentTo('/api/attachments')[0].sent.temporary_chat")
    page.run(closed)
    page.run("uploads.forEach(done => done()); 0")
    page.run("new Promise(done => setTimeout(done, 100)).then(() => { uploads.forEach(done => done()); return 0; })")
    page.run("adding.then(() => 0)")
    assert page.run("[attachments.length, $('attachChips').children.length]") == [0, 0]
    assert page.run("sentTo('/api/attachments').length") == 1
    assert page.run("ended()") == [name, name]


def test_pictures_dropped_in_a_saved_chat_all_arrive(page):
    page.run(TWO_PICTURES)
    page.run("adding.then(() => 0)")
    assert page.run("attachments.map(a => a.status)") == ["ready", "ready"] and page.run("ended()") == []


def test_a_file_that_is_gone_is_told_once_and_left_out_from_then_on(page):
    page.run(TEMPORARY)
    attach_a_picture(page)
    ask(page, "takeComposerExtras('').extra")
    page.run("window.tell = null; window.sending = send('go on'); 0")
    wait_for(lambda: page.run("!!window.tell"), "the reply to start")
    page.run("tell({ files_gone: ['f1'] }); tell({ delta: 'an answer' }); tell({ done: true }); finishReply(); window.sending.then(() => 0)")
    told = "els.output.innerText.split('a.png is no longer kept').length - 1"
    assert page.run(told) == 1
    sent = ask(page)
    assert not any("attachments" in message for message in sent["messages"])
    assert page.run(told) == 1
    assert page.run("messages[0].files") == ["a.png"]
