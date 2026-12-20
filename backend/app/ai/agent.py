"""The copilot: one bounded tool-calling loop with a deterministic way out.

    question → model ⇄ tools (role-checked, validated, time-limited) → grounding check → answer
                  └── no model, failure, timeout or unproven numbers → the tools' own summaries

Nothing here can change operations: the registry holds no such tool, and `confirm` is reachable only through its endpoint.
"""
from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field

from pydantic import ValidationError

from ..errors import Conflict, DomainError
from ..repositories.store import Tx
from ..services.core import Ctx, audit, iso, now
from ..services.intelligence import _Cache
from . import fallback, prompts
from . import tools as T
from .briefing import build
from .grounding import problems
from .provider import Call, Provider, ProviderError
from .schemas import BriefingOut, ChatIn, ChatOut, ToolRun

log = logging.getLogger("wintergrid.copilot")
HISTORY_CHARS, RESULT_CHARS, MAX_CARDS = 6000, 14000, 8
WHY = {"timeout": "The AI model did not answer in time.", "auth": "The AI model refused the configured access.", "rate_limit": "The AI model is at its usage limit.", "invalid": "The AI model gave an unusable answer.",
       "unavailable": "The AI model is not reachable.", "grounding": "The AI text did not match the data, so it was discarded.", "limit": "Your daily number of AI answers is used up.", "rounds": "The AI model did not reach an answer."}
RULES = "This answer was built by fixed rules from WinterGrid data."


class Stop(Exception):
    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


@dataclass
class Run:
    """State of one answer."""
    app: object
    ctx: Ctx
    deadline: float
    results: list[T.Result] = field(default_factory=list)
    seen: dict[str, dict] = field(default_factory=dict)
    tools: list[ToolRun] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0, "model_calls": 0, "tool_calls": 0})

    def left(self) -> float:
        return self.deadline - time.monotonic()


