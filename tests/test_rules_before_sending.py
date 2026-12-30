import asyncio
import json
import os
import sys
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import arty_live
import artybox_link
import auth_routes
import builtin_tools
import plugin_patterns
import plugin_turn
import project_routes
import routes
import test_plugins
import test_withheld_messages as withheld_tests
import thread_routes
import withheld_messages
import withheld_store
from chat_questions import QuestionLimit
from plugin_file import read_plugin
from plugin_patterns import PatternProblem, PatternRunner
from plugin_store import PluginStore
from test_plugins import ask, plugin, said, signed_in, switched_on
from test_withheld_messages import (BLOCK, HELPERS, REFUSED, SECRET, STOPPED_TURN, chat_with_a_blocked_message,
                                    is_switched_off, marks_of, quick, reply, saved_chat, user)

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
plain_app = withheld_tests.plain_app
app = withheld_tests.app
admin = withheld_tests.admin
sam = withheld_tests.sam
told = withheld_tests.told
cards = withheld_tests.cards
KEPT = [user("good morning"), reply("hello")]
CARRY_ON = user("carry on")
OLD_TURNS = {
    "an old message": [user(SECRET), reply("fine")],
    "an old reply": [user("which card?"), reply(SECRET)],
    "a quote": [user(f"What it said:\n\n> Answer:\n> {SECRET}"), reply("fine")],
    "the text of a file": [user(f'<file name="bill.txt">\n{SECRET}\n</file>\n\nsum it up'), reply("fine")],
    "a stopped turn": [user(SECRET)],
}


def sent_to_the_model(told):
    (sent,) = told
    return sent


@pytest.mark.parametrize("old", OLD_TURNS.values(), ids=OLD_TURNS)
def test_old_turns_are_checked_again_before_they_leave(sam, told, cards, old):
    assert said(ask(sam, messages=[*KEPT, *old, CARRY_ON])) == "fine"
    sent = sent_to_the_model(told)
    assert "4111" not in sent and all(kept in sent for kept in ("good morning", "hello", "carry on"))


@pytest.mark.parametrize("email", ["sam@example.com", "kim@example.com"])
def test_an_imported_chat_is_checked_again_in_any_account(app, sam, told, cards, email):
    ask(sam, SECRET)
    exported = [{"title": "old", "messages": [*KEPT, user(SECRET), reply(REFUSED, plugins={"blocked": "Cards"})]}]
    with signed_in(app, email) as client:
        assert client.post("/api/chat/sessions/import", json={"chats": exported}).status_code == 200
        (session,) = client.get("/api/chat/sessions").json()["sessions"]
        copied = client.get(f"/api/chat/sessions/{session['id']}").json()["messages"]
        assert SECRET in json.dumps(copied)
        ask(client, messages=[*copied, CARRY_ON], session_id=session["id"], reply_index=5)
    sent = sent_to_the_model(told)
    assert "4111" not in sent and "good morning" in sent


@pytest.mark.parametrize("old", [[user(SECRET)], [user(SECRET), reply(REFUSED)], [user("which?"), reply(SECRET)]],
                         ids=["a stopped turn", "an imported one", "a reply"])
def test_what_goes_to_artybox_is_checked_by_the_server(app, sam, cards, old):
    app.include_router(artybox_link.router)
    left = sam.post("/api/artybox/chat", json={"title": SECRET, "messages": [*KEPT, *old]})
    assert (left.status_code, left.json()["title"]) == (200, "")
    assert SECRET not in left.text and left.json()["messages"][:2] == KEPT


def test_a_quoted_line_is_read_without_its_quote_sign(admin, sam, told):
    switched_on(admin, plugin("Start", request=[{**BLOCK, "pattern": "^4111"}]))
    ask(sam, messages=[user("I was told:\n> > 4111 2222"), reply("ok"), CARRY_ON])
    assert "4111" not in sent_to_the_model(told)


def test_the_name_of_a_file_is_checked(sam, told, cards):
    sent = sam.post("/api/attachments", files={"file": ("card 4111.png", b"\x89PNG", "image/png")})
    assert sent.status_code == 200, sent.text
    message = {**user("look"), "attachments": [sent.json()["id"]]}
    assert said(ask(sam, messages=[message])) == REFUSED
    ask(sam, messages=[message, reply("a card"), CARRY_ON])
    assert "look" not in sent_to_the_model(told)


