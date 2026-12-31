import pytest

import test_channels
from test_channels import BEN, account
from test_half_characters_in_accounts import accounts_file
from writable_text import WRONG_FORM

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
app, clients = test_channels.app, test_channels.clients


@pytest.mark.parametrize("method, path", [
    ("POST", "/api/auth/users/{}/password"), ("PATCH", "/api/auth/users/{}"),
    ("PUT", "/api/auth/ownerless-channels/{}/owner")])
@pytest.mark.parametrize("content, kind", [
    (b'{"password": NaN, "role": NaN, "account": NaN}', "application/json"),
    (b'{"password": 1, "name": Infinity, "account": 1}', "application/json"),
    (b"[" * 3000 + b"]" * 3000, "application/json"), (b"\xff\xfe", "text/plain"), (b"[]", "application/json")])
def test_a_body_of_the_wrong_form_is_told_so(clients, method, path, content, kind):
    before = accounts_file().read_bytes()
    answer = clients[0].request(method, path.format(account(BEN)), content=content, headers={"Content-Type": kind})
    assert (answer.status_code, answer.json()["detail"]) == (400, WRONG_FORM)
    assert accounts_file().read_bytes() == before


@pytest.mark.parametrize("method, path", [("POST", "/api/auth/users"), ("DELETE", "/api/auth/users/{}")])
@pytest.mark.parametrize("content, kind", [
    (b'{"email": NaN, "channels": NaN}', "application/json"), (b'{"email": 1, "channels": 1}', "application/json"),
    (b"[" * 3000 + b"]" * 3000, "application/json"), (b"\xff\xfe", "text/plain"), (b"[1]", "application/json")])
def test_an_account_is_neither_made_nor_deleted_on_a_body_of_the_wrong_form(clients, method, path, content, kind):
    before = accounts_file().read_bytes()
    answer = clients[0].request(method, path.format(account(BEN)), content=content, headers={"Content-Type": kind})
    assert (answer.status_code, answer.json()["detail"]) == (400, WRONG_FORM)
    assert accounts_file().read_bytes() == before


@pytest.mark.parametrize("body", [{}, {"account": "x"}, {"name": None, "role": None, "disabled": None}])
def test_a_change_that_names_nothing_to_change_is_told_so(clients, body):
    answer = clients[0].patch(f"/api/auth/users/{account(BEN)}", json=body)
    assert (answer.status_code, answer.json()["detail"]) == (400, WRONG_FORM)
