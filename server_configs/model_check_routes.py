from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import model_capabilities
import model_checks
import routes
from app_keys import MAX_ENDPOINT_ID_CHARS, MAX_MODEL_NAME_CHARS
from check_questions import AREA_NAMES
from config import config

router = APIRouter(prefix="/api")


class CheckBody(BaseModel):
    endpoint_id: str = Field(min_length=1, max_length=MAX_ENDPOINT_ID_CHARS)
    model: str = Field(default="", max_length=MAX_MODEL_NAME_CHARS)


def _result_view(endpoint, listed: dict) -> dict | None:
    result = model_checks.ModelCheckStore(config.data_dir).get(endpoint.id, listed["id"])
    if not model_checks.is_settled(result, listed, time.time()):
        return None
    areas = [{"name": AREA_NAMES[area], "right": counts[0], "asked": counts[1]}
             for area, counts in result.areas.items() if counts[1]]
    return {"tool_tier": result.tier, "finished": result.finished, "areas": areas,
            "was_given_up": result.was_given_up}


def _model_view(endpoint, listed: dict, connection: str) -> dict:
    model = listed["id"]
    facts = routes._model_facts(endpoint, model)
    return {"endpoint_id": endpoint.id, "connection": connection, "model": model,
            "tool_tier": model_capabilities.tool_tier(facts), "result": _result_view(endpoint, listed),
            "state": routes.checks.state_of(endpoint.id, model), "problem": routes.checks.problem_of(endpoint.id, model),
            "not_checked_because": routes._reason_not_to_check(endpoint)}


@router.get("/model-checks")
async def list_model_checks():
    known, labels = routes.endpoints.list(), routes._connection_labels()
    await routes.connection_health.check_unchecked([endpoint.id for endpoint in known])
    states = [(endpoint, routes.connection_health.state(endpoint.id)) for endpoint in known]
    return {"models": [_model_view(endpoint, listed, labels.get(endpoint.id, ""))
                       for endpoint, state in states if state for listed in state.models]}


@router.post("/model-checks")
async def start_model_check(body: CheckBody):
    endpoint = routes.endpoints.get(body.endpoint_id)
    if not endpoint:
        raise HTTPException(404, "endpoint not found")
    if reason := routes._reason_not_to_check(endpoint):
        raise HTTPException(400, reason)
    if not body.model:
        return {"started": routes.checks.start_those_that_need_the_button(endpoint.id)}
    await routes._require_listed_model(endpoint, body.model)
    routes.checks.start_over(endpoint.id, body.model)
    return {"state": routes.checks.state_of(endpoint.id, body.model)}
