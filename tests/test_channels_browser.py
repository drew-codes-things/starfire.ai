import base64
import json
import os
import socket
import sys
import threading

import pytest
import uvicorn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import security_headers
import static_files
import test_channels
import test_preview_browser
from test_channels import ANA, BEN, MODEL, PASSWORD, account, client_for, filled, made, said, texts
from test_preview_browser import STATIC, wait_for, write_certificate

pytestmark = [test_preview_browser.pytestmark, pytest.mark.usefixtures("unreadable_model_lists")]
app, endpoint, heard = test_channels.app, test_channels.endpoint, test_channels.heard
browser = test_preview_browser.browser
STANDS_STILL = ("!document.getAnimations().some(moving => moving.playState !== 'finished'"
                " && moving.effect.getComputedTiming().endTime !== Infinity)")
HOSTILE = "<img src=x onerror=window.hacked=1>"
ESCAPE, ENTER, TAB = ("Escape", 27), ("Enter", 13, "\r"), ("Tab", 9)


class LiveSite:

    def __init__(self, app, folder):
        security_headers.install(app, STATIC)
        app.mount("/", static_files.compressed_static(STATIC))
        cert, key = write_certificate(folder)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        self.url = f"https://127.0.0.1:{listener.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(app, ssl_certfile=cert, ssl_keyfile=key, log_level="critical",
                                                    timeout_graceful_shutdown=1))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [listener]}, daemon=True)
        self.thread.start()
        wait_for(lambda: self.server.started, "the test server")

    def close(self):
        self.server.should_exit = True
        self.thread.join(test_preview_browser.DEADLINE_SECONDS)


@pytest.fixture
def site(app, tmp_path_factory):
    running = LiveSite(app, tmp_path_factory.mktemp("cert"))
    yield running
    running.close()


@pytest.fixture
def ana(app, site):
    client = client_for(app, ANA)
    yield client
    client.__exit__(None, None, None)


def signed_in(browser, site, email):
    size(browser, 1280)
    browser.call("Page.navigate", url=site.url + "/login.html")
    wait_for(lambda: browser.run("document.readyState === 'complete' && location.pathname") == "/login.html", "the login page")
    assert browser.run(f"""fetch('/api/auth/login', {{
      method: 'POST', headers: {{ 'Content-Type': 'application/json', 'X-Starfire-Client': '1' }},
      body: JSON.stringify({json.dumps({"email": email, "password": PASSWORD})}),
    }}).then(answer => answer.status)""") == 200
    browser.call("Page.navigate", url=site.url + "/")
    wait_for(lambda: browser.run("document.readyState === 'complete' && typeof channelsView === 'object'"
                                 " && !!channelsView.news && channelsView.news.readyState === 1 && channelsView.pause !== null"), "the page")
    return browser


@pytest.fixture
def ben(ana, site, browser):
    yield signed_in(browser, site, BEN)
    browser.call("Page.navigate", url="about:blank")


def size(page, width):
    page.call("Emulation.setDeviceMetricsOverride", width=width, height=800, deviceScaleFactor=1, mobile=width < 500)


def shown(page):
    return page.run("[...document.querySelectorAll('#channelMessages .channel-words')].map(words => words.textContent.trim())")


def opened(page, channel):
    page.run("openChannels(); 0")
    wait_for(lambda: page.run(f"!!document.querySelector('[data-channel=\"{channel.rsplit('/', 1)[1]}\"]')"), "the channel")
    page.run(f"openChannel({json.dumps(channel.rsplit('/', 1)[1])})")


def test_news_arrive_without_a_reload_and_a_removed_person_sees_nothing_more(ana, ben):
    channel = made(ana, members=[BEN])
    said(ana, channel, "first")
    wait_for(lambda: ben.run("$('channelsBadge').hidden ? '' : $('channelsBadge').textContent") == "1", "the badge")
    opened(ben, channel)
    assert shown(ben) == ["first"]
    wait_for(lambda: ben.run("$('channelsBadge').hidden"), "the badge to go")
    said(ana, channel, HOSTILE)
    wait_for(lambda: shown(ben) == ["first", HOSTILE], "the second message")
    assert ben.run("$('channelsAnnouncer').textContent") == f"Ana: {HOSTILE}"
    assert ben.run("[document.querySelectorAll('#channelMessages img').length, typeof window.hacked]") == [0, "undefined"]
    ana.delete(f"{channel}/members/{account(BEN)}")
    wait_for(lambda: shown(ben) == [], "the channel to close")
    assert ben.run("[$('channelProblem').textContent, $('channelTalk').hidden, document.querySelectorAll('.channel-link').length]") == [
        "You are no longer in this channel.", True, 0]


