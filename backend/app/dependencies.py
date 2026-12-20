"""Request dependencies: wiring, authentication and the acting user."""
from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Optional

from fastapi import Depends, Header, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .container import App
from .errors import Forbidden, Unauthorized
from .services.core import COORDINATOR, Ctx


@lru_cache(1)
def get_app() -> App:
    return App()


bearer = HTTPBearer(auto_error=False, description="Cognito access token (a /dev/token locally)")


A = Annotated[App, Depends(get_app)]


def current_user(request: Request, app: A, cred: Annotated[Optional[HTTPAuthorizationCredentials], Depends(bearer)]) -> Ctx:
    """The token proves identity and role; organisation and entity links come from our own record."""
    if cred is None:
        raise Unauthorized("a bearer token is required", code="TOKEN_MISSING")
    c = app.verifier.verify(cred.credentials)
    u = app.store.get(f"USER#{c['sub']}", "PROFILE")
    if not u or u["status"] != "active":
        raise Forbidden("this account is not registered with WinterGrid", code="USER_NOT_REGISTERED")
    if u["role"] != c["role"]:
        raise Forbidden("the role in the token does not match the registered role", code="ROLE_MISMATCH")
    return Ctx(u["sub"], u["role"], u["org_id"], u.get("centre_id"), u.get("shelter_id"), u.get("volunteer_id"), u["display_name"], request.state.correlation_id)


User = Annotated[Ctx, Depends(current_user)]


def coordinator(ctx: User) -> Ctx:
    ctx.need(COORDINATOR)
    return ctx


Coordinator = Annotated[Ctx, Depends(coordinator)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128, description="Unique per action. Retries with the same key never act twice.")]
OptKey = Annotated[Optional[str], Header(alias="Idempotency-Key", min_length=8, max_length=128, description="Recommended. Retries with the same key never act twice.")]
Limit = Annotated[int, Query(ge=1, le=100)]
Cursor = Annotated[Optional[str], Query(max_length=1000)]
