from __future__ import annotations

import json
import re

from fastapi import HTTPException
from pydantic import BaseModel, model_validator

HALF_A_CHARACTER = "a text in this request holds half of a character, which cannot be kept"
HALVES = re.compile(r"[\ud800-\udfff]")
REPLACEMENT_CHARACTER = "\ufffd"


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


def with_whole_texts(row: dict) -> dict:
    return {name: HALVES.sub(REPLACEMENT_CHARACTER, value) if isinstance(value, str) else value
            for name, value in row.items()}


class WritableBody(BaseModel):

    @model_validator(mode="before")
    @classmethod
    def _holds_only_whole_characters(cls, body):
        refuse_unwritable(body)
        return body
