import logging

import pytest

import test_channels
from test_channels import ANA, BEN, account
from test_half_characters_in_accounts import with_stored

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
app, clients = test_channels.app, test_channels.clients


def renames_logged(caplog):
    return [line.getMessage() for line in caplog.records if "renamed account" in line.getMessage()]


def test_a_rename_is_written_to_the_log_of_admin_actions(clients, caplog):
    ana = clients[0]
    caplog.set_level(logging.INFO, logger="access")
    assert ana.patch(f"/api/auth/users/{account(BEN)}", json={"name": "Bo"}).status_code == 200
    assert renames_logged(caplog) == [f"audit: {account(ANA)} renamed account {account(BEN)} from 'Ben' to 'Bo'"]
    caplog.clear()
    assert ana.patch(f"/api/auth/users/{account(BEN)}", json={"name": "Bo", "disabled": False}).status_code == 200
    assert renames_logged(caplog) == []


@pytest.mark.parametrize("length, shown", [(256, repr("x" * 256)), (100_000, f"{'x' * 256!r} (cut)")])
def test_a_very_long_old_name_is_cut_in_the_log_and_says_so(clients, caplog, length, shown):
    with_stored(BEN, name="x" * length)
    caplog.set_level(logging.INFO, logger="access")
    assert clients[0].patch(f"/api/auth/users/{account(BEN)}", json={"name": "Bo"}).status_code == 200
    assert renames_logged(caplog) == [f"audit: {account(ANA)} renamed account {account(BEN)} from {shown} to 'Bo'"]


def test_an_old_name_cannot_start_a_line_of_its_own_in_the_log(clients, caplog):
    with_stored(BEN, name="Ben\naudit: forged")
    caplog.set_level(logging.INFO, logger="access")
    assert clients[0].patch(f"/api/auth/users/{account(BEN)}", json={"name": "Bo"}).status_code == 200
    [line] = renames_logged(caplog)
    assert "\n" not in line and "from 'Ben\\naudit: forged' to 'Bo'" in line
