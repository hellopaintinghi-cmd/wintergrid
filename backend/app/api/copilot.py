"""Copilot: answers from role-checked tools. The only write is a calculation that a coordinator confirms."""
from __future__ import annotations

from fastapi import APIRouter, Path

from ..ai.schemas import BriefingOut, CapabilitiesOut, ChatIn, ChatOut
from ..dependencies import A, Coordinator, User
from ..schemas.models import ErrorOut, JobOut, Page
from .operations import page

r = APIRouter(prefix="/copilot", tags=["copilot"])


@r.post("/chat", response_model=ChatOut)
def copilot_chat(body: ChatIn, app: A, ctx: User):
    """Answers one question with data cards. `mode` says whether a language model wrote the text. Never changes operations."""
    return app.copilot.chat(ctx, body)


@r.get("/briefing", response_model=BriefingOut)
def copilot_briefing(app: A, ctx: User):
    """Structured briefing for the signed-in role, built by rules. Cached for one minute per user."""
    return app.copilot.briefing(ctx)


@r.get("/capabilities", response_model=CapabilitiesOut)
def copilot_capabilities(app: A, ctx: User):
    """Mode, model, and the tools this role may use."""
    return app.copilot.capabilities(ctx)


@r.post("/actions/{action_id}/confirm", response_model=Page[JobOut], status_code=202, responses={409: {"model": ErrorOut, "description": "ACTION_EXPIRED"}})
def copilot_confirm(app: A, ctx: Coordinator, action_id: str = Path(pattern=r"^ACT-[0-9a-f]{16}$")):
    """Starts the calculation exactly as it was shown. Own proposals only, valid for 30 minutes. Repeating it returns the same job."""
    return page(app.copilot.confirm(ctx, action_id))