def test_the_words_for_screen_readers_go_with_their_message(ana, ben):
    channel = made(ana, members=[BEN])
    opened(ben, channel)
    kept, message = said(ana, channel, "stays"), said(ana, channel, "taken back")
    wait_for(lambda: "taken back" in ben.run("$('channelsAnnouncer').textContent"), "the announcement")
    ana.delete(f"{channel}/messages/{message['id']}")
    wait_for(lambda: shown(ben) == ["stays"], "the message to go")
    assert ben.run("$('channelsAnnouncer').textContent") == ""
    said(ana, channel, "the last one")
    wait_for(lambda: ben.run("$('channelsAnnouncer').textContent") == "Ana: the last one", "the next announcement")
    ana.delete(f"{channel}/members/{account(BEN)}")
    wait_for(lambda: shown(ben) == [], "the channel to close")
    assert ben.run("$('channelsAnnouncer').textContent") == "" and kept


def edit(ana, message):
    return ana.patch(message, json={"text": "other words"})


def delete(ana, message):
    return ana.delete(message)


@pytest.mark.parametrize("in_details", [False, True])
@pytest.mark.parametrize("role_changes", [False, True])
@pytest.mark.parametrize("change", [edit, delete])
def test_announced_words_go_when_their_message_changes(ana, ben, change, role_changes, in_details):
    channel = made(ana, members=[BEN])
    opened(ben, channel)
    message = said(ana, channel, "a slip")
    wait_for(lambda: ben.run("$('channelsAnnouncer').textContent") == "Ana: a slip", "the announcement")
    if in_details:
        ben.run("openChannelDetails(); 0")
    if role_changes:
        reader = ana.post("/api/roles", json={"name": "Reader", "permissions": ["channels.use"]}).json()
        assert ana.patch(f"/api/auth/users/{account(BEN)}", json={"role": reader["id"]}).status_code == 200
    assert change(ana, f"{channel}/messages/{message['id']}").status_code == 200
    wait_for(lambda: ben.run("$('channelsAnnouncer').textContent") == "", "the words to go")
    assert ben.run("channelsView.mode") == ("details" if in_details else "talk")
    assert "a slip" not in ben.run("$('channelMessages').textContent")


def test_a_person_can_read_write_and_leave_with_the_keyboard(ana, ben):
    channel = made(ana, members=[BEN])
    said(ana, channel, "hello")
    wait_for(lambda: ben.run("!$('channelsBadge').hidden"), "the badge")
    ben.run("$('channelsBtn').focus(); 0")
    ben.press(*ENTER)
    for _ in range(3):
        ben.press(*TAB)
        if ben.run("document.activeElement.classList.contains('channel-link')"):
            break
    assert ben.run("document.activeElement.getAttribute('aria-label')") == "Plans, private, 1 unread"
    ben.press(*ENTER)
    wait_for(lambda: ben.run("document.activeElement.id") == "channelText", "the message field")
    ben.type("hi")
    ben.press(*ENTER)
    wait_for(lambda: texts(ana, channel) == ["hello", "hi"], "the message to arrive")
    wait_for(lambda: ben.run("$('channelText').value") == "", "the field to be emptied")
    ben.press(*ESCAPE)
    assert ben.run("[$('channelsModal').hidden, document.activeElement.id]") == [True, "channelsBtn"]


def test_what_was_missed_during_a_lost_connection_is_caught_up(ana, ben):
    channel = made(ana, members=[BEN])
    opened(ben, channel)
    ben.run("""stopFollowingChannels(); window.realFetch = window.fetch;
               window.fetch = async () => { throw new Error('connection lost'); }; 0""")
    wait_for(lambda: ben.run("channelsView.syncing === null"), "what was asked before the loss")
    root = said(ana, channel, "while away")
    said(ana, channel, "a reply", thread=root["id"])
    assert shown(ben) == []
    ben.run("window.fetch = realFetch; followChannels(); 0")
    wait_for(lambda: shown(ben) == ["while away"], "the missed message")
    assert ben.run("document.querySelector('[data-action=thread]').textContent") == "1 reply"


def test_a_message_that_could_not_be_sent_stays_and_is_sent_once(ana, ben):
    channel = made(ana, members=[BEN])
    opened(ben, channel)
    ben.run("""$('channelText').value = 'only once'; window.realFetch = window.fetch;
               window.fetch = async (address, sent = {}) => {
                 const answer = await realFetch(address, sent);
                 if (sent.method === 'POST') throw new Error('connection lost');
                 return answer;
               };
               submitChannelEditor(new Event('submit'))""")
    assert ben.run("[$('channelProblem').textContent, $('channelText').value]") == ["connection lost", "only once"]
    ben.run("window.fetch = realFetch; submitChannelEditor(new Event('submit'))")
    assert texts(ana, channel) == ["only once"] and ben.run("$('channelText').value") == ""


