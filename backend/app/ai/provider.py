"""Language model adapters behind one small interface. Both use libraries the backend already has (requests, boto3).

A provider only turns a conversation into text or tool requests. It has no access to services, credentials of users or
the datastore.

Request shapes were checked against Google's v1beta discovery document and the Bedrock service model in botocore.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Protocol


class ProviderError(Exception):
    """`kind`: timeout | auth | rate_limit | unavailable | invalid. The message never contains a key or a full response."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass
class Call:
    name: str
    args: dict
    id: str = ""


@dataclass
class Reply:
    text: str = ""
    calls: list[Call] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    raw: object = None                  # the provider's own message, sent back unchanged (Gemini needs its thought signatures)


class Provider(Protocol):
    name: str
    model: str

    def chat(self, system: str, turns: list[dict], tools: list[dict], timeout: float, max_tokens: int, final: bool = False) -> Reply:
        """`turns`: {"role": "user", "text"} | {"role": "assistant", "text", "raw"} | {"role": "tool", "results": [{"call", "data"}]}.
        `final` asks for text without further tool calls."""


class Gemini:
    name = "gemini"
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"

    def __init__(self, key: str, model: str = ""):
        self._key, self.model = key, model or "gemini-3.8-flash"
        if not re.fullmatch(r"[\w.-]+", self.model):
            raise RuntimeError("WINTERGRID_AI_MODEL is not a valid Gemini model name")

    def _body(self, system: str, turns: list[dict], tools: list[dict], max_tokens: int, final: bool) -> dict:
        out = []
        for t in turns:
            if t["role"] == "tool":
                out.append({"role": "user", "parts": [{"functionResponse": {"name": r["call"].name, "response": r["data"], **({"id": r["call"].id} if r["call"].id else {})}} for r in t["results"]]})
            elif t["role"] == "assistant":
                out.append(t.get("raw") or {"role": "model", "parts": [{"text": t["text"]}]})
            else:
                out.append({"role": "user", "parts": [{"text": t["text"]}]})
        b: dict = {"systemInstruction": {"parts": [{"text": system}]}, "contents": out, "generationConfig": {"maxOutputTokens": max_tokens}}
        if self.model.startswith("gemini-3"):
            b["generationConfig"]["thinkingConfig"] = {"thinkingLevel": "LOW"}
        if tools:
            b["tools"] = [{"functionDeclarations": [{"name": t["name"], "description": t["description"], "parametersJsonSchema": t["schema"]} for t in tools]}]
            b["toolConfig"] = {"functionCallingConfig": {"mode": "NONE" if final else "AUTO"}}
        return b

    def chat(self, system, turns, tools, timeout, max_tokens, final=False) -> Reply:
        import requests
        try:
            r = requests.post(self.URL.format(self.model), json=self._body(system, turns, tools, max_tokens, final), headers={"x-goog-api-key": self._key}, timeout=(3, max(1.0, timeout)), allow_redirects=False)
        except requests.Timeout:
            raise ProviderError("timeout", "Gemini did not answer in time") from None
        except requests.RequestException:
            raise ProviderError("unavailable", "Gemini could not be reached") from None
        if r.status_code != 200:
            kind = {400: "invalid", 401: "auth", 403: "auth", 404: "invalid", 429: "rate_limit"}.get(r.status_code, "unavailable")
            raise ProviderError(kind, f"Gemini answered with status {r.status_code}")
        try:
            d = r.json()
            u, c = d.get("usageMetadata", {}), d["candidates"][0]
            msg = c.get("content") or {}
            parts = msg.get("parts", [])
            calls = [Call(p["functionCall"]["name"], p["functionCall"].get("args") or {}, p["functionCall"].get("id", "")) for p in parts if "functionCall" in p]
            text = "".join(p["text"] for p in parts if "text" in p and not p.get("thought"))
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError("invalid", "Gemini returned an unusable answer") from None
        if not calls and not text.strip():
            raise ProviderError("invalid", f"Gemini returned no text (finish reason {str(c.get('finishReason'))[:40]})")
        return Reply(text, calls, u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0), msg)


