import asyncio
import os
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import email_client
import email_rule_checker
import user_data
from email_rule_checker import EmailRuleChecker
from email_store import EmailAccountStore, EmailRuleStore
from note_store import NoteStore

ALICE = "a" * 32
BOB = "b" * 32
INBOX = [
    {"uid": "3", "from": "Old Boss <boss@work.example>", "subject": "already seen"},
    {"uid": "7", "from": "Boss <BOSS@work.example>", "subject": "Quarterly numbers"},
    {"uid": "8", "from": "someone@home.example", "subject": "Boss fight tonight?"},
    {"uid": "not-a-number", "from": "boss@work.example", "subject": "broken"},
    {"from": "boss@work.example", "subject": "no uid"},
]


@pytest.fixture
def mailbox(monkeypatch):
    calls = []
    state = {"inbox": list(INBOX), "fail": set(), "validity": 1}

    def recorded(name, result=None):
        def call(account, password, *args, **options):
            if name in state["fail"]:
                raise OSError(f"{name} failed")
            calls.append((name, account.email_address, password, *args))
            return result() if callable(result) else result
        return call

    def candidates(account, password, folder, match_field, match_value, after_uid, limit, **options):
        if "rule_candidates" in state["fail"]:
            raise OSError("rule_candidates failed")
        calls.append(("rule_candidates", account.email_address, password, folder, after_uid))
        numbered = sorted((int(m["uid"]), m) for m in state["inbox"] if str(m.get("uid", "")).isdigit())
        highest = max((uid for uid, _ in numbered), default=0)
        found = [(uid, m) for uid, m in numbered
                 if uid > after_uid and match_value.lower() in (m.get(match_field) or "").lower()]
        checked = found[limit - 1][0] if len(found) >= limit else highest
        folder_state = email_client.FolderState(uid_validity=state["validity"], highest_uid=highest,
                                                checked_up_to=checked)
        return folder_state, [m for _, m in found[:limit]]

    monkeypatch.setattr(email_client, "rule_candidates", candidates)
    monkeypatch.setattr(email_client, "mark_read", recorded("mark_read"))
    monkeypatch.setattr(email_client, "archive_message", recorded("archive_message"))
    monkeypatch.setattr(email_client, "delete_message", recorded("delete_message"))
    monkeypatch.setattr(email_client, "read_message", recorded(
        "read_message", {"from": "Boss <boss@work.example>", "subject": "Quarterly numbers", "body": "Numbers are up."}))
    return SimpleNamespace(calls=calls, state=state)


@pytest.fixture
def setup(tmp_path):
    accounts = EmailAccountStore(str(tmp_path))
    rules = EmailRuleStore(str(tmp_path))
    notes = NoteStore(str(tmp_path))
    account = accounts.add("Work", "me@work.example", "imap.work.example", 993, "smtp.work.example", 587)
    passwords = {account.id: "mail-pass"}
    prompts = []

    async def chat(endpoint_id, model, prompt):
        prompts.append((endpoint_id, model, prompt))
        return "Short summary."

    checker = EmailRuleChecker(rules, accounts, passwords.get, chat, notes)
    return SimpleNamespace(accounts=accounts, rules=rules, notes=notes, account=account, passwords=passwords,
                           prompts=prompts, checker=checker)


def add_rule(setup, **fields):
    defaults = {"account_id": setup.account.id, "folder": "INBOX", "match_field": "from", "match_value": "boss@",
                "action": "add_note", "endpoint_id": "", "model": ""}
    return setup.rules.add(**{**defaults, **fields, "last_seen_uid": fields.get("last_seen_uid", 3)})


def actions(mailbox):
    return [call[0] for call in mailbox.calls if call[0] != "rule_candidates"]


@pytest.mark.parametrize("action, client_call", [
    ("mark_read", "mark_read"), ("archive", "archive_message"), ("delete", "delete_message"),
])
def test_a_rule_acts_only_on_new_matching_mail(setup, mailbox, action, client_call):
    rule = add_rule(setup, action=action)
    asyncio.run(setup.checker._tick())
    assert [c for c in mailbox.calls if c[0] == client_call] == [(client_call, "me@work.example", "mail-pass", "INBOX", "7")]
    assert setup.rules.get(rule.id).last_seen_uid == 8


