"""Make and revoke per-person LiteLLM keys. The key's metadata.lyra_class sets its priority."""

from __future__ import annotations

import os
from pathlib import Path

import httpx

from .auth import CLASSES


def load_env_file(path: str | Path) -> None:
    """Fill os.environ from a KEY=value file without overriding what is already set."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if v and k not in os.environ:
            os.environ[k] = v


def _client(transport: httpx.BaseTransport | None) -> httpx.Client:
    return httpx.Client(timeout=30, transport=transport)


def create_key(base_url: str, master_key: str, name: str, cls: str, *, rpm: int | None = None,
               max_budget: float | None = None,
               transport: httpx.BaseTransport | None = None) -> dict:
    if cls not in CLASSES:
        raise ValueError(f"class must be one of {', '.join(CLASSES)}")
    body: dict = {"key_alias": name, "metadata": {"lyra_class": cls}}
    if rpm:
        body["rpm_limit"] = rpm
    if max_budget is not None:
        body["max_budget"] = max_budget
    with _client(transport) as c:
        r = c.post(f"{base_url.rstrip('/')}/key/generate", json=body,
                   headers={"Authorization": f"Bearer {master_key}"})
    if r.status_code >= 400:
        raise ValueError(f"LiteLLM refused: HTTP {r.status_code} {r.text[:200]}")
    return r.json()


def revoke_key(base_url: str, master_key: str, key: str,
               transport: httpx.BaseTransport | None = None) -> None:
    with _client(transport) as c:
        r = c.post(f"{base_url.rstrip('/')}/key/delete", json={"keys": [key]},
                   headers={"Authorization": f"Bearer {master_key}"})
    if r.status_code >= 400:
        raise ValueError(f"LiteLLM refused: HTTP {r.status_code} {r.text[:200]}")
