from __future__ import annotations

import json
import re
import unicodedata

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError, model_validator

HALF_A_CHARACTER = "a text in this request holds half of a character, which cannot be kept"
HALVES = re.compile(r"[\ud800-\udfff]")
REPLACEMENT_CHARACTER = "\ufffd"
HIDDEN_CHARACTER_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp"})
BLANK_LOOKING_LETTERS = frozenset("\u115f\u1160\u2800\u3164\uffa0")
UNSEEN_MARK = re.compile("[\u034f\u17b4\u17b5\u180b-\u180d\u180f\ufe00-\ufe0e\U000e0100-\U000e01ef]|(?<=[^\\W\\d])\ufe0f")
WRONG_FORM = "that request does not have the expected form"
EMOJI_JOINER = "\u200d"


class UnwritableText(ValueError):
    pass


def holds_lone_surrogate(value) -> bool:
    try:
        json.dumps(value, ensure_ascii=False, default=repr).encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def require_writable(value) -> None:
    if holds_lone_surrogate(value):
        raise UnwritableText(HALF_A_CHARACTER)


def refuse_unwritable(value) -> None:
    try:
        require_writable(value)
    except UnwritableText as error:
        raise HTTPException(400, HALF_A_CHARACTER) from error


def _is_unseen(character: str) -> bool:
    return unicodedata.category(character) in HIDDEN_CHARACTER_CATEGORIES or character in BLANK_LOOKING_LETTERS


def holds_unseen(name: str) -> bool:
    return bool(UNSEEN_MARK.search(name)) or any(map(_is_unseen, name))


def without_unseen(name: str) -> str:
    if not holds_unseen(name):
        return name
    kept = [""]
    for character in name:
        if character.isspace():
            kept.append(" ")
        elif not _is_unseen(character) and not UNSEEN_MARK.search(kept[-1] + character):
            kept.append(character)
    return "".join(kept)


def holds_only_emoji_joins(name: str) -> bool:
    unjoined = "".join(character for character, following in zip(name, name[1:] + " ")
                       if character != EMOJI_JOINER or unicodedata.category(following) != "So")
    return holds_unseen(name) and not holds_unseen(unjoined)


def with_whole_texts(row: dict) -> dict:
    return {name: HALVES.sub(REPLACEMENT_CHARACTER, value) if isinstance(value, str) else value
            for name, value in row.items()}


def with_whole_name(row: dict) -> dict:
    return {**row, **with_whole_texts({field: value for field, value in row.items() if field == "name"})}


class WritableBody(BaseModel):

    @model_validator(mode="before")
    @classmethod
    def _holds_only_whole_characters(cls, body):
        refuse_unwritable(body)
        return body


class FormCheckedBody(WritableBody):

    @model_validator(mode="wrap")
    @classmethod
    def _says_plainly_that_the_form_is_wrong(cls, body, check):
        try:
            return check(body)
        except ValidationError as error:
            raise HTTPException(400, WRONG_FORM) from error
