import random

import pytest

import auth_routes
import test_auth
import test_channels
import writable_text
from auth import UNUSED_HASH, AccountError
from test_auth import setup_body
from test_channels import BEN, PASSWORD, account
from test_half_characters_in_accounts import accounts_file, with_stored
from time_limit import processor_time_of_at_most
from writable_text import holds_unseen, without_unseen

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
app, clients = test_channels.app, test_channels.clients
users, sessions, setup_client = test_auth.users, test_auth.sessions, test_auth.setup_client
UNSEEN = ["a\u202eb", "a\u200bb", "a\x00b", "a\x07b", "a\nb", "a\u2066b", "\ufeffab", "a\u3164b"]
NEW = {"email": "eve@example.com", "name": "Eve", "password": PASSWORD}


@pytest.mark.parametrize("name", UNSEEN)
def test_no_new_name_holds_what_nobody_sees(clients, name):
    ana = clients[0]
    before = accounts_file().read_bytes()
    for answer in (ana.post("/api/auth/users", json={**NEW, "name": name}),
                   ana.patch(f"/api/auth/users/{account(BEN)}", json={"name": name})):
        assert answer.status_code == 400 and "nobody sees" in answer.json()["detail"]
    assert accounts_file().read_bytes() == before


def test_an_address_that_would_become_the_name_is_checked_too(clients):
    answer = clients[0].post("/api/auth/users", json={**NEW, "name": "", "email": "e\u202eve@example.com"})
    assert answer.status_code == 400 and "nobody sees" in answer.json()["detail"]


@pytest.mark.parametrize("name", UNSEEN)
def test_the_first_account_takes_no_such_name_either(setup_client, users, name):
    assert setup_client.post("/api/auth/setup", json=setup_body(name=name)).status_code == 400
    assert not users.has_users()


@pytest.mark.parametrize("name", ["Zo\u00eb O'Brien", "\u674e\u96f7", "Ana \U0001f389", "Ben", "Ana"])
def test_ordinary_and_taken_names_are_accepted(clients, name):
    assert clients[0].patch(f"/api/auth/users/{account(BEN)}", json={"name": name}).status_code == 200


def test_an_existing_name_of_that_kind_keeps_working(app, clients):
    with_stored(BEN, name="a\u202eb")
    assert clients[0].patch(f"/api/auth/users/{account(BEN)}", json={"disabled": False}).status_code == 200
    assert test_channels.client_for(app, BEN).get("/api/auth/me").json()["name"] == "a\u202eb"
    with pytest.raises(AccountError):
        auth_routes.users.update(account(BEN), name="a\u202eb")


@pytest.mark.parametrize("email", ["an\u200ba@example.com", "a\u202eb@example.com", "a\x00b@example.com"])
def test_no_new_address_holds_what_nobody_sees(clients, email):
    before = accounts_file().read_bytes()
    answer = clients[0].post("/api/auth/users", json={**NEW, "email": email})
    assert answer.status_code == 400 and "nobody sees" in answer.json()["detail"]
    assert accounts_file().read_bytes() == before


@pytest.mark.parametrize("name", ["Ana", ""])
def test_the_first_account_takes_no_such_address(setup_client, users, name):
    body = setup_body(name=name, email="an\u200ba@example.com")
    answer = setup_client.post("/api/auth/setup", json=body)
    assert answer.status_code == 400 and "nobody sees" in answer.json()["detail"]
    assert not users.has_users()


def test_an_old_address_of_that_kind_signs_in_but_does_not_become_the_name(app, clients):
    old = "be\u200bn@example.com"
    with_stored(BEN, email=old)
    assert test_channels.client_for(app, old).get("/api/auth/me").status_code == 200
    ben = auth_routes.users.find_by_email(old).id
    answer = clients[0].patch(f"/api/auth/users/{ben}", json={"name": ""})
    assert answer.status_code == 400 and "nobody sees" in answer.json()["detail"]
    assert auth_routes.users.find_by_id(ben).name == "Ben"


@pytest.mark.parametrize("name", ["\U0001f468\u200d\U0001f469\u200d\U0001f467", "Ana \U0001f9d1\u200d\U0001f4bb"])
def test_a_joined_emoji_is_named_as_the_reason(clients, name):
    answer = clients[0].patch(f"/api/auth/users/{account(BEN)}", json={"name": name})
    assert answer.status_code == 400 and "joined emoji cannot be used" in answer.json()["detail"]


@pytest.mark.parametrize("name", ["a\u200db", "\U0001f468\u200d\U0001f469\u202e", "\U0001f468\u200d"])
def test_other_hidden_characters_are_not_called_joined_emoji(clients, name):
    answer = clients[0].patch(f"/api/auth/users/{account(BEN)}", json={"name": name})
    assert answer.status_code == 400 and "nobody sees" in answer.json()["detail"]


def one_mark_a_round(name):
    while holds_unseen(name):
        spaced = (" " if character.isspace() else character for character in name
                  if character.isspace() or not writable_text._is_unseen(character))
        name = writable_text.UNSEEN_MARK.sub("", "".join(spaced))
    return name


def test_a_cleaned_name_is_the_one_that_removing_round_by_round_gives():
    pieces = ["a", "\u00eb", "\u674e", "7", "_", " ", "\u00a0", "\u2028", "\n", "\ufe0f", "\ufe0e", "\u034f", "\u200d", "\u200b",
              "\u3164", "\U0001f468", "\u2764", "\U000e0101", "\ud800", "\u0301"]
    chance = random.Random(35)
    for _ in range(20000):
        name = "".join(chance.choices(pieces, k=chance.randint(0, 9)))
        assert without_unseen(name) == one_mark_a_round(name)


@pytest.mark.parametrize("name", ["a" + "\ufe0f" * 100_000, "a\u200b\ufe0f" * 50_000, "\u200b" * 100_000])
def test_a_very_long_name_is_cleaned_at_once(name):
    with processor_time_of_at_most(5):
        cleaned = without_unseen(name)
    assert set(cleaned) <= {"a"}


def test_an_old_address_with_hidden_characters_can_be_brought_in_again(clients):
    old = "be\u200bn@example.com"
    with_stored(BEN, email=old)
    before = auth_routes.users.find_by_email(old)
    again = auth_routes.users.upsert(old, "Ben again", before.role, UNUSED_HASH)
    assert (again.id, again.name) == (before.id, "Ben again")
    with pytest.raises(AccountError):
        auth_routes.users.upsert("e\u200bve@example.com", "Eve", "user", UNUSED_HASH)
