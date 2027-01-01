from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import search_server
import web_search

TEST_QUERY = "lighthouse"
MOST_RESULTS_COUNTED = 100

router = APIRouter(prefix="/api/search-server")


class SearchServerBody(BaseModel):
    address: str


def _told() -> dict:
    return {"address": search_server.setting().address(), "from_environment": search_server.address_from_environment()}


@router.get("")
async def get_search_server():
    return _told()


@router.put("")
async def set_search_server(body: SearchServerBody):
    try:
        search_server.setting().set_address(body.address)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return _told()


@router.post("/test")
async def test_search_server(body: SearchServerBody):
    try:
        address = search_server.checked_address(body.address) or search_server.address_from_environment()
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    asked = "server" if address else "site"
    try:
        found = await (web_search.ask_the_search_server(address, TEST_QUERY, MOST_RESULTS_COUNTED) if address
                       else web_search.ask_the_search_site(TEST_QUERY, MOST_RESULTS_COUNTED))
    except web_search.SearchFailed as failure:
        return {"asked": asked, "results": 0, "problem": str(failure)}
    return {"asked": asked, "results": len(found), "problem": ""}