def test_a_system_prompt_with_blocked_text_stops_the_message_and_says_where_it_is(sam, told, cards):
    stopped = said(ask(sam, system=f"Remember: {SECRET}"))
    assert (stopped, told) == (f"{REFUSED} {withheld_messages.IN_THE_INSTRUCTIONS}", [])


def test_the_instructions_of_a_project_are_checked(app, sam, told, cards):
    app.include_router(project_routes.router)
    project = sam.post("/api/projects", json={"name": "Bills", "instructions": SECRET}).json()["id"]
    assert said(ask(sam, project_id=project)).startswith(REFUSED)
    assert told == []


@pytest.mark.parametrize("instruction", HELPERS.values(), ids=HELPERS)
def test_a_helper_request_checks_every_message_again(sam, told, cards, instruction):
    assert quick(sam, instruction, messages=[*KEPT, user(SECRET), reply("fine")]).json() == {"text": "fine"}
    assert "4111" not in sent_to_the_model(told) and "good morning" in told[0]


def test_a_summary_checks_every_message_again(sam, told, cards):
    later = [message for n in range(3) for message in (user(f"question {n}"), reply(f"answer {n}"))]
    chat = saved_chat(sam, [user(SECRET), reply("fine"), *later])
    assert sam.post(f"/api/chat/sessions/{chat}/compact", json={}).status_code == 200
    assert "4111" not in told[0] and "question 0" in told[0]


def test_a_question_to_a_chat_checks_every_message_of_that_chat_again(app, sam, told, cards, monkeypatch):
    app.include_router(thread_routes.router)
    monkeypatch.setattr(thread_routes, "question_limit", QuestionLimit())
    asking, asked = saved_chat(sam, KEPT), saved_chat(sam, [*KEPT, user(SECRET), reply("fine")])
    assert withheld_tests.asked_between(sam, asking, asked, "what did I say?").status_code == 200
    assert withheld_tests.test_ask_user.wait_for(lambda: told)
    assert "4111" not in told[0] and "good morning" in told[0]


@pytest.mark.parametrize("field", ["message", "note", "reply"])
def test_a_rating_with_blocked_text_is_not_sent(app, admin, told, cards, monkeypatch, field):
    async def brain(*_request, **_settings):
        raise AssertionError("Arty was told")

    app.include_router(arty_live.router)
    monkeypatch.setattr(arty_live, "ask_brain", brain)
    rated = admin.post("/api/arty-live/ratings", json={"reply": "x", "rating": "up", field: SECRET})
    assert (rated.status_code, rated.json()["detail"]) == (403, arty_live.WITHHELD_REFUSAL)


def damage_the_marks(client, damage):
    path = os.path.join(routes.registry.dir_for(client.user_id), withheld_store.WITHHELD_FILE)
    with open(path, "w", encoding="utf-8") as held:
        held.write(damage)
    return path


def test_the_result_of_a_tool_is_checked_before_the_model_reads_it(sam, cards, monkeypatch):
    rounds = []

    async def calling(base_url, api_key, model, messages, system, options, *tools, **extra):
        rounds.append(json.dumps(messages))
        if len(rounds) > 1:
            yield "delta", "done"
        else:
            yield "tool_calls", [{"id": "c1", "name": "manage_notes", "arguments": {"action": "list"}}]

    assert sam.post("/api/notes", json={"title": SECRET, "content": "x"}).status_code == 200
    monkeypatch.setattr(withheld_tests.agent_loop, "stream_chat_once", calling)
    assert said(ask(sam, "list my notes", enabled_builtin_tools=["manage_notes"])) == "done"
    assert len(rounds) == 2 and "4111" not in rounds[1] and REFUSED in rounds[1]


@pytest.mark.parametrize("damage", ["{", "[]", '{"chat": 5}', "null", ""])
def test_a_damaged_store_of_blocked_messages_lets_nothing_out_while_the_rule_is_on(sam, told, cards, damage):
    chat = chat_with_a_blocked_message(sam)
    damage_the_marks(sam, damage)
    sam.post("/api/chat_stream", json={"endpoint_id": routes.endpoints.list()[0].id, "model": withheld_tests.MODEL,
                                       "messages": [*STOPPED_TURN, CARRY_ON], "session_id": chat, "reply_index": 3})
    assert "4111" not in "".join(told)