def test_mail_already_seen_is_never_acted_on_twice(setup, mailbox):
    rule = add_rule(setup, action="delete")
    asyncio.run(setup.checker._tick())
    asyncio.run(setup.checker._tick())
    assert actions(mailbox) == ["delete_message"]
    assert setup.rules.get(rule.id).last_seen_uid == 8


def test_a_subject_rule_matches_the_subject_without_case(setup, mailbox):
    add_rule(setup, match_field="subject", match_value="BOSS FIGHT", action="archive")
    asyncio.run(setup.checker._tick())
    assert [(c[0], c[-1]) for c in mailbox.calls if c[0] != "rule_candidates"] == [("archive_message", "8")]


def test_an_add_note_rule_writes_a_note_and_touches_no_mail(setup, mailbox):
    add_rule(setup, action="add_note")
    asyncio.run(setup.checker._tick())
    assert actions(mailbox) == []
    [note] = setup.notes.list()
    assert note.title == "Email: Quarterly numbers" and "BOSS@work.example" in note.content


def test_a_summary_rule_asks_its_model_and_leaves_the_mail_unread(setup, mailbox):
    add_rule(setup, action="ai_summarize_note", endpoint_id="ep-1", model="qwen3:14b")
    asyncio.run(setup.checker._tick())
    [read] = [c for c in mailbox.calls if c[0] == "read_message"]
    assert read[-2:] == ("7", False)
    [(endpoint_id, model, prompt)] = setup.prompts
    assert (endpoint_id, model) == ("ep-1", "qwen3:14b") and "Numbers are up." in prompt
    assert [(n.title, n.content) for n in setup.notes.list()] == [("Email: Quarterly numbers", "Short summary.")]


def test_a_disabled_rule_does_nothing(setup, mailbox):
    rule = add_rule(setup, action="delete")
    setup.rules.update(rule.id, enabled=False)
    asyncio.run(setup.checker._tick())
    assert mailbox.calls == []


def test_a_rule_with_nothing_to_match_never_matches(setup, mailbox):
    add_rule(setup, action="delete", match_value="")
    asyncio.run(setup.checker._tick())
    assert actions(mailbox) == []


def test_an_unknown_action_or_field_becomes_the_harmless_default(setup, mailbox):
    rule = add_rule(setup, action="forward_everything", match_field="body")
    assert (rule.action, rule.match_field) == ("add_note", "from")
    asyncio.run(setup.checker._tick())
    assert actions(mailbox) == [] and len(setup.notes.list()) == 1


def test_a_rule_with_no_password_on_file_does_not_connect(setup, mailbox):
    add_rule(setup, action="delete")
    setup.passwords.clear()
    asyncio.run(setup.checker._tick())
    assert mailbox.calls == []


def test_a_mailbox_that_cannot_be_read_leaves_the_rule_where_it_was(setup, mailbox, caplog):
    rule = add_rule(setup, action="delete")
    mailbox.state["fail"].add("rule_candidates")
    asyncio.run(setup.checker._tick())
    assert setup.rules.get(rule.id).last_seen_uid == 3
    assert "could not list messages" in caplog.text


def test_a_failing_action_is_logged_and_the_rule_still_moves_on(setup, mailbox, caplog):
    rule = add_rule(setup, action="archive")
    mailbox.state["fail"].add("archive_message")
    asyncio.run(setup.checker._tick())
    assert setup.rules.get(rule.id).last_seen_uid == 8
    assert "archive failed" in caplog.text


def test_each_account_only_runs_its_own_rules_against_its_own_mailboxes(tmp_path, mailbox):
    registry = user_data.configure(str(tmp_path))
    with user_data.run_as(ALICE):
        alice_account = user_data.PerUser("email_accounts").add("A", "alice@mail.example", "imap", 993, "smtp", 587)
        user_data.PerUser("email_rules").add(account_id=alice_account.id, match_value="boss@", action="mark_read")
    with user_data.run_as(BOB):
        user_data.PerUser("email_rules").add(account_id=alice_account.id, match_value="boss@", action="delete")
    passwords = {alice_account.id: "alice-pass"}
    checker = EmailRuleChecker(user_data.PerUser("email_rules"), user_data.PerUser("email_accounts"),
                               passwords.get, None, user_data.PerUser("notes"), user_ids_fn=registry.user_ids)
    asyncio.run(checker._tick())
    mailbox.state["inbox"] += [{"uid": "9", "from": "boss@work.example", "subject": "new"},
                               {"uid": "10", "from": "Boss <boss@work.example>", "subject": "newer"}]
    asyncio.run(checker._tick())
    assert actions(mailbox) == ["mark_read", "mark_read"]
    assert {c[1] for c in mailbox.calls} == {"alice@mail.example"}


