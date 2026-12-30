import json
import logging
import shutil
import threading
from pathlib import Path

import pytest

import account_creation
import auth_routes
import channel_live
import channel_owners
import channel_routes
import server
import test_channels
import user_data
from channel_store import ChannelStore
from config import config
from test_channels import (ANA, BEN, CAM, DEE, PNG, account, always, client_for, filled, made, reader_of, remove_from, said,
                           stored, texts, upload, written_without)

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
app, clients = test_channels.app, test_channels.clients
OWNERLESS = "/api/auth/ownerless-channels"


def id_of(channel):
    return channel.rsplit("/", 1)[-1]


def disabled(ana, email, is_disabled=True):
    assert ana.patch(f"/api/auth/users/{account(email)}", json={"disabled": is_disabled}).status_code == 200


def deleted(ana, email, **channels):
    return ana.request("DELETE", f"/api/auth/users/{account(email)}", json={"channels": channels})


def waiting(ana):
    return {listed["name"]: listed for listed in ana.get(OWNERLESS).json()["channels"]}


def appointed(ana, channel, email):
    return ana.put(f"{OWNERLESS}/{id_of(channel)}/owner", json={"account": account(email)})


def on_disk():
    root = Path(ChannelStore(config.data_dir).root)
    return sorted(path.name for path in root.iterdir()) if root.is_dir() else []


def role(ana, *held):
    made_role = ana.post("/api/roles", json={"name": f"Role {len(held)}", "permissions": list(held)})
    assert made_role.status_code == 200, made_role.text
    return made_role.json()["id"]


def audited(caplog):
    return [record.getMessage() for record in caplog.records if record.getMessage().startswith("audit:")]


def test_a_disabled_owner_stays_the_owner_and_the_channel_goes_on(clients):
    ana, ben, cam, dee = clients
    channel = made(dee, members=[BEN, CAM])
    dee.put(f"{channel}/moderators/{account(CAM)}")
    disabled(ana, DEE)
    assert stored(channel)["owner"] == account(DEE)
    said(ben, channel, "still going")
    assert cam.patch(channel, json={"topic": "Trips"}).status_code == 200
    assert cam.patch(channel, json={"open": True}).status_code == 403
    disabled(ana, DEE, False)
    back = client_for(ana.app, DEE)
    assert back.get(channel).json()["standing"] == "owner"
    back.__exit__(None, None, None)


def test_a_member_who_manages_accounts_gains_no_channel_by_disabling_or_deleting_its_owner(clients):
    ana, ben, cam, _ = clients
    host = role(ana, "channels.use", "channels.create")
    manager = role(ana, "channels.use", "channels.create", "accounts.manage")
    ana.patch(f"/api/auth/users/{account(CAM)}", json={"role": host})
    ana.patch(f"/api/auth/users/{account(BEN)}", json={"role": manager})
    channel = made(cam, members=[BEN])
    cam.put(f"{channel}/moderators/{account(BEN)}")
    disabled(ben, CAM)
    assert stored(channel)["owner"] == account(CAM) and ben.get(channel).json()["standing"] == "moderator"
    assert ben.get(OWNERLESS).status_code == appointed(ben, channel, BEN).status_code == 403
    assert ben.delete(f"{OWNERLESS}/{id_of(channel)}").status_code == 403
    refused = deleted(ben, CAM)
    assert refused.status_code == 409 and '"Plans"' in refused.json()["detail"] and refused.json()["channels"] == []
    for choice in (account(BEN), "delete"):
        assert deleted(ben, CAM, **{id_of(channel): choice}).status_code == 403
    assert stored(channel)["owner"] == account(CAM)


def test_an_admin_sees_channels_without_an_active_owner_and_never_a_message(clients):
    ana, ben, _, dee = clients
    channel, _ = made(dee, members=[BEN, CAM]), made(ana, "Fine", members=[BEN])
    message = said(ben, channel, "a private word")
    assert waiting(ana) == {}
    disabled(ana, DEE)
    disabled(ana, CAM)
    shown = waiting(ana)
    assert "a private word" not in json.dumps(shown)
    assert shown == {"Plans": {"id": id_of(channel), "name": "Plans", "owner": "dee", "members": ["Ben", "Cam", "dee"],
                               "last_used": message["created"],
                               "heirs": [{"id": account(BEN), "name": "Ben", "email": BEN}]}}


