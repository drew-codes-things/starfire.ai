from __future__ import annotations

import logging
import os

from atomic_io import UnreadableStoreKept, atomic_write_json, holds_file_lock, json_kept_in_place, set_aside_unreadable

logger = logging.getLogger(__name__)

WITHHELD_FILE = "withheld_messages.json"
MARKS_UNREADABLE = ("Nothing of this chat is sent, copied or exported, because starfire cannot read which of its messages a "
                    "plugin blocked. Ask an admin to decide under Settings, Plugins.")


class MarksUnreadable(OSError):
    pass


class WithheldStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, WITHHELD_FILE)

    def _held(self) -> dict:
        try:
            return json_kept_in_place(self.path, dict)
        except FileNotFoundError:
            return {}

    def marks(self, chat_id: str) -> dict[str, str]:
        try:
            marks = self._held().get(chat_id, {})
        except UnreadableStoreKept as error:
            raise MarksUnreadable(MARKS_UNREADABLE) from error
        if not isinstance(marks, dict):
            logger.error("the marks of chat %s in %s are damaged, so nothing of it leaves", chat_id, self.path)
            raise MarksUnreadable(MARKS_UNREADABLE)
        return marks

    def is_damaged(self) -> bool:
        try:
            return not all(isinstance(marks, dict) for marks in self._held().values())
        except UnreadableStoreKept:
            return True

    @holds_file_lock()
    def go_on_without_damaged_marks(self) -> None:
        try:
            held = self._held()
        except UnreadableStoreKept:
            set_aside_unreadable(self.path)
            return
        atomic_write_json(self.path, {chat_id: marks for chat_id, marks in held.items() if isinstance(marks, dict)})

    @holds_file_lock()
    def withhold(self, chat_id: str, mark: str, plugin_id: str) -> None:
        marks = self.marks(chat_id)
        atomic_write_json(self.path, {**self._held(), chat_id: {**marks, mark: plugin_id}})

    @holds_file_lock()
    def release(self, chat_id: str, mark: str) -> None:
        self._drop_marks(lambda held_chat, held_mark, _plugin: (held_chat, held_mark) == (chat_id, mark))

    @holds_file_lock()
    def forget_plugin(self, plugin_id: str) -> None:
        self._drop_marks(lambda _chat, _mark, held_plugin: held_plugin == plugin_id)

    @holds_file_lock()
    def keep_chats(self, chat_ids: set[str]) -> None:
        self._change(lambda held: {chat_id: marks for chat_id, marks in held.items() if chat_id in chat_ids})

    def _drop_marks(self, is_dropped) -> None:
        def without_dropped(chat_id: str, marks):
            return {mark: plugin_id for mark, plugin_id in marks.items() if not is_dropped(chat_id, mark, plugin_id)} \
                if isinstance(marks, dict) else marks

        self._change(lambda held: {chat_id: without_dropped(chat_id, marks) for chat_id, marks in held.items()})

    def _change(self, changed) -> None:
        try:
            held = self._held()
        except UnreadableStoreKept as error:
            logger.warning("nothing was removed from the marks of blocked messages: %s", error.detail)
            return
        kept = {chat_id: marks for chat_id, marks in changed(held).items() if marks != {}}
        if kept != held:
            atomic_write_json(self.path, kept)
