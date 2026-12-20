"""Request limits, correlation ids, security headers, access log and a small per-process rate limit."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid

log = logging.getLogger("wintergrid.access")


def error_body(code: str, message: str, rid: str, details: dict | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {}, "correlation_id": rid}}


class Guard:
    """Pure ASGI middleware. On AWS, API Gateway throttling is the real limit; the in-process one protects local runs."""

    def __init__(self, app, max_body: int, per_minute: int):
        self.app, self.max, self.rate, self.hits = app, max_body, per_minute, {}

    def _limited(self, key: str) -> bool:
        now = time.monotonic()
        tokens, last = self.hits.get(key, (float(self.rate), now))
        tokens = min(self.rate, tokens + (now - last) * self.rate / 60)
        if len(self.hits) > 10_000:
            self.hits.clear()
        self.hits[key] = (max(0.0, tokens - 1), now)
        return tokens < 1

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        h = {k.decode().lower(): v.decode("latin1") for k, v in scope["headers"]}
        given = h.get("x-correlation-id", "")
        rid = given if re.fullmatch(r"[\w-]{8,64}", given) else uuid.uuid4().hex
        scope.setdefault("state", {})["correlation_id"] = rid
        t, status, started = time.perf_counter(), 500, False

        async def out(msg):
            nonlocal status, started
            if msg["type"] == "http.response.start":
                status, started = msg["status"], True
                msg["headers"] = [*msg["headers"], (b"x-correlation-id", rid.encode()), (b"x-content-type-options", b"nosniff"), (b"cache-control", b"no-store"),
                                  (b"referrer-policy", b"no-referrer"), (b"strict-transport-security", b"max-age=31536000")]
            await send(msg)

        async def refuse(code: int, name: str, text: str):
            b = json.dumps(error_body(name, text, rid)).encode()
            await out({"type": "http.response.start", "status": code, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(b)).encode())]})
            await out({"type": "http.response.body", "body": b})
        who = h.get("authorization") or (scope.get("client") or ["?"])[0]
        try:
            if self.rate and self._limited(hashlib.sha256(who.encode()).hexdigest()[:16]):
                return await refuse(429, "RATE_LIMITED", "too many requests; slow down")
            body, more = b"", scope["method"] in ("POST", "PATCH", "PUT", "DELETE")
            while more:                                        # count real bytes; Content-Length can lie or be absent
                m = await receive()
                if m["type"] == "http.disconnect":
                    return
                body += m.get("body", b"")
                more = m.get("more_body", False)
                if len(body) > self.max:
                    return await refuse(413, "BODY_TOO_LARGE", f"the request body is limited to {self.max} bytes")
            sent = False

            async def replay():
                nonlocal sent
                if not sent and scope["method"] in ("POST", "PATCH", "PUT", "DELETE"):
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()
            await self.app(scope, replay, out)
        except Exception:
            log.exception("unhandled error correlation_id=%s", rid)          # details stay in the log
            if started:
                raise
            await refuse(500, "INTERNAL_ERROR", "an unexpected error occurred")
        finally:
            # No query string, token or body is logged.
            log.info(json.dumps({"method": scope["method"], "path": scope["path"], "status": status, "ms": round((time.perf_counter() - t) * 1000, 1), "correlation_id": rid}))