class Copilot:
    def __init__(self, app, provider: Provider | None):
        self.app, self.cfg, self.provider = app, app.cfg, provider
        self.pool = ThreadPoolExecutor(8, thread_name_prefix="copilot")
        self.briefings = _Cache(256, 60)

    # ------------------------------------------------------------------ tools
    def call(self, run: Run, name: str, args: dict) -> dict:
        """Runs one tool and returns what the model may read. Errors are data, never stack traces."""
        key, t0 = json.dumps([name, args], sort_keys=True, default=str), time.perf_counter()
        if key in run.seen:
            return run.seen[key]
        run.usage["tool_calls"] += 1
        label = T.TOOLS[name].label if name in T.TOOLS else "Unknown tool"
        err = None
        try:
            f = self.pool.submit(T.execute, self.app, run.ctx, name, args if isinstance(args, dict) else {})
            r = f.result(timeout=max(0.5, min(12.0, run.left())))
            run.results.append(r)
            out = r.for_model()
            if len(json.dumps(out, ensure_ascii=False)) > RESULT_CHARS:
                out = {"summary": r.summary, "cards": out["cards"][:1], "note": "further cards are shown to the user only"}
        except ValidationError as e:
            err = ("INVALID_ARGUMENTS", "; ".join(f"{'.'.join(map(str, i['loc']))}: {i['msg']}" for i in e.errors()[:4]))
        except DomainError as e:
            err = (e.code, e.message)
        except FutureTimeout:
            f.cancel()
            err = ("TOOL_TIMEOUT", "this took too long")
        except Exception:
            log.exception("copilot tool %s failed correlation_id=%s", name, run.ctx.correlation_id)
            err = ("TOOL_FAILED", "the data could not be read")
        if err:
            out = {"error": {"code": err[0], "message": T.safe(err[1])}}
        run.tools.append(ToolRun(name=name if name in T.TOOLS else "unknown", label=label, status="error" if err else "ok", ms=round((time.perf_counter() - t0) * 1000), error=T.safe(err[1]) if err else None))
        run.seen[key] = out
        return out

    # ------------------------------------------------------------------ model
    def _spend(self, ctx: Ctx) -> None:
        """Counts model answers per user and day, across all servers."""
        Tx(self.app.store).update(f"COPILOT#{ctx.sub}", f"USE#{iso()[:10]}", set={"ttl": int(now().timestamp()) + 3 * 86400}, add={"answers": 1}, cond="attribute_not_exists(#answers) OR #answers < :m",
                                  vals={":m": self.cfg.ai_daily_limit}, err=Conflict("limit", code="AI_LIMIT")).commit()

    def _history(self, q: ChatIn) -> list[dict]:
        """Newest turns first within a character budget; starts with a question, as the providers require."""
        out, n = [], 0
        for t in reversed(q.history):
            n += len(t.text)
            if n > HISTORY_CHARS:
                break
            out.append({"role": t.role, "text": t.text})
        out.reverse()
        while out and out[0]["role"] != "user":
            out.pop(0)
        return out

    def _ask_model(self, run: Run, q: ChatIn) -> str:
        try:
            self._spend(run.ctx)
        except Conflict as e:
            raise Stop("limit" if e.code == "AI_LIMIT" else "unavailable") from None
        tools = [{"name": t.name, "description": t.description, "schema": T.schema(t)} for t in T.allowed(run.ctx)]
        turns = [*self._history(q), {"role": "user", "text": prompts.question(q.message, q.context)}]
        repaired = False
        for i in range(self.cfg.ai_max_rounds + 1):                     # one extra round for a repair
            spent = len(run.seen) >= self.cfg.ai_max_tools
            final = repaired or spent or i >= self.cfg.ai_max_rounds - 1
            if run.left() < 3:
                raise Stop("timeout")
            r = self.provider.chat(prompts.system(run.ctx), turns, tools, timeout=run.left() - 1, max_tokens=self.cfg.ai_max_tokens, final=final)
            run.usage["model_calls"] += 1
            run.usage["input_tokens"] += r.tokens_in
            run.usage["output_tokens"] += r.tokens_out
            if r.calls and not final:
                turns.append({"role": "assistant", "text": r.text, "raw": r.raw})
                res = []
                for n, c in enumerate(r.calls):
                    ok = n < 4 and len(run.seen) < self.cfg.ai_max_tools
                    res.append({"call": Call(str(c.name)[:60], c.args, c.id), "data": self.call(run, str(c.name)[:60], c.args) if ok else {"error": {"code": "TOOL_LIMIT", "message": "no more tool calls in this answer"}}})
                turns.append({"role": "tool", "results": res})
                continue
            text = T.safe(r.text.replace("**", "").strip(), 3000)
            bad = problems(text, list(run.seen.values())) if text else ["it is empty"]
            if not bad:
                return text
            log.info("copilot text refused correlation_id=%s: %s", run.ctx.correlation_id, "; ".join(bad))
            if repaired:
                raise Stop("grounding")
            repaired = True
            turns += [{"role": "assistant", "text": r.text or "(empty)", "raw": None if r.calls else r.raw}, {"role": "user", "text": f"That answer cannot be shown: {'; '.join(bad)}. Write it again. Use only values from the tool results above, do not calculate, and claim no action."}]
        raise Stop("rounds")

    # ------------------------------------------------------------------ answers
    def _by_rules(self, run: Run, q: ChatIn) -> str:
        """Summaries of what the model already fetched, else of the tools the rules choose."""
        if not run.results:
            run.deadline = max(run.deadline, time.monotonic() + 5)
            run.seen.clear()
            for name, args in fallback.route(q.message, run.ctx, self.app.intelligence.fe.zone_names, q.context):
                self.call(run, name, args)
        if run.results:
            return "\n\n".join(r.summary for r in run.results[:3])
        if re.search(r"(simulat|what if|fewer|more|reduce|halve|less|increase).*volunteer|volunteer.*(by half|fewer)", q.message.lower()):
            return fallback.NO_VOLUNTEER_SIM
        failed = [t for t in run.tools if t.status == "error"]
        return f"This is not available: {failed[-1].error}." if failed else fallback.HELP

    def chat(self, ctx: Ctx, q: ChatIn) -> ChatOut:
        t0 = time.monotonic()
        run, notice, mode = Run(self.app, ctx, t0 + self.cfg.ai_timeout_s), None, "rules"
        if self.provider:
            try:
                text = self._ask_model(run, q)
                mode = "ai"
            except (Stop, ProviderError) as e:
                notice = f"{WHY[e.kind]} {RULES}"
                log.warning("copilot fell back correlation_id=%s: %s %s", ctx.correlation_id, e.kind, e)
        if mode == "rules":
            text = self._by_rules(run, q)
        cards, links, actions = [], [], []
        for r in run.results:
            cards += [c for c in r.cards if c not in cards]
            links += [k for k in r.links if k not in links]
            actions += r.actions
        ms = round((time.monotonic() - t0) * 1000)
        tx = Tx(self.app.store)                                          # what was read, by whom; never the message itself
        audit(tx, ctx, "copilot", ctx.sub, "answered", {"mode": mode, "tools": [t.name for t in run.tools], "proposals": [a.action_id for a in actions], "ms": ms, "tokens": run.usage["input_tokens"] + run.usage["output_tokens"]})
        tx.commit()
        return ChatOut(request_id=ctx.correlation_id, mode=mode, model=self.provider.model if mode == "ai" else None, notice=notice, text=text, cards=cards[:MAX_CARDS], actions=actions[:2], links=links[:4], tools=run.tools,
                       suggestions=[s for s in fallback.SUGGEST[ctx.role] if s.lower() != q.message.lower().rstrip("?.")][:3], usage=run.usage, latency_ms=ms)

    def briefing(self, ctx: Ctx) -> BriefingOut:
        """One per user and minute. The key holds the user, so nobody can receive another person's briefing."""
        return self.briefings.get(f"{ctx.sub}|{ctx.role}", lambda: build(self.app, ctx))

    def confirm(self, ctx: Ctx, action_id: str) -> list[dict]:
        jobs = T.confirm(self.app, ctx, action_id)
        tx = Tx(self.app.store)
        audit(tx, ctx, "copilot", ctx.sub, "proposal_confirmed", {"action": action_id, "jobs": [j["job_id"] for j in jobs]})
        tx.commit()
        return jobs

    def capabilities(self, ctx: Ctx) -> dict:
        return {"mode": "ai" if self.provider else "rules", "provider": self.provider.name if self.provider else None, "model": self.provider.model if self.provider else None,
                "tools": [{"name": t.name, "label": t.label, "description": t.description} for t in T.allowed(ctx)], "suggestions": fallback.SUGGEST[ctx.role],
                "limits": ["It cannot approve, reserve, cancel, claim or change anything.", "It can draft a calculation, which starts only after you confirm it.", "Volunteer numbers cannot be simulated.", "Data in this demonstration is synthetic."]}