def test_sending_works_at_an_address_without_https(ana, ben):
    channel = made(ana, members=[BEN])
    opened(ben, channel)
    ben.run("""Object.defineProperty(crypto, 'randomUUID', { value: undefined });
               $('channelText').value = 'plain'; submitChannelEditor(new Event('submit'))""")
    assert texts(ana, channel) == ["plain"]


def test_an_owner_makes_a_channel_and_gives_it_a_model(ana, ben, endpoint, heard):
    role = ana.post("/api/roles", json={"name": "Host", "permissions": ["channels.use", "channels.create", "chat.use"]})
    ana.patch(f"/api/auth/users/{account(BEN)}", json={"role": role.json()["id"]})
    ben.run("openChannels(); 0")
    wait_for(lambda: ben.run("!$('channelsNewBtn').hidden"), "the button")
    ben.click("#channelsNewBtn")
    wait_for(lambda: ben.run("document.activeElement.id") == "dialogInput", "the question")
    ben.type("den")
    ben.press(*ENTER)
    wait_for(lambda: ben.run("channelsView.mode") == "details", "the details")
    ben.run(f"""models = [{{ id: {json.dumps(MODEL)}, endpoint_id: {json.dumps(endpoint.id)} }}]; fillChannelForm();
                $('channelModelSelect').selectedIndex = 1; $('channelModelSelect').dispatchEvent(new Event('change'));
                saveChannelForm(new Event('submit'))""")
    assert ben.run("[$('channelProblem').textContent, channelsView.channel.model_name]") == ["", "general-14b"]
    ben.run("openChannel(channelsView.channel.id)")
    ben.run("$('channelText').value = '@general-14b hi'; submitChannelEditor(new Event('submit'))")
    assert ben.run("$('channelProblem').textContent") == ""
    wait_for(lambda: shown(ben) == ["@general-14b hi", "a model's answer"], "the answer")
    assert "model, asked by Ben" in ben.run("document.querySelector('.channel-message.from-model').textContent")
    ben.run("openChannelDetails(); 0")
    ben.click("#channelDeleteBtn")
    wait_for(lambda: ben.run("document.activeElement.id") == "dialogOkBtn", "the question")
    ben.press(*ENTER)
    wait_for(lambda: ben.run("[channelsView.channel, channelsView.list.length]") == [None, 0], "the channel to go")


def test_a_long_channel_shows_older_messages_on_request(ana, ben):
    channel = made(ana, members=[BEN])
    filled(channel, 70)
    opened(ben, channel)
    assert len(shown(ben)) == 50 and shown(ben)[-1] == "m70"
    ben.run("showEarlierMessages()")
    assert shown(ben) == [f"m{number}" for number in range(1, 71)] and ben.run("$('channelEarlierBtn').hidden")


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 375])
def test_every_part_fits_the_screen(ana, ben, width, theme):
    channel = made(ana, "W" * 80, members=[BEN], topic="t" * 300)
    root = said(ana, channel, "x" * 400, documents=[{"name": "n" * 150, "text": "y" * 400}])
    ana.put(f"{channel}/moderators/{account(BEN)}")
    size(ben, width)
    ben.run(f"applyTheme('{theme}'); 0")
    opened(ben, channel)
    parts = {"talk": "0", "thread": f"openChannelThread({root['id']})", "details": "openChannelDetails()"}
    for part, step in parts.items():
        ben.run(step)
        wait_for(lambda: ben.run("$('channelTitle').textContent") != "Pick a channel", part)
        wait_for(lambda: ben.run(STANDS_STILL), "the animations to end")
        assert ben.run("[...document.querySelectorAll('#channelsModal, .channels-main, .channel-scroll, .channel-details, .channels-side')]"
                       ".filter(box => box.offsetParent && box.scrollWidth > box.clientWidth + 1).map(box => box.className)") == [], part
        assert ben.run("(box => box.right <= innerWidth && box.bottom <= innerHeight + 1)(document.querySelector('.channels-modal').getBoundingClientRect())")
        keep_picture(ben, f"{part}-{width}-{theme}")
    assert ben.run("$('channelOwnerFields').hidden")


def keep_picture(page, name):
    folder = os.environ.get("STARFIRE_TEST_PICTURES")
    if folder:
        with open(os.path.join(folder, f"{name}.png"), "wb") as picture:
            picture.write(base64.b64decode(page.call("Page.captureScreenshot")["data"]))