def test_a_conversation_without_a_message_of_the_person_is_checked_too(sam, told, cards):
    ask(sam, messages=[reply("hello"), reply(SECRET)])
    assert "4111" not in sent_to_the_model(told)


def test_marks_hold_in_a_conversation_without_a_newest_message(admin, sam, cards):
    chat = chat_with_a_blocked_message(sam)
    is_switched_off(admin, cards)
    answered = reply("ok", question={"status": "answered", "question": "Which card?", "answer": SECRET})
    with routes.user_data.run_as(sam.user_id):
        checked = asyncio.run(withheld_messages.checked_conversation(
            [reply("hello"), answered], routes._plugins_of_this_account(), routes._marked_chat(chat)))
    assert checked.messages == [reply("hello")]


@pytest.fixture
def failing_check(monkeypatch):
    def fail():
        async def broken(self, *_job):
            raise PatternProblem("made up")

        monkeypatch.setattr(PatternRunner, "_ask", broken)

    working = PatternRunner._ask
    return fail, lambda: monkeypatch.setattr(PatternRunner, "_ask", working)


def test_a_failed_check_hides_one_message_of_one_chat_and_no_answered_one_with_the_same_words(sam, told, cards, failing_check):
    fail, work_again = failing_check
    answered = [user("yes"), reply("Good.")]
    other, chat = saved_chat(sam, answered), saved_chat(sam, answered)
    fail()
    assert said(ask(sam, messages=[*answered, user("yes")], session_id=chat, reply_index=3)) == plugin_turn.UNCHECKED_MESSAGE
    work_again()
    ask(sam, messages=[*answered, CARRY_ON], session_id=other, reply_index=3)
    ask(sam, messages=[*answered, user("yes"), reply(plugin_turn.UNCHECKED_MESSAGE), CARRY_ON], session_id=chat, reply_index=5)
    assert [json.loads(sent)[1] for sent in told] == [[*answered, CARRY_ON]] * 2


def test_a_mark_stays_with_its_message_when_older_ones_are_gone(admin, sam, told, cards):
    chat = saved_chat(sam, KEPT)
    first, second = {**user(SECRET), "time": 1000}, {**user(SECRET), "time": 2000}
    ask(sam, messages=[first], session_id=chat, reply_index=1)
    ask(sam, messages=[*STOPPED_TURN, second], session_id=chat, reply_index=3)
    is_switched_off(admin, cards)
    saved = {**user(SECRET), "created": "1970-01-01T00:33:20.500Z"}
    for message in (second, saved):
        ask(sam, messages=[message, reply(REFUSED), CARRY_ON], session_id=chat, reply_index=3)
    assert len(told) == 2 and "4111" not in "".join(told)


def test_a_blocked_message_stays_out_when_only_the_space_around_it_changed(admin, sam, told, cards):
    chat = chat_with_a_blocked_message(sam)
    is_switched_off(admin, cards)
    ask(sam, messages=[user(f"\n  {SECRET} \n"), reply(REFUSED), CARRY_ON], session_id=chat, reply_index=3)
    assert "4111" not in sent_to_the_model(told)


def test_marks_go_with_their_chat(app, admin, sam, told, cards):
    app.include_router(project_routes.router)
    project = sam.post("/api/projects", json={"name": "Bills"}).json()["id"]
    first, second, third = (chat_with_a_blocked_message(sam) for _ in range(3))
    with routes.user_data.run_as(sam.user_id):
        routes.chat_sessions.update(second, project_id=project)
    assert set(marks_of(sam)) == {first, second, third}
    assert sam.delete(f"/api/chat/sessions/{first}").status_code == 200
    assert set(marks_of(sam)) == {second, third}
    assert sam.delete(f"/api/projects/{project}", params={"chats": "delete"}).status_code == 200
    assert set(marks_of(sam)) == {third}
    assert sam.delete("/api/chat/sessions", params={"confirm": "delete-all"}).status_code == 200
    assert marks_of(sam) == {}


