"""Bearer tokens to callers. In production a token is a LiteLLM virtual key."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

CLASSES = ("owner", "friends", "background")


@dataclass(frozen=True)
class Caller:
    name: str
    cls: str
    key: str | None  # forwarded to LiteLLM so per-key limits apply

    @property
    def is_owner(self) -> bool:
        return self.cls == "owner"


class Auth(Protocol):
    async def resolve(self, token: str) -> Caller | None: ...


def bearer(header: str | None) -> str | None:
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


class StaticAuth:
    """For tests and local runs. LYRA_STATIC_TOKENS = "name:class:token,..."."""

    def __init__(self, spec: str):
        self._tokens: dict[str, Caller] = {}
        for entry in filter(None, (e.strip() for e in spec.split(","))):
            name, cls, token = entry.split(":", 2)
            if cls not in CLASSES:
                raise ValueError(f"unknown class {cls!r} for {name}")
            self._tokens[token] = Caller(name, cls, None)

    async def resolve(self, token: str) -> Caller | None:
        return self._tokens.get(token)


class _Unavailable(Exception):
    """LiteLLM could not answer (down, starting up, or erroring). Never cached."""


class LiteLLMAuth:
    """Looks a key up in LiteLLM (/key/info) and caches the answer. Revoked keys stop working
    once the cache entry expires. The class comes from the key's metadata.lyra_class.

    Only LiteLLM's real answers are cached: a valid key for `cache_seconds`, an unknown or
    blocked key for `negative_seconds`. When LiteLLM is down every request asks again, so
    access returns as soon as it is back. The cache holds at most `max_entries` keys."""

    def __init__(self, base_url: str, master_key: str, cache_seconds: int = 60,
                 transport: httpx.AsyncBaseTransport | None = None,
                 negative_seconds: int = 10, max_entries: int = 1024):
        self.base_url = base_url.rstrip("/")
        self.master_key = master_key
        self.cache_seconds = cache_seconds
        self.negative_seconds = min(negative_seconds, cache_seconds)
        self.max_entries = max_entries
        self._cache: dict[str, tuple[float, Caller | None]] = {}
        self._client = httpx.AsyncClient(timeout=10, transport=transport)

    async def resolve(self, token: str) -> Caller | None:
        digest = hashlib.sha256(token.encode()).hexdigest()
        hit = self._cache.get(digest)
        if hit and time.monotonic() < hit[0]:
            return hit[1]
        try:
            caller = await self._lookup(token, digest)
        except _Unavailable:
            return None
        self._remember(digest, caller)
        return caller

    def _remember(self, digest: str, caller: Caller | None) -> None:
        now = time.monotonic()
        self._cache.pop(digest, None)
        if len(self._cache) >= self.max_entries:
            self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
            while len(self._cache) >= self.max_entries:  # still full: drop the oldest
                self._cache.pop(next(iter(self._cache)))
        ttl = self.cache_seconds if caller else self.negative_seconds
        self._cache[digest] = (now + ttl, caller)

    async def _lookup(self, token: str, digest: str) -> Caller | None:
        try:
            r = await self._client.get(f"{self.base_url}/key/info", params={"key": token},
                                       headers={"Authorization": f"Bearer {self.master_key}"})
        except httpx.HTTPError as e:
            raise _Unavailable from e
        if r.status_code >= 500:
            raise _Unavailable
        if r.status_code != 200:
            return None
        info = (r.json() or {}).get("info") or {}
        if info.get("blocked"):
            return None
        expires = info.get("expires")
        if expires and isinstance(expires, str) and expires < time.strftime("%Y-%m-%dT%H:%M:%S",
                                                                            time.gmtime()):
            return None
        meta = info.get("metadata") or {}
        cls = meta.get("lyra_class", "friends")
        if cls not in CLASSES:
            cls = "friends"
        name = info.get("key_alias") or info.get("user_id") or f"key-{digest[:8]}"
        return Caller(str(name), cls, token)