def test_the_checker_loop_survives_a_failing_tick_and_stops_when_asked(setup, monkeypatch, caplog):
    monkeypatch.setattr(email_rule_checker, "TICK_SECONDS", 0.01)
    ticks = []

    async def tick():
        ticks.append(1)
        if len(ticks) == 1:
            raise OSError("first check fails")
        setup.checker.stop()

    setup.checker._tick = tick
    asyncio.run(asyncio.wait_for(setup.checker.run_loop(), timeout=20))
    assert len(ticks) == 2 and "first check fails" in caplog.text


@pytest.mark.parametrize("action", ["mark_read", "archive", "delete", "add_note", "ai_summarize_note"])
def test_a_rule_the_assistant_made_leaves_the_mail_already_in_the_mailbox_alone(setup, mailbox, action):
    rule = setup.rules.add(account_id=setup.account.id, folder="INBOX", match_field="from", match_value="boss@",
                           action=action, endpoint_id="ep-1", model="qwen3:14b")
    asyncio.run(setup.checker._tick())
    assert actions(mailbox) == []
    assert setup.notes.list() == [] and setup.prompts == []
    assert setup.rules.get(rule.id).last_seen_uid == 8


def test_a_new_rule_acts_on_mail_that_arrives_after_its_first_check(setup, mailbox):
    rule = setup.rules.add(account_id=setup.account.id, folder="INBOX", match_field="from", match_value="boss@",
                           action="delete")
    asyncio.run(setup.checker._tick())
    mailbox.state["inbox"].append({"uid": "12", "from": "boss@work.example", "subject": "after the rule"})
    asyncio.run(setup.checker._tick())
    assert [(c[0], c[-1]) for c in mailbox.calls if c[0] != "rule_candidates"] == [("delete_message", "12")]
    assert setup.rules.get(rule.id).last_seen_uid == 12


def test_a_new_rule_on_an_empty_mailbox_acts_on_the_first_mail_that_arrives(setup, mailbox):
    mailbox.state["inbox"] = []
    rule = setup.rules.add(account_id=setup.account.id, folder="INBOX", match_field="from", match_value="boss@",
                           action="archive")
    asyncio.run(setup.checker._tick())
    assert setup.rules.get(rule.id).last_seen_uid == 0
    mailbox.state["inbox"] = [{"uid": "1", "from": "boss@work.example", "subject": "first ever"}]
    asyncio.run(setup.checker._tick())
    assert [(c[0], c[-1]) for c in mailbox.calls if c[0] != "rule_candidates"] == [("archive_message", "1")]


def test_a_new_rule_whose_mailbox_cannot_be_read_waits_for_its_first_good_check(setup, mailbox):
    rule = setup.rules.add(account_id=setup.account.id, folder="INBOX", match_field="from", match_value="boss@",
                           action="delete")
    mailbox.state["fail"].add("rule_candidates")
    asyncio.run(setup.checker._tick())
    assert setup.rules.get(rule.id).last_seen_uid is None
    mailbox.state["fail"].clear()
    asyncio.run(setup.checker._tick())
    assert actions(mailbox) == [] and setup.rules.get(rule.id).last_seen_uid == 8


def test_a_rule_saved_before_first_checks_were_recorded_keeps_its_last_seen_mail(tmp_path):
    (tmp_path / "email_rules.json").write_text('[{"id": "r1", "account_id": "a1", "match_value": "x"}]')
    assert EmailRuleStore(str(tmp_path)).get("r1").last_seen_uid == 0


def page_rule(setup, **fields):
    defaults = {"account_id": setup.account.id, "folder": "INBOX", "match_field": "from", "match_value": "boss@",
                "action": "delete", "new_mail_only": False, "last_seen_uid": 0}
    return setup.rules.add(**{**defaults, **fields})


def acted_on(mailbox):
    return [(c[0], c[-1]) for c in mailbox.calls if c[0] != "rule_candidates"]


def test_a_rule_made_on_the_page_applies_to_the_mail_already_in_the_folder(setup, mailbox):
    rule = page_rule(setup)
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox) == [("delete_message", "3"), ("delete_message", "7")]
    assert setup.rules.get(rule.id).last_seen_uid == 8 and setup.rules.get(rule.id).uid_validity == 1