def test_an_owner_whose_role_lost_channels_or_who_is_gone_is_shown_too(clients):
    ana, _, _, dee = clients
    lost, gone = made(dee, "Lost", members=[BEN]), made(ana, "Gone", members=[BEN])
    written_without(gone, owner="0" * 32)
    ana.patch(f"/api/auth/users/{account(DEE)}", json={"role": role(ana, "chat.use")})
    assert set(waiting(ana)) == {"Lost", "Gone"}
    assert appointed(ana, lost, BEN).status_code == appointed(ana, gone, BEN).status_code == 200
    assert waiting(ana) == {}


def test_only_an_active_member_with_the_right_can_be_appointed_and_it_is_logged(clients, caplog):
    ana, ben, _, dee = clients
    channel = made(dee, members=[BEN, CAM])
    assert appointed(ana, channel, BEN).status_code == 409
    disabled(ana, DEE)
    ana.patch(f"/api/auth/users/{account(CAM)}", json={"role": role(ana, "chat.use")})
    assert [appointed(ana, channel, email).status_code for email in (ANA, CAM, DEE)] == [400, 400, 400]
    caplog.set_level(logging.INFO)
    assert appointed(ana, channel, BEN).status_code == 200
    assert ben.get(channel).json()["standing"] == "owner" and account(DEE) not in stored(channel)["moderators"]
    [line] = [line for line in audited(caplog) if id_of(channel) in line]
    assert all(part in line for part in (account(ANA), account(BEN), id_of(channel)))
    assert appointed(ana, channel, BEN).status_code == 409


def test_an_admin_deletes_a_channel_without_an_active_owner_and_nothing_is_left(clients, caplog):
    ana, ben, _, dee = clients
    channel = made(dee, members=[BEN])
    said(ben, channel, "words", files=[upload(ben, channel).json()["id"]])
    assert ana.delete(f"{OWNERLESS}/{id_of(channel)}").status_code == 409
    disabled(ana, DEE)
    caplog.set_level(logging.INFO)
    assert ana.delete(f"{OWNERLESS}/{id_of(channel)}").status_code == 200
    assert on_disk() == [] and ben.get(channel).status_code == 404
    assert any(id_of(channel) in line for line in audited(caplog))
    assert ana.delete(f"{OWNERLESS}/{id_of(channel)}").status_code == 404


def test_an_account_with_shared_channels_is_deleted_only_once_each_is_settled(clients, caplog):
    ana, ben, cam, dee = clients
    given, ended, alone = made(dee, "Given", members=[BEN]), made(dee, "Ended", members=[CAM]), made(dee, "Alone")
    refused = deleted(ana, DEE)
    assert refused.status_code == 409 and sorted(held["name"] for held in refused.json()["channels"]) == ["Ended", "Given"]
    assert '"Given"' in refused.json()["detail"] and '"Ended"' in refused.json()["detail"]
    assert deleted(ana, DEE, **{id_of(given): account(BEN)}).status_code == 409
    assert deleted(ana, DEE, **{id_of(given): account(CAM), id_of(ended): "delete"}).status_code == 400
    assert dee.get(given).json()["standing"] == "owner" and texts(dee, alone) == []
    caplog.set_level(logging.INFO)
    assert deleted(ana, DEE, **{id_of(given): account(BEN), id_of(ended): "delete"}).status_code == 200
    assert auth_routes.users.find_by_email(DEE) is None and ben.get(given).json()["standing"] == "owner"
    assert on_disk() == [id_of(given)] and cam.get(ended).status_code == 404
    assert len([line for line in audited(caplog) if id_of(given) in line or id_of(ended) in line]) == 2


def test_a_channel_shared_with_a_role_or_a_disabled_member_is_not_lost_with_its_owner(clients):
    ana, _, _, dee = clients
    by_role, _ = made(dee, "By role"), made(dee, "Sleeping", members=[CAM])
    dee.post(f"{by_role}/members", json={"roles": ["user"]})
    disabled(ana, CAM)
    assert sorted(held["name"] for held in deleted(ana, DEE).json()["channels"]) == ["By role", "Sleeping"]


def failing_once(monkeypatch, on_path, only_once=True):
    remove, failed = shutil.rmtree, []

    def rmtree(path, ignore_errors=False, **options):
        if on_path(str(path)) and not (failed and only_once):
            failed.append(path)
            if ignore_errors:
                return None
            raise OSError("the disk is busy")
        return remove(path, ignore_errors, **options)

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    return failed


