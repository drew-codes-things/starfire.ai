import json
from pathlib import Path

import pytest

import channel_routes
import channel_store
import test_channels
from test_channel_owners import deleted
from test_channels import BEN, DEE, account, answers, made, said, wait_for, with_model
from test_damaged_channels import everything_in, messages_file, state_of
from test_rules_in_channels import rule

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
app, clients, endpoint, heard = (test_channels.app, test_channels.clients, test_channels.endpoint, test_channels.heard)


def test_a_post_of_only_a_document_goes_from_a_damaged_file_with_its_author(clients):
    ana, ben, _, _ = clients
    channel = made(ana, members=[BEN])
    said(ana, channel, "still here")
    said(ben, channel, "", documents=[{"name": "secret.txt", "text": "secret text"}])
    messages_file(channel).write_bytes(messages_file(channel).read_bytes()[:-1])
    assert deleted(ana, BEN).status_code == 200
    left = b"".join(everything_in(channel).values())
    assert b"secret" not in left and b"still here" in left


@pytest.mark.parametrize("newest_is_alone", [True, False])
def test_the_newest_old_copy_says_who_was_in_a_channel(clients, newest_is_alone):
    ana, _, _, dee = clients
    channel = made(dee, "Plans")
    said(dee, channel, "my own words")
    alone = json.loads(state_of(channel).read_text(encoding="utf-8"))
    shared = {**alone, "members": {**alone["members"], account(BEN): 1}}
    older, newer = (shared, alone) if newest_is_alone else (alone, shared)
    for stamp, state in (("20260101-000000-aaaa", older), ("20260202-000000-aaaa", newer)):
        Path(f"{state_of(channel)}.unreadable-{stamp}").write_text(json.dumps(state), encoding="utf-8")
    state_of(channel).unlink()
    folder = state_of(channel).parent
    assert deleted(ana, DEE).status_code == 200
    assert folder.exists() is not newest_is_alone


def test_the_model_reads_the_messages_oldest_first_also_from_several_parts(clients, endpoint, heard, monkeypatch):
    monkeypatch.setattr(channel_store, "MESSAGES_SHOWN", 2)
    ana = clients[0]
    channel = made(ana)
    with_model(ana, channel, endpoint)
    for word in ("one", "two", "three", "four"):
        said(ana, channel, word)
    said(ana, channel, "@helper five")
    wait_for(lambda: answers(ana, channel))
    lines = [line[2:] for line in heard[0]["messages"][0]["content"].splitlines() if line.startswith(">")]
    assert lines == ["one", "two", "three", "four", "@helper five"]


def test_a_rule_made_after_the_post_still_keeps_the_question_from_the_model(clients, endpoint, heard, monkeypatch):
    ana = clients[0]
    channel = made(ana)
    with_model(ana, channel, endpoint)
    said(ana, channel, "good morning")
    posting = channel_routes._post

    def posted_before_the_rule(*arguments):
        posted = posting(*arguments)
        rule()
        return posted

    monkeypatch.setattr(channel_routes, "_post", posted_before_the_rule)
    assert said(ana, channel, "@helper my card is 4111")
    assert heard == []
