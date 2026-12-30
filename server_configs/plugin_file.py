from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from chat_options import ChatOptions
from content_screen import BLANK_LETTERS, INVISIBLE_JOINERS

MAX_FILE_CHARS = 64_000
MAX_STEPS = 20
MAX_NAME_CHARS = 80
MAX_VERSION_CHARS = 40
MAX_MODEL_CHARS = 200
MAX_REQUEST_TEXT_CHARS = 8000
MAX_REPLY_TEXT_CHARS = 500
MAX_PATTERN_CHARS = 500
EMOJI_STYLES = "\ufe0e\ufe0f"
LINE_CHARACTERS = "\n\t" + EMOJI_STYLES
CONTROL_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
BLANK_CHARACTERS = BLANK_LETTERS | INVISIBLE_JOINERS | frozenset("\u17b4\u17b5\u180b\u180c\u180d\u180f\U0001d159")
MARKUP = re.compile(r"[<>&*_`\[\]#|~\\${}^@]|://|www\.", re.IGNORECASE)
STARTS_LIKE_MARKUP = re.compile(r"[-+=(:!]|\d+[.)](\s|$)")
HIDDEN_MARK = "•••"
SETTING_WORDS = {
    "temperature": "the temperature", "top_p": "top p", "top_k": "top k", "num_predict": "the longest reply in tokens",
    "num_ctx": "the context window in tokens", "repeat_penalty": "the repeat penalty", "seed": "the seed",
}
ONLY_LOWERED = frozenset({"num_predict", "num_ctx"})
Area = Literal["system_prompt", "model", "settings", "message", "reply"]
AREA_WORDS = {
    "system_prompt": "the system prompt of a chat", "model": "which model answers", "settings": "the chat settings",
    "message": "the newest message, before it is sent", "reply": "the text of a reply, before it is shown and saved",
}


class PluginError(ValueError):
    pass


def does_not_show(character: str) -> bool:
    return unicodedata.category(character) in CONTROL_CATEGORIES or character in BLANK_CHARACTERS


def shown_whole(text: str, allowed: str = EMOJI_STYLES) -> str:
    if any(does_not_show(character) and character not in allowed for character in text):
        raise ValueError("holds characters that do not show on screen")
    return text


def plain_reply_text(text: str) -> str:
    kept = shown_whole(text).strip()
    if MARKUP.search(kept) or STARTS_LIKE_MARKUP.match(kept):
        raise ValueError("must be plain text: no web addresses, none of < > & * _ ` [ ] # | ~ \\ $ { } ^ @, and it may "
                         "not start with a sign or a list number")
    return kept


def needed_plain_text(text: str) -> str:
    kept = plain_reply_text(text)
    if not kept:
        raise ValueError("may not be empty")
    return kept


def shown_name(text: str) -> str:
    return shown_whole(needed_plain_text(text), allowed="")


def request_text(text: str) -> str:
    if not text.strip():
        raise ValueError("may not be empty")
    return shown_whole(text, LINE_CHARACTERS)


def pattern_text(pattern: str) -> str:
    return shown_whole(pattern)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class AddToSystemPrompt(_Strict):
    do: Literal["add_to_system_prompt"]
    text: str = Field(max_length=MAX_REQUEST_TEXT_CHARS)
    _text = field_validator("text")(request_text)

    def words(self) -> str:
        return f"Adds to the end of the system prompt: “{self.text}”"


class ReplaceInSystemPrompt(_Strict):
    do: Literal["replace_in_system_prompt"]
    find: str = Field(max_length=MAX_REQUEST_TEXT_CHARS)
    text: str = Field(max_length=MAX_REQUEST_TEXT_CHARS)
    _find = field_validator("find")(request_text)

    @field_validator("text")
    @classmethod
    def text_shows(cls, text: str) -> str:
        return shown_whole(text, LINE_CHARACTERS)

    def words(self) -> str:
        if not self.text:
            return f"Removes “{self.find}” from the system prompt"
        return f"Replaces “{self.find}” in the system prompt with “{self.text}”"


class SetModel(_Strict):
    do: Literal["set_model"]
    model: str = Field(max_length=MAX_MODEL_CHARS)
    _model = field_validator("model")(request_text)

    def words(self) -> str:
        return (f"Sends every message to the model “{self.model}”, whatever model was picked and also when it runs on "
                "another server, for accounts that may use it")


class SetSetting(_Strict):
    do: Literal["set_setting"]
    setting: Literal["temperature", "top_p", "top_k", "num_predict", "num_ctx", "repeat_penalty", "seed"]
    value: int | float

    @model_validator(mode="after")
    def value_is_accepted(self):
        try:
            ChatOptions.model_validate({self.setting: self.value})
        except ValidationError as error:
            raise ValueError(f"{self.value} is outside what {self.setting} accepts") from error
        return self

    def words(self) -> str:
        limit = ", unless the chat already has a lower one" if self.setting in ONLY_LOWERED else ""
        return f"Sets {SETTING_WORDS[self.setting]} to {self.value}{limit}"