def test_marks_go_with_their_plugin_in_every_account(app, admin, sam, told, cards):
    phones = switched_on(admin, plugin("Phones", request=[{**BLOCK, "pattern": "555"}]))
    with signed_in(app, "kim@example.com") as kim:
        chat, other = chat_with_a_blocked_message(sam), chat_with_a_blocked_message(kim)
        ask(kim, "call 555", session_id=other, reply_index=1)
        assert admin.delete(f"/api/plugins/{cards}").status_code == 200
        assert marks_of(sam) == {} and list(marks_of(kim)[other].values()) == [phones]
        assert admin.delete(f"/api/plugins/{phones}").status_code == 200
        assert marks_of(kim) == {}
        assert chat != other


def test_marks_go_with_their_account(app, admin, sam, told, cards):
    app.include_router(auth_routes.router)
    chat_with_a_blocked_message(sam)
    folder = routes.registry.dir_for(sam.user_id)
    assert withheld_store.WITHHELD_FILE in os.listdir(folder)
    assert admin.delete(f"/api/auth/users/{sam.user_id}").status_code == 200
    assert not os.path.exists(folder)


def test_a_chat_that_is_not_saved_leaves_no_mark(sam, told, cards):
    ask(sam, SECRET)
    ask(sam, SECRET, source_session_id="gone")
    assert marks_of(sam) == {}


def test_a_continued_reply_and_a_side_chat_leave_a_blocked_message_of_the_saved_chat_out(admin, sam, told, cards):
    chat = chat_with_a_blocked_message(sam)
    is_switched_off(admin, cards)
    ask(sam, messages=[*STOPPED_TURN, CARRY_ON], source_session_id=chat)
    assert "4111" not in sent_to_the_model(told)


def test_many_messages_are_checked_with_few_questions_to_the_pattern_process(tmp_path, monkeypatch):
    store = PluginStore(str(tmp_path))
    store.change(store.add(read_plugin(json.dumps(plugin("Cards", request=[BLOCK])))).id, enabled=True)
    asked, real = [], PatternRunner._exchange

    async def counted(self, worker, job):
        asked.append(job)
        return await real(self, worker, job)

    monkeypatch.setattr(PatternRunner, "_exchange", counted)
    run = plugin_turn.PluginRun(str(tmp_path), "a")
    texts = ["a line\nand another " * 200] * 500
    assert asyncio.run(run.refusals_of(texts)) == [None] * 500
    assert len(asked) <= sum(map(len, texts)) // 90_000 + 1


def test_one_text_that_cannot_be_checked_does_not_stop_the_others(tmp_path):
    store = PluginStore(str(tmp_path))
    store.change(store.add(read_plugin(json.dumps(plugin("Stuck", request=[{**BLOCK, "pattern": "(a+)+$"}])))).id, enabled=True)
    run = plugin_turn.PluginRun(str(tmp_path), "a")
    found = asyncio.run(run.refusals_of(["hello", test_plugins.FOREVER_LINE, "good morning"]))
    assert [refusal and refusal.reason for refusal in found] == [None, plugin_turn.UNCHECKED_MESSAGE, None]


def rules_run(folder, *patterns):
    store = PluginStore(str(folder))
    for number, pattern in enumerate(patterns):
        made = store.add(read_plugin(json.dumps(plugin(f"Rule {number}", request=[{**BLOCK, "pattern": pattern}]))))
        store.change(made.id, enabled=True)
    return lambda: plugin_turn.PluginRun(str(folder), "a")


def test_fifty_chats_at_once_share_a_few_pattern_processes_and_leave_none_behind(tmp_path, monkeypatch):
    started, real = [], asyncio.create_subprocess_exec

    async def noting(*command, **options):
        started.append(await real(*command, **options))
        return started[-1]

    async def fifty():
        return await asyncio.gather(*(new_run().refusals_of(["hello\nyou", "card 4111"]) for _ in range(50)))

    new_run = rules_run(tmp_path, "4111", "5222", "6333")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", noting)
    found = asyncio.run(fifty())
    assert all(first is None and second.plugin == "Rule 0" for first, second in found)
    assert 1 <= len(started) <= 4
    assert all(process.returncode is not None for process in started)


def test_a_busy_server_does_not_count_as_a_slow_pattern(tmp_path, monkeypatch):
    real = PatternRunner._exchange

    async def while_the_server_is_busy(self, worker, job):
        answer = asyncio.ensure_future(real(self, worker, job))
        await asyncio.sleep(0)
        time.sleep(plugin_patterns.SECONDS_PER_LINE * 2)
        return await answer

    monkeypatch.setattr(PatternRunner, "_exchange", while_the_server_is_busy)
    new_run = rules_run(tmp_path, "4111", "5222", "6333")
    assert asyncio.run(new_run().refusal_of("hello")) is None


