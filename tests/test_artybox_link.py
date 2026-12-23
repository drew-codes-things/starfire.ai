import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import artybox_link
import test_auto_model_routes
from test_auto_model_routes import login

SETTINGS = "/api/artybox"


served_app = test_auto_model_routes.app


@pytest.fixture
def app(served_app):
    served_app.include_router(artybox_link.router)
    return served_app


def test_the_address_is_empty_until_an_admin_sets_it(app):
    assert login(app, "sam@example.com").get(SETTINGS).json() == {"address": ""}
    saved = login(app, "admin@example.com").put(SETTINGS, json={"address": " https://artybox.example:8443/box "})
    assert saved.json() == {"address": "https://artybox.example:8443/box"}
    assert login(app, "sam@example.com").get(SETTINGS).json() == saved.json()


def test_an_ordinary_account_cannot_change_the_address(app):
    assert login(app, "sam@example.com").put(SETTINGS, json={"address": "https://other.example"}).status_code == 403
    assert login(app, "sam@example.com").get(SETTINGS).json() == {"address": ""}


def test_an_empty_address_takes_the_button_away_again(app):
    admin = login(app, "admin@example.com")
    admin.put(SETTINGS, json={"address": "http://192.168.77.60:3000"})
    assert admin.put(SETTINGS, json={"address": "  "}).json() == {"address": ""}


@pytest.mark.parametrize("address", [
    "javascript:alert(1)", "ftp://artybox.example", "artybox.example", "https://", "https://sam:pw@artybox.example",
    "https://@artybox.example", "https://artybox.example/?a=1", "https://artybox.example/?", "https://artybox.example/#x",
    "https://artybox.example/#", "https://arty box.example", "https://artybox.example:99999", "https://a.example\\@b.example",
    "https://a.example/\u202ex", "https://a.example/" + "x" * 600])
def test_an_address_that_is_not_a_plain_web_address_is_refused_and_the_old_one_stays(app, address):
    admin = login(app, "admin@example.com")
    admin.put(SETTINGS, json={"address": "https://artybox.example"})
    refused = admin.put(SETTINGS, json={"address": address})
    assert refused.status_code == 400 and refused.json()["detail"] == artybox_link.NOT_AN_ADDRESS
    assert admin.get(SETTINGS).json() == {"address": "https://artybox.example"}


@pytest.mark.parametrize("address", [
    "https://%zz/", "https://%61.example/", "https://a.256/", "http://1.2.3.4.5/", "https://xn--a/", "https://a^b.example/",
    "https://[v1.a]/", "https://[fe80::1%25eth0]/", "https://a..example/"])
def test_an_address_that_a_browser_cannot_open_is_refused_and_the_settings_say_so(app, address):
    refused = login(app, "admin@example.com").put(SETTINGS, json={"address": address})
    assert refused.status_code == 400 and refused.json()["detail"] == artybox_link.NOT_OPENED_BY_A_BROWSER


@pytest.mark.parametrize("address", [
    "http://box", "http://nas_box:3000", "https://b\u00fccher.example/", "https://xn--bcher-kva.example/", "http://[::1]:3000/",
    "http://127.0.0.1:3000/", "https://artybox.example./box/%zz", "HTTPS://ArtyBox.Example"])
def test_an_address_that_a_browser_can_open_is_taken(address):
    assert artybox_link.checked_address(address) == address


def test_a_wrong_address_written_into_the_file_by_hand_is_not_given_out(tmp_path):
    (tmp_path / artybox_link.SETTINGS_FILE).write_text('{"address": "javascript:alert(1)"}')
    assert artybox_link.ArtyBoxLink(str(tmp_path)).address() == ""
