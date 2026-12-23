from __future__ import annotations

import logging
import os
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone

from atomic_io import atomic_write_json, holds_file_lock, read_json_store
from connection_health import MAX_MODEL_ID_CHARS
from server_events import MODEL_ERROR, Event
from usage_store import UsageEntry, UsageStore

logger = logging.getLogger(__name__)

ERRORS_FILE = "model_errors.json"
MAX_DAYS = 90
MAX_MODELS_PER_DAY = 200
MAX_FILE_BYTES = 1_000_000
OTHER_MODELS = "(other models)"
DAY_CHARS = len("2026-12-23")


def today() -> date:
    return datetime.now(timezone.utc).date()


def last_days(count: int) -> list[str]:
    newest = today()
    return [(newest - timedelta(days=back)).isoformat() for back in range(count)]


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


class ModelErrorStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, ERRORS_FILE)

    def by_day(self) -> dict[str, dict[str, int]]:
        raw = read_json_store(self.path, dict) or {}
        return {day: {model: _count(errors) for model, errors in models.items()}
                for day, models in raw.items() if isinstance(models, dict)}

    def _takes_new_names(self, models: dict[str, int]) -> bool:
        file_bytes = os.path.getsize(self.path) if os.path.exists(self.path) else 0
        return len(models) < MAX_MODELS_PER_DAY and file_bytes < MAX_FILE_BYTES

    @holds_file_lock()
    def count(self, provider: str, model: str, day: str) -> None:
        kept_days = {day, *last_days(MAX_DAYS)}
        days = {name: models for name, models in self.by_day().items() if name in kept_days}
        models = days.setdefault(day, {})
        name = model_key(provider, model[:MAX_MODEL_ID_CHARS])
        if name not in models and not self._takes_new_names(models):
            name = model_key(provider, OTHER_MODELS)
        models[name] = models.get(name, 0) + 1
        atomic_write_json(self.path, days)


def model_key(provider: str, model: str) -> str:
    return f"{provider}/{model}" if model else provider


def count_model_error(data_dir: str, event: Event, is_listed: Callable[[str], bool]) -> None:
    if event.name == MODEL_ERROR:
        model = event.facts["model"] if is_listed(event.facts["model"]) else OTHER_MODELS
        ModelErrorStore(data_dir).count(event.facts["provider"], model, event.created[:DAY_CHARS])


@dataclass
class Figures:
    replies: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    errors: int = 0

    def add_reply(self, entry: UsageEntry) -> None:
        self.replies += 1
        self.input_tokens += _count(entry.input_tokens)
        self.output_tokens += _count(entry.output_tokens)

    def add_errors(self, errors: int) -> None:
        self.errors += errors


def _entries_of_every_account(account_dirs: Iterable[str]) -> tuple[list[UsageEntry], int]:
    entries, unreadable = [], 0
    for account_dir in account_dirs:
        try:
            entries += UsageStore(account_dir).entries()
        except OSError as error:
            unreadable += 1
            logger.warning("the analytics leave out one account: %s", error)
    return entries, unreadable


def report(data_dir: str, account_dirs: Iterable[str], days: int) -> dict:
    window = last_days(days)
    total, by_model = Figures(), defaultdict(Figures)
    by_day = {day: Figures() for day in window}
    entries, unreadable = _entries_of_every_account(account_dirs)
    for entry in entries:
        day = str(entry.timestamp)[:DAY_CHARS]
        if day in by_day:
            for figures in (total, by_day[day], by_model[model_key(entry.provider, entry.model)]):
                figures.add_reply(entry)
    for day, models in ModelErrorStore(data_dir).by_day().items():
        if day in by_day:
            for model, errors in models.items():
                for figures in (total, by_day[day], by_model[model]):
                    figures.add_errors(errors)
    busiest_first = sorted(by_model.items(), key=lambda named: (-named[1].replies, -named[1].errors, named[0]))
    return {"days": days, "totals": asdict(total), "unreadable_accounts": unreadable,
            "by_model": [{"model": model, **asdict(figures)} for model, figures in busiest_first],
            "by_day": [{"day": day, **asdict(figures)} for day, figures in by_day.items()]}