class Bedrock:
    """Amazon Bedrock Converse API. Uses the role of the Lambda function; there is no key to store."""
    name = "bedrock"

    def __init__(self, region: str, model: str = "", client=None):
        self.model = model or "global.amazon.nova-2-lite-v1:0"
        self.region, self._client = region, client

    def _c(self, timeout: float):
        if self._client:
            return self._client
        import boto3
        from botocore.config import Config
        return boto3.client("bedrock-runtime", region_name=self.region, config=Config(connect_timeout=3, read_timeout=max(1, timeout), retries={"total_max_attempts": 1}))

    def _args(self, system: str, turns: list[dict], tools: list[dict], max_tokens: int) -> dict:
        out = []
        for t in turns:
            if t["role"] == "tool":
                out.append({"role": "user", "content": [{"toolResult": {"toolUseId": r["call"].id, "content": [{"json": r["data"]}], "status": "error" if "error" in r["data"] else "success"}} for r in t["results"]]})
            elif t["role"] == "assistant":
                out.append(t.get("raw") or {"role": "assistant", "content": [{"text": t["text"]}]})
            elif out and out[-1]["role"] == "user":                # Converse needs alternating roles
                out[-1]["content"].append({"text": t["text"]})
            else:
                out.append({"role": "user", "content": [{"text": t["text"]}]})
        a: dict = {"modelId": self.model, "system": [{"text": system}], "messages": out, "inferenceConfig": {"maxTokens": max_tokens}}
        if tools:                                                  # Converse has no "none" mode, so the agent ignores calls in the final round
            a["toolConfig"] = {"tools": [{"toolSpec": {"name": t["name"], "description": t["description"], "inputSchema": {"json": t["schema"]}}} for t in tools]}
        return a

    def chat(self, system, turns, tools, timeout, max_tokens, final=False) -> Reply:
        from botocore.exceptions import BotoCoreError, ClientError, ConnectTimeoutError, ReadTimeoutError
        try:
            r = self._c(timeout).converse(**self._args(system, turns, tools, max_tokens))
        except (ReadTimeoutError, ConnectTimeoutError):
            raise ProviderError("timeout", "Bedrock did not answer in time") from None
        except ClientError as e:
            code = e.response["Error"]["Code"]
            kind = {"AccessDeniedException": "auth", "UnrecognizedClientException": "auth", "ExpiredTokenException": "auth", "ThrottlingException": "rate_limit", "ValidationException": "invalid",
                    "ResourceNotFoundException": "invalid", "ModelTimeoutException": "timeout"}.get(code, "unavailable")
            raise ProviderError(kind, f"Bedrock answered with {code}") from None
        except BotoCoreError as e:
            raise ProviderError("auth" if "Credential" in type(e).__name__ else "unavailable", f"Bedrock could not be used ({type(e).__name__})") from None
        try:
            msg, u = r["output"]["message"], r.get("usage", {})
            text = "".join(c.get("text", "") for c in msg["content"])
            calls = [Call(c["toolUse"]["name"], c["toolUse"].get("input") or {}, c["toolUse"]["toolUseId"]) for c in msg["content"] if "toolUse" in c]
        except (KeyError, TypeError, AttributeError):
            raise ProviderError("invalid", "Bedrock returned an unusable answer") from None
        if not calls and not text.strip():
            raise ProviderError("invalid", "Bedrock returned no text")
        return Reply(re.sub(r"<thinking>.*?</thinking>", "", text, flags=re.S).strip(), calls, u.get("inputTokens", 0), u.get("outputTokens", 0), msg)


def from_settings(cfg) -> Provider | None:
    """None means the rule-based mode. The key is read here and kept out of Settings, so it cannot be printed with them."""
    if cfg.ai_provider == "bedrock":
        return Bedrock(cfg.ai_region or cfg.region, cfg.ai_model)
    if cfg.ai_provider == "gemini":
        key = os.environ.get("GEMINI_API_KEY", "")
        if not key:
            raise RuntimeError("WINTERGRID_AI_PROVIDER=gemini needs GEMINI_API_KEY")
        return Gemini(key, cfg.ai_model)
    return None