@pytest.mark.parametrize("stops_at", ["channels", "files", "users"])
def test_a_deletion_that_stopped_half_way_is_finished_by_the_second_try(clients, monkeypatch, stops_at):
    ana, ben, _, dee = clients
    ended, joined = made(dee, "Ended", members=[BEN]), made(ana, "Joined", members=[DEE])
    said(dee, joined, "words", files=[upload(dee, joined).json()["id"]])
    gone = account(DEE)
    failed = failing_once(monkeypatch, lambda path: {"channels": id_of(ended) in path, "files": path.endswith(f"files/{gone}"),
                                                     "users": path.endswith(f"users/{gone}")}[stops_at])
    assert deleted(ana, DEE, **{id_of(ended): "delete"}).status_code == 503 and failed
    assert ben.get(ended).status_code == 404 and auth_routes.users.find_by_id(gone)
    assert ana.delete(f"/api/auth/users/{gone}").status_code == 200
    assert on_disk() == [id_of(joined)] and auth_routes.users.find_by_id(gone) is None
    assert not [path for path in Path(ChannelStore(config.data_dir).root).rglob("*") if gone in str(path)]


@pytest.mark.parametrize("by_admin", [True, False])
def test_what_is_left_of_a_deleted_channel_goes_with_the_next_try(clients, monkeypatch, by_admin):
    ana, _, _, dee = clients
    channel = made(dee, members=[BEN])
    if by_admin:
        disabled(ana, DEE)
    client, address = (ana, f"{OWNERLESS}/{id_of(channel)}") if by_admin else (dee, channel)
    failing_once(monkeypatch, lambda path: id_of(channel) in path)
    assert client.delete(address).status_code == 503 and client.get("/api/channels").json()["channels"] == []
    assert client.delete(address).status_code == 404 and on_disk() == []


def test_an_upload_that_ends_after_the_channel_was_deleted_leaves_no_folder(clients, monkeypatch):
    ana, ben, _, _ = clients
    channel = made(ana, members=[BEN])
    save = channel_routes.routes.save_upload

    async def saved_too_late(store, file):
        ChannelStore(config.data_dir).delete(id_of(channel))
        Path(store.root).mkdir(parents=True)
        return await save(store, file)

    monkeypatch.setattr(channel_routes.routes, "save_upload", saved_too_late)
    assert upload(ben, channel).status_code == 404 and on_disk() == []


def test_an_owner_hands_over_only_to_a_member_who_can_act(clients):
    ana, ben, _, dee = clients
    channel = made(dee, members=[BEN, CAM])
    disabled(ana, CAM)
    assert [dee.patch(channel, json={"owner": account(email)}).status_code for email in (ANA, CAM)] == [400, 400]
    with user_data.registry.deleting(account(BEN)):
        assert dee.patch(channel, json={"owner": account(BEN)}).status_code == 400
    assert dee.patch(channel, json={"owner": account(BEN)}).status_code == 200
    assert ben.get(channel).json()["standing"] == "owner" and dee.get(channel).json()["standing"] == "moderator"


