import json

import pytest

import auth_routes
import test_channels_browser as pages
from config import config
from role_store import RoleStore
from test_channel_owners import disabled
from test_channels import ANA, BEN, CAM, DEE, account, client_for, made, said, stored
from test_channels_browser import ENTER, ESCAPE, HOSTILE
from test_preview_browser import wait_for

pytestmark = pages.pytestmark
app, site, browser = pages.app, pages.site, pages.browser


@pytest.fixture
def clients(app, site):
    opened = [client_for(app, email) for email in (ANA, DEE)]
    yield opened
    for client in opened:
        client.__exit__(None, None, None)


@pytest.fixture
def admin(clients, site, browser):
    yield pages.signed_in(browser, site, ANA)
    browser.call("Page.navigate", url="about:blank")


def opened_accounts(page):
    page.run("openSettings('accounts'); 0")
    wait_for(lambda: page.run("document.querySelectorAll('#accountList > li').length") == 4, "the accounts")


def answered(page, title):
    wait_for(lambda: page.run("document.activeElement.id") == "dialogOkBtn", "the question")
    assert page.run("$('dialogTitle').textContent") == title
    page.press(*ENTER)


def button(place, label):
    return f"[...document.querySelectorAll({json.dumps(place + ' button')})].find(held => held.textContent === {json.dumps(label)})"


def choose(page, place, label):
    page.run(f"""(select => {{
      select.value = [...select.options].find(option => option.text === {json.dumps(label)}).value;
      select.dispatchEvent(new Event('change', {{ bubbles: true }}));
    }})(document.querySelector({json.dumps(place)})); 0""")


def test_an_admin_gives_and_deletes_channels_whose_owner_cannot_act(clients, admin):
    ana, dee = clients
    given, ended = made(dee, HOSTILE, members=[BEN]), made(dee, "Quiet")
    said(dee, given, "a private word")
    disabled(ana, DEE)
    opened_accounts(admin)
    rows = "[...document.querySelectorAll('#ownerlessChannels > li')].map(row => row.textContent)"
    wait_for(lambda: len(admin.run(rows)) == 2, "the channels")
    shown = " ".join(admin.run(rows))
    assert HOSTILE in shown and "members Ben, dee" in shown and "last used" in shown and "a private word" not in shown
    assert admin.run("typeof window.hacked") == "undefined"
    shared = f"#ownerlessChannels > li:nth-child({1 if HOSTILE in admin.run(rows)[0] else 2})"
    assert admin.run(f"{button(shared, 'make owner')}.disabled")
    choose(admin, f"{shared} select", f"give to Ben ({BEN})")
    admin.run(f"{button(shared, 'make owner')}.click()")
    answered(admin, f"Make Ben the owner of {HOSTILE}?")
    wait_for(lambda: len(admin.run(rows)) == 1, "the channel to be given")
    assert stored(given)["owner"] == account(BEN)
    admin.run(f"{button('#ownerlessChannels', 'delete channel')}.click()")
    answered(admin, "Delete the channel Quiet?")
    wait_for(lambda: admin.run("$('ownerlessChannelsNote').textContent") == "Every channel has an active owner.", "the list to empty")
    assert ana.get(ended).status_code == 404


def test_deleting_an_account_asks_what_happens_to_each_channel(clients, admin):
    _, dee = clients
    given = made(dee, "Given", members=[BEN])
    made(dee, "Ended", members=[CAM])
    opened_accounts(admin)
    row = "#accountList > li:nth-child(4)"
    admin.run(f"document.querySelector('{row} .endpoint-remove').click()")
    answered(admin, f"delete {DEE}?")
    wait_for(lambda: admin.run("document.querySelectorAll('.channel-settling select').length") == 2, "the choices")
    assert '"Given"' in admin.run("$('accountFormResult').textContent")
    order = admin.run("[...document.querySelectorAll('.channel-settling .endpoint-label')].map(label => label.textContent.split(' ')[0])")
    choose(admin, f".channel-settling > li:nth-child({order.index('Given') + 1}) select", f"give to Ben ({BEN})")
    assert admin.run(f"{button('.channel-settling', 'delete account')}.disabled")
    choose(admin, f".channel-settling > li:nth-child({order.index('Ended') + 1}) select", "delete with it")
    admin.run(f"{button('.channel-settling', 'delete account')}.click()")
    answered(admin, f"delete {DEE}?")
    wait_for(lambda: admin.run("$('accountFormResult').textContent") == f"{DEE} deleted", "the deletion")
    assert auth_routes.users.find_by_email(DEE) is None and stored(given)["owner"] == account(BEN)


def test_an_admin_puts_the_name_of_an_account_right(clients, admin):
    opened_accounts(admin)
    row = "#accountList > li:nth-child(2)"
    admin.run(f"{button(row, 'rename')}.click()")
    wait_for(lambda: admin.run("document.activeElement.id") == "dialogInput", "the question")
    assert admin.run("$('dialogTitle').textContent") == f"new name for {BEN}" and admin.run("$('dialogInput').value") == "Ben"
    admin.run(f"$('dialogInput').value = {json.dumps(HOSTILE)}; $('dialogOkBtn').click()")
    wait_for(lambda: admin.run("$('accountFormResult').textContent") == f"{BEN} is now called {HOSTILE}", "the new name")
    wait_for(lambda: HOSTILE in (admin.run(f"document.querySelector('{row}')?.textContent") or ""), "the list")
    assert auth_routes.users.find_by_email(BEN).name == HOSTILE and admin.run("typeof window.hacked") == "undefined"


