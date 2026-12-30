from __future__ import annotations

from fastapi import HTTPException

from channel_store import Message
from config import config
from plugin_turn import PluginRun, Refusal
from withheld_messages import unquoted

RULES_FOR_EVERYONE = None


def _read_by_a_rule(texts: list[str]) -> str:
    return "\n".join([*texts, *(line for text in texts for line in unquoted(text))])


def _texts_of(message: Message) -> list[str]:
    documents = [text for document in message.documents for text in (document["name"], document["text"])]
    return [message.text, *(held["name"] for held in message.files), *documents]


async def require_allowed(account_id: str, texts: list[str]) -> None:
    refusal = await PluginRun(config.data_dir, account_id).refusal_of(_read_by_a_rule(texts))
    if refusal:
        raise HTTPException(400, refusal.reason)


async def allowed_for_the_model(messages: list[Message], instructions: str) -> list[Message]:
    texts = [*(_read_by_a_rule(_texts_of(message)) for message in messages), _read_by_a_rule([instructions])]
    refusals = await PluginRun(config.data_dir, RULES_FOR_EVERYONE).refusals_of(texts)
    *_, of_the_question, of_the_instructions = refusals
    if of_the_question or of_the_instructions:
        raise HTTPException(400, (of_the_question or of_the_instructions).reason)
    return [message for message, refusal in zip(messages, refusals) if not refusal]


async def checked_answer(text: str) -> tuple[str, Refusal | None]:
    plugins = PluginRun(config.data_dir, RULES_FOR_EVERYONE)
    shown = await plugins.changed_text(text)
    return shown, await plugins.refusal_of(_read_by_a_rule([shown]))