@pytest.mark.parametrize("steps, screens", [({"request": [BLOCK]}, 1), ({"reply": [test_plugins.FOOTER]}, 2),
                                            ({"request": [{"do": "add_prefix", "text": "Short:"}]}, 2)],
                         ids=["a rule for messages", "a changed reply", "a changed request"])
def test_a_reply_is_screened_a_second_time_only_when_a_plugin_may_have_changed_it(admin, sam, told, monkeypatch, steps, screens):
    screened, real = [], routes._guarded

    def noting(*asked):
        screened.append(asked)
        return real(*asked)

    monkeypatch.setattr(routes, "_guarded", noting)
    switched_on(admin, plugin(**steps))
    assert said(ask(sam)).startswith("fine") and len(screened) == screens


def test_an_account_does_not_wait_for_the_slow_rules_of_others(tmp_path, monkeypatch):
    waiting, real = [], PatternRunner._exchange

    async def slow_for_others(self, worker, job):
        if job["lines"] == ["slow"]:
            waiting.append(job)
            await asyncio.sleep(60)
        return await real(self, worker, job)

    async def others_that_ended_first():
        others = [asyncio.ensure_future(plugin_turn.PluginRun(str(tmp_path), account).refusal_of("slow"))
                  for account in ("a", "c", "d") for _ in range(4)]
        while len(waiting) < 4:
            await asyncio.sleep(0.01)
        assert await plugin_turn.PluginRun(str(tmp_path), "b").refusal_of("hello") is None
        ended = [other for other in others if other.done()]
        assert {refusal.reason for refusal in await asyncio.gather(*others)} == {plugin_turn.UNCHECKED_MESSAGE}
        return ended

    rules_run(tmp_path, "4111")
    monkeypatch.setattr(PatternRunner, "_exchange", slow_for_others)
    assert asyncio.run(others_that_ended_first()) == []


def test_many_accounts_at_once_leave_only_a_few_processes_waiting(tmp_path):
    async def left_waiting():
        async with PatternRunner(account_id="z") as staying:
            await staying.is_in("a", "b")
            runs = [plugin_turn.PluginRun(str(tmp_path), f"account {number}") for number in range(12)]
            assert await asyncio.gather(*(run.refusal_of("hello") for run in runs)) == [None] * 12
            return len(staying._workers.idle)

    rules_run(tmp_path, "4111")
    assert asyncio.run(left_waiting()) <= plugin_patterns.MAX_IDLE_WORKERS


@pytest.mark.parametrize("field", ["name", "refusal", "reasoning", "reasoning_content", "thinking"])
def test_the_other_texts_of_a_message_are_checked_too(sam, told, cards, field):
    ask(sam, messages=[*KEPT, user("which card?"), reply("the blue one", **{field: SECRET}), CARRY_ON])
    sent = sent_to_the_model(told)
    assert "the blue one" not in sent and all(kept in sent for kept in ("good morning", "hello", "carry on"))


def test_a_message_without_an_answer_is_marked_with_the_next_one(admin, sam, told, cards):
    waiting = [user(SECRET), user("card 4111 again")]
    chat = saved_chat(sam, waiting, title=SECRET[:9])
    assert said(ask(sam, messages=[*waiting, CARRY_ON], session_id=chat, reply_index=3)) == "fine"
    assert len(marks_of(sam)[chat]) == 2
    assert sam.get(f"/api/chat/sessions/{chat}").json()["title"] == "New chat"
    is_switched_off(admin, cards)
    ask(sam, messages=[*waiting, CARRY_ON, reply("fine"), user("go on")], session_id=chat, reply_index=5)
    assert len(told) == 2 and "4111" not in "".join(told)


CALLED = {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "find", "arguments": "{}"}}]}
FOUND = {"role": "tool", "tool_call_id": "c1", "content": "found"}