def test_a_page_rule_works_through_a_big_folder_a_batch_per_check(setup, mailbox, monkeypatch):
    monkeypatch.setattr(email_rule_checker, "RULE_MESSAGES_PER_CHECK", 1)
    rule = page_rule(setup)
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox) == [("delete_message", "3")] and setup.rules.get(rule.id).last_seen_uid == 3
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox)[1:] == [("delete_message", "7")] and setup.rules.get(rule.id).last_seen_uid == 7
    asyncio.run(setup.checker._tick())
    assert len(acted_on(mailbox)) == 2 and setup.rules.get(rule.id).last_seen_uid == 8


def test_a_rule_saved_without_an_origin_is_treated_as_a_page_rule(tmp_path, setup, mailbox):
    (tmp_path / "email_rules.json").write_text(
        f'[{{"id": "r1", "account_id": "{setup.account.id}", "match_value": "boss@", "action": "archive"}}]')
    stored = setup.rules.get("r1")
    assert (stored.new_mail_only, stored.last_seen_uid, stored.uid_validity) == (False, 0, None)
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox) == [("archive_message", "3"), ("archive_message", "7")]


def test_a_replaced_folder_starts_an_assistant_rule_again_from_its_newest_mail(setup, mailbox):
    rule = setup.rules.add(account_id=setup.account.id, match_value="boss@", action="delete")
    asyncio.run(setup.checker._tick())
    mailbox.state.update(validity=2, inbox=[{"uid": "1", "from": "boss@work.example", "subject": "restored"},
                                            {"uid": "2", "from": "boss@work.example", "subject": "restored too"}])
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox) == []
    stored = setup.rules.get(rule.id)
    assert (stored.last_seen_uid, stored.uid_validity) == (2, 2)
    mailbox.state["inbox"].append({"uid": "3", "from": "boss@work.example", "subject": "new"})
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox) == [("delete_message", "3")]


def test_a_replaced_folder_runs_a_page_rule_over_all_of_it_again(setup, mailbox):
    rule = page_rule(setup)
    asyncio.run(setup.checker._tick())
    mailbox.calls.clear()
    mailbox.state.update(validity=2, inbox=[{"uid": "1", "from": "boss@work.example", "subject": "restored"}])
    asyncio.run(setup.checker._tick())
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox) == [("delete_message", "1")]
    assert setup.rules.get(rule.id).uid_validity == 2


def test_an_assistant_rule_confirmed_on_the_page_applies_to_all_mail(setup, mailbox):
    rule = setup.rules.add(account_id=setup.account.id, match_value="boss@", action="delete")
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox) == []
    setup.rules.apply_to_all_mail(rule.id)
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox) == [("delete_message", "3"), ("delete_message", "7")]
    assert setup.rules.get(rule.id).new_mail_only is False


def test_apply_to_all_mail_during_a_check_is_not_undone_by_it(setup, mailbox, monkeypatch):
    rule = setup.rules.add(account_id=setup.account.id, match_value="boss@", action="delete")
    asyncio.run(setup.checker._tick())
    mailbox.state["inbox"].append({"uid": "9", "from": "boss@work.example", "subject": "new"})
    search = email_client.rule_candidates

    def confirmed_while_searching(*args, **options):
        found = search(*args, **options)
        setup.rules.apply_to_all_mail(rule.id)
        return found

    monkeypatch.setattr(email_client, "rule_candidates", confirmed_while_searching)
    asyncio.run(setup.checker._tick())
    stored = setup.rules.get(rule.id)
    assert (stored.new_mail_only, stored.last_seen_uid) == (False, 0)
    monkeypatch.setattr(email_client, "rule_candidates", search)
    mailbox.calls.clear()
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox) == [("delete_message", "3"), ("delete_message", "7"), ("delete_message", "9")]


def test_apply_to_all_mail_leaves_a_rule_that_already_does_alone(setup, mailbox):
    rule = page_rule(setup)
    asyncio.run(setup.checker._tick())
    assert setup.rules.apply_to_all_mail(rule.id) is True
    assert setup.rules.get(rule.id).last_seen_uid == 8
    mailbox.calls.clear()
    asyncio.run(setup.checker._tick())
    assert acted_on(mailbox) == []
