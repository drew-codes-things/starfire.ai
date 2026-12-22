from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse, Response

import access
import app_key_api
import auth_routes
import permissions
import user_data
from app_keys import AppKey, looks_like_key


def refused(key: AppKey, path: str, method: str) -> JSONResponse:
    needs = permissions.needs_of(method, path) or frozenset()
    outside = needs - permissions.PERMISSIONS.keys()
    reason = "this address is not open to app keys" if outside or not needs else \
        f"this app key may not do that; it needs: {permissions.labels(needs - access.areas_of_key(key)) or 'more rights on its account'}"
    app_key_api.log_outcome(key, path, "", 403)
    return JSONResponse({"detail": reason}, status_code=403)


async def answer_for_key(request: Request, call_next) -> Response | None:
    if not looks_like_key(app_key_api.presented_key(request)):
        return None
    try:
        key = app_key_api.authenticate(request)
    except app_key_api.ApiRefusal as refusal:
        return JSONResponse({"detail": refusal.message}, status_code=refusal.status, headers=refusal.headers)
    owner = auth_routes.users.find_by_id(key.user_id)
    method, path = request.method, request.url.path
    if not permissions.allows(access.permissions_of_key(key, owner), method, path, signed_in=False):
        return refused(key, path, method)
    auth_routes.app_keys.mark_used(key.id)
    request.state.user = owner
    acting, account = access.acting_key.set(key), user_data.current_user_id.set(owner.id)
    try:
        response = await call_next(request)
    finally:
        user_data.current_user_id.reset(account)
        access.acting_key.reset(acting)
    app_key_api.log_outcome(key, path, "", response.status_code)
    return response