@pytest.mark.parametrize("stopped", [1, 2, 3], ids=["the call", "its result", "the reply after it"])
def test_a_tool_call_goes_with_its_result_and_the_words_after_it(stopped):
    turn = [user("find it"), CALLED, FOUND, reply("here it is")]
    left = withheld_messages.MarkedChat(None).messages_that_may_leave([*turn, CARRY_ON], frozenset({stopped}))
    assert left == [user("find it"), CARRY_ON]


def test_words_said_before_a_stopped_tool_call_stay():
    turn = [user("find it"), reply("I will look"), CALLED, FOUND, reply("here it is")]
    left = withheld_messages.MarkedChat(None).messages_that_may_leave([*turn, CARRY_ON], frozenset({3}))
    assert left == [user("find it"), reply("I will look"), CARRY_ON]


@pytest.fixture
def tool_context(monkeypatch):
    prompts = []

    async def collected(base_url, api_key, model, messages):
        prompts.append(messages[0]["content"])
        return "a summary"

    async def stops(text):
        return REFUSED if "4111" in text else None

    monkeypatch.setattr(withheld_tests.agent_loop, "run_chat_collected", collected)
    return prompts, SimpleNamespace(base_url="https://models.example.com/v1", api_key="", model="general:14b", endpoints=None,
                                    endpoint_id="", reason_to_leave_out=stops)


MAIL = {"from": "Robin", "subject": "the bill", "body": "see you"}


@pytest.mark.parametrize("action", ["summarize", "check_urgency", "draft_reply"])
@pytest.mark.parametrize("part", MAIL)
def test_a_mail_with_blocked_text_is_not_given_to_a_model(tool_context, action, part):
    prompts, ctx = tool_context
    with pytest.raises(RuntimeError, match="No card numbers"):
        asyncio.run(builtin_tools.email_ai_action(action, {**MAIL, part: SECRET}, "", ctx))
    assert prompts == []
    assert asyncio.run(builtin_tools.email_ai_action(action, MAIL, "", ctx)) == "a summary" and len(prompts) == 1


def test_a_prompt_that_a_tool_writes_is_checked(tool_context):
    prompts, ctx = tool_context
    with pytest.raises(RuntimeError, match="No card numbers"):
        asyncio.run(builtin_tools._model_reply(f"Read this page: {SECRET}", ctx))
    assert prompts == []
    assert asyncio.run(builtin_tools._model_reply("Read this page", ctx)) == "a summary"


@pytest.mark.parametrize("title, shown", [(SECRET, ""), ("Bills", "Bills")])
def test_artybox_gets_no_marked_message_after_the_rule_is_off(app, admin, sam, told, cards, title, shown):
    app.include_router(artybox_link.router)
    chat = chat_with_a_blocked_message(sam)
    is_switched_off(admin, cards)
    body = {"title": title, "messages": [*STOPPED_TURN, *KEPT], "session_id": chat}
    assert sam.post("/api/artybox/chat", json=body).json() == {"title": shown, "messages": KEPT}


def slow_when(monkeypatch, is_slow):
    asked, real = [], PatternRunner._exchange

    async def exchange(self, worker, job):
        asked.append(job["lines"] if "lines" in job else [job["text"]])
        if is_slow(asked[-1]):
            await asyncio.sleep(60)
        return await real(self, worker, job)

    monkeypatch.setattr(PatternRunner, "_exchange", exchange)
    return asked


def test_lines_that_took_too_long_together_are_checked_one_by_one(tmp_path, monkeypatch):
    new_run = rules_run(tmp_path, "4111")
    asked = slow_when(monkeypatch, lambda lines: len(lines) > 1)
    assert asyncio.run(new_run().refusal_of("hello\nyou")) is None
    assert asyncio.run(new_run().refusal_of("hello\ncard 4111\nyou")).reason.endswith(BLOCK["reason"])
    assert asked == [["hello", "you"], ["hello"], ["you"], ["hello", "card 4111", "you"], ["hello"], ["card 4111"]]


def test_a_check_that_ran_into_the_time_limit_costs_its_whole_time(tmp_path, monkeypatch):
    slow_when(monkeypatch, lambda lines: True)
    worked = plugin_patterns.WorkedTime()

    async def twice():
        async with PatternRunner(seconds_per_line=0.1, worked=worked) as patterns:
            for _ in range(2):
                with pytest.raises(PatternProblem, match="took longer"):
                    await patterns.is_in("a", "b")

    asyncio.run(twice())
    assert worked() == pytest.approx(0.2)
