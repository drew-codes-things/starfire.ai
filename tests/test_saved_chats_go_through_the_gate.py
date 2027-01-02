import ast
import os
from collections.abc import Iterator

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "server_configs")
FIELDS = frozenset({"messages", "compactions"})
WHOLE_CHAT = frozenset({"asdict", "astuple", "vars", "deepcopy", "attrgetter"})
CHATS_FILE = "chat_sessions.json"
THE_GATE = frozenset({"messages_that_may_leave", "title_that_may_leave", "pass_marks_to", "holds_back", "what_may_leave",
                      "checked_conversation"})
THE_STORE = {
    "chat_session_store.py:ChatSessionStore.__init__": {"'chat_sessions.json'"},
    "chat_session_store.py:ChatSessionStore._load": {"item.get('compactions')", "item.get('messages')"},
    "chat_session_store.py:ChatSessionStore._save": {"asdict(s)"},
    "chat_session_store.py:ChatSessionStore.append_message": {"session.messages"},
    "chat_session_store.py:ChatSessionStore.clone": {"copy.deepcopy(messages)", "copy.deepcopy(source.params)"},
    "chat_session_store.py:ChatSessionStore.compact": {"session.compactions", "session.messages"},
    "chat_session_store.py:ChatSessionStore.list": {"s.messages"},
    "chat_session_store.py:ChatSessionStore.place_reply": {"session.messages"},
    "chat_session_store.py:ChatSessionStore.undo_compaction": {"latest['messages']", "session.compactions", "session.messages"},
    "chat_session_store.py:ChatSessionStore.update_keeping_answers": {"fields.get('messages')", "fields['messages']", "session.messages"},
}
STAYS_WITH_THE_PERSON = {
    "chat_questions.py:_with_compacted": {"compaction.get('messages')", "session.compactions", "session.messages"},
    "routes.py:_imported_chat": {"inner.get('messages')"},
    "routes.py:_mark_the_answer": {"session.messages"},
    "routes.py:_messages_for_the_reader": {"session.messages"},
    "routes.py:_oauth_auth_for": {"asdict(tokens)"},
    "routes.py:_offered_tool_schemas": {"session.messages"},
    "routes.py:_refuse_an_app_that_would_drop_blocked_messages": {"session.messages"},
    "routes.py:_refuse_rewriting_under_a_running_reply": {"session.messages"},
    "routes.py:_session_summary": {"s.messages"},
    "routes.py:_tool_request": {"session.messages"},
    "routes.py:_with_hidden_sources_kept": {"session.messages"},
    "routes.py:chat_context_breakdown": {"session.compactions", "session.messages"},
    "routes.py:create_chat_session": {"session.messages"},
    "routes.py:update_chat_session": {"fields.get('messages')", "fields['messages']"},
    "user_data.py:": {"'chat_sessions.json'"},
}
ONLY_LOOKED_THROUGH_FOR_FILE_IDS = {
    "chat_session_store.py:ChatSessionStore.add_many": {"item.get('messages')"},
    "chat_session_store.py:ChatSessionStore.update": {"fields.get('messages')", "fields['messages']"},
    "routes.py:_keep_files_of_a_saved_question": {"body.messages"},
    "routes.py:_use_files_in_the_temporary_chat": {"body.messages"},
}
READ_AGAIN_BESIDE_THE_GATE = {
    "routes.py:_compacted": {"session.messages"},
    "routes.py:_exported_chat": {"asdict(session)", "session.compactions"},
    "routes.py:_question_of": {"chat.messages"},
}
SENT_BY_AN_APP = {
    "app_key_api.py:answer": {"sent['messages']"},
    "app_key_api.py:answer_counted": {"body['messages']"},
    "app_key_api.py:arty_rules": {"body['messages']"},
    "app_key_api.py:caller_of": {"body['messages']"},
    "app_key_api.py:check_request_shape": {"body.get('messages')"},
    "app_key_api.py:forward_stream": {"body['messages']"},
    "app_key_api.py:forward_whole": {"body['messages']"},
    "app_key_api.py:standard_fields_only": {"body['messages']"},
    "app_key_api.py:translated_events": {"body['messages']"},
    "app_key_api.py:under_arty_rules": {"body['messages']"},
    "app_key_api.py:without_blocked_messages": {"checked.messages"},
}
AFTER_THE_GATE = {
    "plugin_turn.py:PluginRun._requested_by": {"request.messages"},
    "routes.py:_answer_after_the_checks": {"body.messages", "leaving.messages"},
    "routes.py:_answer_or_remember": {"checked.messages"},
    "routes.py:_answer_turn": {"body.messages", "changed.messages", "sent.messages"},
    "routes.py:_context_after_an_answer.context_and_request": {"body.messages"},
    "routes.py:_guarded": {"body.messages"},
    "routes.py:_model_named_in": {"body.messages"},
    "routes.py:_pick_without_plugins": {"body.messages"},
    "routes.py:_quick_prompt": {"body.messages"},
    "routes.py:_remember_command_text": {"body.messages"},
    "routes.py:_turn_starts_with_untrusted_content": {"body.messages"},
    "routes.py:_with_system_and_messages": {"body.messages"},
    "thread_routes.py:answer_without_tools": {"leaving.messages"},
}
MADE_UP_QUESTIONS = {
    "model_checks.py:ask": {"question.messages"},
}
KNOWN = {**THE_STORE, **STAYS_WITH_THE_PERSON, **READ_AGAIN_BESIDE_THE_GATE, **SENT_BY_AN_APP, **AFTER_THE_GATE,
         **MADE_UP_QUESTIONS, **ONLY_LOOKED_THROUGH_FOR_FILE_IDS}


