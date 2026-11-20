"""Model access. Real calls go to LiteLLM (or a llama-server directly); tests use MockProvider."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx


@dataclass
class Completion:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0
    raw: dict = field(default_factory=dict, repr=False)


class ProviderError(RuntimeError):
    pass


class Provider(Protocol):
    async def chat(
        self,
        model: str,
        messages: list[dict],
        *,
        key: str | None = None,
        schema: dict | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.2,
    ) -> Completion: ...

    async def embed(self, model: str, texts: list[str], *, key: str | None = None
                    ) -> list[list[float]]: ...


class LiteLLMProvider:
    """OpenAI-compatible client. Works against LiteLLM or a bare llama-server."""

    def __init__(self, base_url: str, default_key: str | None = None, timeout: float = 600,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.default_key = default_key
        self._client = httpx.AsyncClient(timeout=timeout, transport=transport)

    def _headers(self, key: str | None) -> dict:
        k = key or self.default_key
        return {"Authorization": f"Bearer {k}"} if k else {}

    async def _post(self, path: str, body: dict, key: str | None) -> dict:
        try:
            r = await self._client.post(f"{self.base_url}{path}", json=body,
                                        headers=self._headers(key))
        except httpx.HTTPError as e:
            raise ProviderError(f"{path}: {e}") from e
        if r.status_code >= 400:
            raise ProviderError(f"{path}: HTTP {r.status_code}: {r.text[:300]}")
        return r.json()

    async def chat(self, model, messages, *, key=None, schema=None, max_tokens=2048,
                   temperature=0.2) -> Completion:
        body: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens,
                                "temperature": temperature}
        if schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": schema, "strict": True},
            }
        t0 = time.monotonic()
        data = await self._post("/v1/chat/completions", body, key)
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as e:
            raise ProviderError(f"unexpected response: {str(data)[:300]}") from e
        usage = data.get("usage") or {}
        return Completion(text=text, model=data.get("model", model),
                          prompt_tokens=usage.get("prompt_tokens", 0),
                          completion_tokens=usage.get("completion_tokens", 0),
                          seconds=time.monotonic() - t0, raw=data)

    async def embed(self, model, texts, *, key=None) -> list[list[float]]:
        data = await self._post("/v1/embeddings", {"model": model, "input": texts}, key)
        rows = sorted(data.get("data", []), key=lambda d: d.get("index", 0))
        return [r["embedding"] for r in rows]

    async def aclose(self) -> None:
        await self._client.aclose()


def example_from_schema(schema: dict) -> Any:
    """Smallest value that satisfies a JSON schema (the subset lyrad uses)."""
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if t == "object" or "properties" in schema:
        props = schema.get("properties", {})
        return {k: example_from_schema(v) for k, v in props.items()}
    if t == "array":
        n = schema.get("minItems", 1)
        return [example_from_schema(schema.get("items", {"type": "string"})) for _ in range(n)]
    if t == "integer":
        return int(schema.get("minimum", 0))
    if t == "number":
        return float(schema.get("minimum", 0))
    if t == "boolean":
        return False
    if t == "null":
        return None
    return "mock"


class MockProvider:
    """Deterministic stand-in for every model. Scripted replies are used first, in order."""

    def __init__(self, replies: list[str] | None = None, delay: float = 0.0):
        self.replies = list(replies or [])
        self.calls: list[dict] = []
        self.delay = delay

    async def chat(self, model, messages, *, key=None, schema=None, max_tokens=2048,
                   temperature=0.2) -> Completion:
        import asyncio

        self.calls.append({"model": model, "messages": messages, "key": key, "schema": schema})
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.replies:
            text = self.replies.pop(0)
        elif schema is not None:
            text = json.dumps(example_from_schema(schema))
        else:
            last = messages[-1]["content"] if messages else ""
            text = f"mock answer: {last[:60]}"
        return Completion(text=text, model=model, prompt_tokens=sum(len(m["content"]) // 4
                          for m in messages), completion_tokens=len(text) // 4, seconds=self.delay)

    async def embed(self, model, texts, *, key=None) -> list[list[float]]:
        self.calls.append({"model": model, "embed": len(texts), "key": key})
        return [hash_embed(t) for t in texts]


def hash_embed(text: str, dims: int = 64) -> list[float]:
    """Bag-of-words hashing vector: texts sharing words score high, which is enough for tests."""
    v = [0.0] * dims
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        h = int(hashlib.md5(w.encode()).hexdigest(), 16)
        v[h % dims] += 1.0 if (h >> 8) & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]
