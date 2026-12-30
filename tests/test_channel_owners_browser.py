import json

import pytest

import auth_routes
import test_channels_browser as pages
from test_channel_owners import disabled
from test_channels import ANA, BEN, CAM, DEE, account, client_for, made, said, stored
from test_channels_browser import ENTER, HOSTILE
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