class AddPrefix(_Strict):
    do: Literal["add_prefix"]
    text: str = Field(max_length=MAX_REQUEST_TEXT_CHARS)
    _text = field_validator("text")(request_text)

    def words(self) -> str:
        return f"Puts in front of each new message that is sent: “{self.text}”"


class Block(_Strict):
    do: Literal["block"]
    pattern: str = Field(min_length=1, max_length=MAX_PATTERN_CHARS)
    reason: str = Field(max_length=MAX_REPLY_TEXT_CHARS)
    _pattern = field_validator("pattern")(pattern_text)
    _reason = field_validator("reason")(needed_plain_text)

    def words(self) -> str:
        return (f"Does not send a message with a line that matches the pattern “{self.pattern}”, and says why: "
                f"“{self.reason}”")


class ReplaceInReply(_Strict):
    do: Literal["replace"]
    pattern: str = Field(min_length=1, max_length=MAX_PATTERN_CHARS)
    text: str = Field(max_length=MAX_REPLY_TEXT_CHARS)
    _pattern = field_validator("pattern")(pattern_text)
    _text = field_validator("text")(plain_reply_text)

    def words(self) -> str:
        if not self.text:
            return f"Removes from a reply what matches the pattern “{self.pattern}”"
        return f"Replaces in a reply what matches the pattern “{self.pattern}” with “{self.text}”"


class HideInReply(_Strict):
    do: Literal["hide"]
    pattern: str = Field(min_length=1, max_length=MAX_PATTERN_CHARS)
    _pattern = field_validator("pattern")(pattern_text)

    @property
    def text(self) -> str:
        return HIDDEN_MARK

    def words(self) -> str:
        return f"Shows {HIDDEN_MARK} in a reply instead of what matches the pattern “{self.pattern}”"


class AddFooter(_Strict):
    do: Literal["add_footer"]
    text: str = Field(max_length=MAX_REPLY_TEXT_CHARS)
    _text = field_validator("text")(needed_plain_text)

    def words(self) -> str:
        return f"Adds under each reply: “{self.text}”"


AREAS = {
    AddToSystemPrompt: "system_prompt", ReplaceInSystemPrompt: "system_prompt", SetModel: "model", SetSetting: "settings",
    AddPrefix: "message", Block: "message", ReplaceInReply: "reply", HideInReply: "reply", AddFooter: "reply",
}
RequestStep = Annotated[AddToSystemPrompt | ReplaceInSystemPrompt | SetModel | SetSetting | AddPrefix | Block,
                        Field(discriminator="do")]
ReplyStep = Annotated[ReplaceInReply | HideInReply | AddFooter, Field(discriminator="do")]


class PluginFile(_Strict):
    starfire_plugin: Literal[1]
    name: str = Field(max_length=MAX_NAME_CHARS)
    version: str = Field(max_length=MAX_VERSION_CHARS)
    touches: list[Area]
    request: list[RequestStep] = Field(default=[], max_length=MAX_STEPS)
    reply: list[ReplyStep] = Field(default=[], max_length=MAX_STEPS)
    _shown = field_validator("name", "version")(shown_name)

    @field_validator("starfire_plugin", mode="before")
    @classmethod
    def format_is_a_whole_number(cls, version):
        if type(version) is not int:
            raise ValueError("must be the number 1")
        return version

    @model_validator(mode="after")
    def steps_stay_in_what_it_touches(self):
        steps = [*self.request, *self.reply]
        if not steps:
            raise ValueError("the plugin has no steps")
        undeclared = sorted({AREAS[type(step)] for step in steps} - set(self.touches))
        if undeclared:
            raise ValueError(f"the steps change {', '.join(undeclared)}, which is not listed under touches")
        return self

    def touches_words(self) -> list[str]:
        return [words for area, words in AREA_WORDS.items() if area in self.touches]

    def words(self) -> list[str]:
        return [step.words() for step in (*self.request, *self.reply)]

    @property
    def has_a_rule(self) -> bool:
        return any(isinstance(step, (Block, HideInReply)) for step in (*self.request, *self.reply))

    def patterns(self) -> list[str]:
        return [step.pattern for step in (*self.request, *self.reply) if isinstance(step, (Block, ReplaceInReply, HideInReply))]

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.model_dump(), sort_keys=True).encode()).hexdigest()


def _refuse_constant(name: str):
    raise ValueError(f"{name} is not a number")


def _problem_text(error: ValidationError) -> str:
    return "; ".join(f"{'.'.join(str(part) for part in issue['loc']) or 'plugin'}: {issue['msg']}" for issue in error.errors())


def checked_plugin(content) -> PluginFile:
    try:
        return PluginFile.model_validate(content)
    except ValidationError as error:
        raise PluginError(f"this plugin cannot be used - {_problem_text(error)}") from error


def read_plugin(text: str) -> PluginFile:
    if len(text) > MAX_FILE_CHARS:
        raise PluginError(f"a plugin file may have at most {MAX_FILE_CHARS} characters")
    try:
        content = json.loads(text, parse_constant=_refuse_constant)
    except (ValueError, RecursionError) as error:
        raise PluginError(f"this file is not a plugin: {error}") from error
    return checked_plugin(content)