def _called(node: ast.AST) -> str:
    if not isinstance(node, ast.Call):
        return ""
    return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")


def _holds_a_field_name(nodes) -> bool:
    return any(isinstance(node, ast.Constant) and node.value in FIELDS for node in nodes)


def _reads_a_chat(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr in FIELDS and isinstance(node.ctx, ast.Load) or node.attr == "__dict__"
    if isinstance(node, ast.Subscript):
        return isinstance(node.ctx, ast.Load) and _holds_a_field_name([node.slice])
    if isinstance(node, ast.Constant):
        return node.value == CHATS_FILE
    return _called(node) in WHOLE_CHAT or (_called(node) in ("get", "getattr", "pop", "getitem") and _holds_a_field_name(node.args))


def _names_chats(tree: ast.AST) -> bool:
    return any("chat_sessions" in (getattr(node, "attr", ""), getattr(node, "id", "")) or
               isinstance(node, ast.ClassDef) and node.name == "ChatSession" for node in ast.walk(tree))


def reads_beside_the_gate(source: str) -> Iterator[tuple[str, str]]:
    tree = ast.parse(source)
    may_hold_a_whole_chat = _names_chats(tree)

    def visit(node: ast.AST, names: tuple[str, ...]) -> Iterator[tuple[str, str]]:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = (*names, node.name)
        if _called(node) in THE_GATE:
            return
        if _reads_a_chat(node) and (may_hold_a_whole_chat or _called(node) not in WHOLE_CHAT):
            yield ".".join(names), ast.unparse(node)
        for child in ast.iter_child_nodes(node):
            yield from visit(child, names)

    return visit(tree, ())


def _server_scripts() -> Iterator[tuple[str, str]]:
    yield "server.py", os.path.join(ROOT, "server.py")
    for folder, _folders, names in os.walk(SERVER):
        yield from ((name, os.path.join(folder, name)) for name in names if name.endswith(".py"))


def _places() -> dict[str, set[str]]:
    places: dict[str, set[str]] = {}
    for name, path in _server_scripts():
        with open(path, encoding="utf-8") as script:
            for place, read in reads_beside_the_gate(script.read()):
                places.setdefault(f"{name}:{place}", set()).add(read)
    return places


def test_every_place_that_reads_a_saved_chat_takes_it_through_the_gate_or_is_known():
    unknown = {place: reads - KNOWN.get(place, set()) for place, reads in _places().items()}
    assert {place: reads for place, reads in unknown.items() if reads} == {}


def test_no_known_place_is_left_over():
    found = _places()
    assert {place: reads - found.get(place, set()) for place, reads in KNOWN.items() if reads - found.get(place, set())} == {}


@pytest.mark.parametrize("line", [
    "send(session.messages)", "send([m for c in chat.compactions for m in c])", "send(asdict(session))", "send(vars(session))",
    "send(getattr(session, 'messages'))", "send(kept['messages'])", "send(kept.get('messages') or [])", "send(session.__dict__)",
    "json.load(open('chat_sessions.json'))", "send([s.messages for s in chat_sessions.all()], may_leave(1))",
])
def test_a_new_place_that_reads_a_chat_another_way_is_found(line):
    source = f"def new_place():\n    chat = chat_sessions.get('c1')\n    {line}\n"
    assert [place for place, _read in reads_beside_the_gate(source)][:1] == ["new_place"]


@pytest.mark.parametrize("line", ["send(marked.messages_that_may_leave(session.messages))", "session.messages = []",
                                  "await what_may_leave(chat.messages, plugins, marked)", "send(session.title)"])
def test_the_gate_itself_and_writing_are_fine(line):
    assert list(reads_beside_the_gate(f"async def place():\n    {line}\n")) == []
