from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

import analytics
import routes
import server_events
import user_data
from config import config

router = APIRouter(prefix="/api/analytics")
DEFAULT_DAYS = 30


def count_model_error(event: server_events.Event) -> None:
    analytics.count_model_error(config.data_dir, event, routes.connection_health.lists_model)


server_events.subscribe(count_model_error)


@router.get("")
def show_analytics(days: Annotated[int, Query(ge=1, le=analytics.MAX_DAYS)] = DEFAULT_DAYS):
    accounts = user_data.registry
    return analytics.report(config.data_dir, map(accounts.dir_for, accounts.user_ids()), days)