def at_the_same_moment(*acts):
    ready, answers = threading.Barrier(len(acts)), []

    def act(run):
        ready.wait()
        answers.append(run().status_code)

    threads = [threading.Thread(target=act, args=(run,)) for run in acts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return sorted(answers)


def test_of_two_acts_on_the_owner_at_once_exactly_one_counts(clients):
    ana, _, _, dee = clients
    for number in range(10):
        channel = made(dee, f"Plans {number}", members=[BEN, CAM])
        assert at_the_same_moment(lambda: dee.patch(channel, json={"owner": account(BEN)}),
                                  lambda: dee.patch(channel, json={"owner": account(CAM)})) == [200, 403]
        held = stored(channel)
        assert held["owner"] in (account(BEN), account(CAM)) and held["moderators"] == [account(DEE)]
        written_without(channel, owner="0" * 32)
        assert at_the_same_moment(lambda: appointed(ana, channel, BEN), lambda: appointed(ana, channel, CAM)) == [200, 409]


def test_a_channel_handed_to_somebody_disabled_at_that_moment_is_seen_by_the_admin(clients):
    ana, ben, _, dee = clients
    for number in range(10):
        channel = made(dee, f"Plans {number}", members=[BEN])
        at_the_same_moment(lambda: dee.patch(channel, json={"owner": account(BEN)}),
                           lambda: ana.patch(f"/api/auth/users/{account(BEN)}", json={"disabled": True}))
        assert (stored(channel)["owner"] == account(BEN)) == (f"Plans {number}" in waiting(ana))
        disabled(ana, BEN, False)


def test_everyone_in_the_channel_hears_of_a_new_owner(clients, monkeypatch):
    ana, _, _, dee = clients
    given, ended = made(dee, members=[BEN]), made(dee, "Ended", members=[BEN])
    told = []
    monkeypatch.setattr(channel_live, "announce", told.append)
    disabled(ana, DEE)
    appointed(ana, given, BEN)
    ana.delete(f"{OWNERLESS}/{id_of(ended)}")
    assert told == [id_of(given), id_of(ended)]


def with_a_stuck_leftover(monkeypatch, client):
    channel = made(client, "Old", members=[BEN])
    failing_once(monkeypatch, lambda path: id_of(channel) in path, only_once=False)
    refused = client.delete(channel)
    assert refused.status_code == 503 and refused.json()["detail"] == channel_owners.LEFT_ON_DISK
    [leftover] = on_disk()
    return leftover


def files_named_to(admin):
    problems = admin.get("/api/admin/data-problems").json()["problems"]
    return [Path(problem["file"]).name for problem in problems]


@pytest.mark.parametrize("by_admin", [True, False])
def test_an_old_leftover_never_blocks_the_deletion_of_another_channel(clients, monkeypatch, by_admin):
    ana, ben, _, dee = clients
    leftover = with_a_stuck_leftover(monkeypatch, ana)
    channel = made(dee, members=[BEN])
    if by_admin:
        disabled(ana, DEE)
    client, address = (ana, f"{OWNERLESS}/{id_of(channel)}") if by_admin else (dee, channel)
    assert client.delete(address).status_code == 200 and ben.get(channel).status_code == 404
    assert on_disk() == [leftover] == files_named_to(ana)


def test_an_old_leftover_never_blocks_the_deletion_of_an_account(clients, monkeypatch):
    ana, _, _, dee = clients
    leftover = with_a_stuck_leftover(monkeypatch, ana)
    made(dee, "Alone")
    ended = made(dee, "Ended", members=[BEN])
    assert deleted(ana, DEE, **{id_of(ended): "delete"}).status_code == 200
    assert auth_routes.users.find_by_email(DEE) is None and on_disk() == [leftover] == files_named_to(ana)


def test_an_account_keeps_its_sign_ins_when_its_own_channel_cannot_be_removed(clients, monkeypatch):
    ana, _, _, dee = clients
    ended = made(dee, "Ended", members=[BEN])
    failing_once(monkeypatch, lambda path: id_of(ended) in path)
    assert deleted(ana, DEE, **{id_of(ended): "delete"}).status_code == 503
    assert dee.get("/api/channels").json()["channels"] == []


def test_a_start_with_a_stuck_leftover_goes_on_and_still_removes_old_uploads(clients, monkeypatch, caplog):
    ana = clients[0]
    leftover = with_a_stuck_leftover(monkeypatch, ana)
    channel = made(ana)
    held = upload(ana, channel).json()["id"]
    [path] = Path(ChannelStore(config.data_dir).root).rglob(f"{held}.json")
    path.write_text(json.dumps({**json.loads(path.read_text()), "created": 0}), encoding="utf-8")
    caplog.clear()
    assert server.tidy_channels() == 1 and not path.exists()
    assert on_disk() == sorted([id_of(channel), leftover]) and leftover in caplog.text


def test_no_channel_is_settled_when_one_of_the_heirs_cannot_take_theirs(clients):
    ana, ben, _, dee = clients
    channels = sorted(made(dee, name, members=[BEN, CAM]) for name in ("One", "Two"))
    disabled(ana, CAM)
    choices = {id_of(channels[0]): "delete", id_of(channels[1]): account(CAM)}
    assert deleted(ana, DEE, **choices).status_code == 400
    assert [ben.get(channel).status_code for channel in channels] == [200, 200]


@pytest.mark.parametrize("choice", ["delete", "give"])
def test_a_channel_that_got_another_owner_before_it_is_settled_stays_with_them(clients, monkeypatch, caplog, choice):
    ana, ben, _, dee = clients
    channel = made(dee, members=[BEN, CAM])
    settle = auth_routes._settle

    def handed_over_first(*args):
        with ChannelStore(config.data_dir).changing(id_of(channel)) as opened:
            opened.channel.make_owner(account(BEN))
        settle(*args)

    monkeypatch.setattr(auth_routes, "_settle", handed_over_first)
    caplog.set_level(logging.INFO)
    chosen = "delete" if choice == "delete" else account(CAM)
    assert deleted(ana, DEE, **{id_of(channel): chosen}).status_code == 200
    assert ben.get(channel).json()["standing"] == "owner"
    assert not [line for line in audited(caplog) if id_of(channel) in line]


def test_a_channel_shared_at_the_last_moment_is_not_deleted_with_its_owner(clients, monkeypatch):
    ana, ben, _, dee = clients
    channel = made(dee)
    remove = account_creation.remove_account_leftovers

    def shared_meanwhile(*args):
        with ChannelStore(config.data_dir).changing(id_of(channel)) as opened:
            opened.channel.add_member(account(BEN))
            opened.channel.note_change()
        remove(*args)

    monkeypatch.setattr(account_creation, "remove_account_leftovers", shared_meanwhile)
    refused = deleted(ana, DEE)
    assert refused.status_code == 409 and [held["id"] for held in refused.json()["channels"]] == [id_of(channel)]
    assert ben.get(channel).status_code == 200 and auth_routes.users.find_by_email(DEE)


def test_a_late_upload_to_a_deleted_channel_leaves_the_files_of_others_alone(clients):
    ana = clients[0]
    channel = made(ana)
    store = ChannelStore(config.data_dir)
    store.delete(id_of(channel))
    own, other = (Path(store.files_of(id_of(channel), account(email)).root) for email in (ANA, BEN))
    held = other / "held"
    held.write_bytes(PNG)
    store.remove_if_empty(id_of(channel))
    assert own.is_dir() and held.read_bytes() == PNG
    held.unlink()
    store.remove_if_empty(id_of(channel))
    assert on_disk() == []


def test_no_piece_of_an_export_is_sent_before_the_right_to_it_was_checked(clients, monkeypatch):
    ana = clients[0]
    channel = made(ana, members=[BEN])
    filled(channel, 3)
    view = channel_routes._message_view

    def lost_while_the_second_is_made(held, message, reader):
        if message.text == "m2":
            assert remove_from(ana, None, channel).status_code == 200
        return view(held, message, reader)

    monkeypatch.setattr(channel_routes, "EXPORT_PIECE_CHARS", 1)
    monkeypatch.setattr(channel_routes, "_message_view", lost_while_the_second_is_made)
    held, sent = ChannelStore(config.data_dir).get(id_of(channel)), []
    with user_data.run_as(account(BEN)), pytest.raises(RuntimeError):
        for piece in channel_routes._exported(held, reader_of(BEN), always):
            sent.append(piece)
    assert '"m1"' in sent[-1] and '"m2"' not in "".join(sent)


def test_everyone_hears_of_a_channel_settled_with_an_account(clients, monkeypatch):
    ana, _, _, dee = clients
    given, ended = made(dee, "Given", members=[BEN]), made(dee, "Ended", members=[BEN])
    told, settling = [], auth_routes._remove_everything_but_the_login
    monkeypatch.setattr(channel_live, "announce", told.append)
    told_before_the_rest = []
    monkeypatch.setattr(auth_routes, "_remove_everything_but_the_login",
                        lambda target: told_before_the_rest.extend(told) or settling(target))
    assert deleted(ana, DEE, **{id_of(given): account(BEN), id_of(ended): "delete"}).status_code == 200
    assert sorted(told_before_the_rest) == sorted([id_of(given), id_of(ended)])


def test_a_moderator_who_becomes_the_owner_is_no_longer_listed_as_a_moderator(clients):
    ana, ben, _, dee = clients
    handed, appointed_to = made(dee, "Handed", members=[BEN]), made(dee, "Appointed", members=[BEN])
    for channel in (handed, appointed_to):
        assert dee.put(f"{channel}/moderators/{account(BEN)}").status_code == 200
    assert dee.patch(handed, json={"owner": account(BEN)}).status_code == 200
    disabled(ana, DEE)
    assert appointed(ana, appointed_to, BEN).status_code == 200
    assert stored(handed)["moderators"] == [account(DEE)] and stored(appointed_to)["moderators"] == []