@pytest.mark.parametrize("width", [1280, 375])
def test_the_choices_fit_the_screen(clients, admin, width):
    ana, dee = clients
    made(dee, "W" * 80, members=[BEN])
    pages.size(admin, width)
    opened_accounts(admin)
    admin.run("document.querySelector('#accountList > li:nth-child(4) .endpoint-remove').click()")
    answered(admin, f"delete {DEE}?")
    wait_for(lambda: admin.run("!!document.querySelector('.channel-settling select')"), "the choices")
    disabled(ana, DEE)
    admin.run("refreshOwnerlessChannels()")
    boxes = "#accountList, .channel-settling, #ownerlessChannels, #accountList li, #ownerlessChannels li"
    assert admin.run("document.querySelectorAll('#ownerlessChannels li').length") == 1
    assert admin.run(f"[...document.querySelectorAll('{boxes}')].filter(box => box.scrollWidth > box.clientWidth + 1).length") == 0


def test_an_admin_who_renames_themself_sees_the_new_name_at_once(clients, admin):
    opened_accounts(admin)
    admin.run(f"{button('#accountList > li:nth-child(1)', 'rename')}.click()")
    wait_for(lambda: admin.run("document.activeElement.id") == "dialogInput", "the question")
    admin.run("$('dialogInput').value = 'Anabel'; $('dialogOkBtn').click()")
    wait_for(lambda: admin.run("$('accountName').textContent") == "Anabel", "the new name in the sidebar")
    assert admin.run("$('accountAvatar').textContent") == "A" and admin.run("currentUser.name") == "Anabel"


def test_a_cancelled_rename_sends_nothing(clients, admin):
    opened_accounts(admin)
    admin.run("""(passOn => { window.sent = [];
      window.fetch = (address, init = {}) => { window.sent.push(init.method || 'GET'); return passOn(address, init); };
    })(window.fetch); 0""")
    admin.run(f"{button('#accountList > li:nth-child(2)', 'rename')}.click()")
    wait_for(lambda: admin.run("document.activeElement.id") == "dialogInput", "the question")
    admin.press(*ESCAPE)
    wait_for(lambda: not admin.run("$('dialogInput').offsetParent"), "the question to close")
    assert "PATCH" not in admin.run("window.sent") and admin.run("$('accountFormResult').textContent") == ""


def test_who_may_not_change_an_account_cannot_rename_it(clients, site, browser):
    helper = RoleStore(config.data_dir).add("Helper", ["accounts.manage", "channels.use"])
    auth_routes.users.update(account(BEN), role=helper.id)
    page = pages.signed_in(browser, site, BEN)
    opened_accounts(page)
    disabled_buttons = "[...document.querySelectorAll('#accountList .account-rename')].map(held => held.disabled)"
    assert page.run(disabled_buttons) == [True, False, True, True]
    browser.call("Page.navigate", url="about:blank")


def test_an_admin_sees_sign_in_names_where_members_are_chosen(clients, admin):
    ana = clients[0]
    channel = made(ana, "Plans", members=[BEN])
    auth_routes.users.update(account(CAM), name="Ben")
    pages.opened(admin, channel)
    wait_for(lambda: admin.run("!$('channelDetailsBtn').hidden"), "the channel to open")
    admin.run("$('channelDetailsBtn').click()")
    people = "[...document.querySelectorAll('#{} .channel-person')].map(name => name.textContent)"
    wait_for(lambda: f"Ben ({BEN})" in admin.run(people.format("channelPeople")), "the members")
    wait_for(lambda: f"Ben ({CAM})" in admin.run(people.format("channelCandidates")), "the candidates")


def test_others_see_no_sign_in_names_where_members_are_chosen(clients, site, browser):
    ana = clients[0]
    channel = made(ana, "Plans", members=[BEN])
    assert ana.put(f"{channel}/moderators/{account(BEN)}").status_code == 200
    page = pages.signed_in(browser, site, BEN)
    pages.opened(page, channel)
    wait_for(lambda: page.run("!$('channelDetailsBtn').hidden"), "the channel to open")
    page.run("""(passOn => { window.asked = [];
      window.fetch = (address, init) => { window.asked.push(String(address)); return passOn(address, init); };
    })(window.fetch); 0""")
    page.run("$('channelDetailsBtn').click()")
    wait_for(lambda: page.run("document.querySelectorAll('#channelCandidates .channel-person').length") > 0, "the candidates")
    assert "@example.com" not in page.run("$('channelPeople').textContent + $('channelCandidates').textContent")
    assert not [address for address in page.run("window.asked") if address.startswith("/api/auth/users")]
    assert page.run("$('channelProblem').textContent") == ""
    browser.call("Page.navigate", url="about:blank")
