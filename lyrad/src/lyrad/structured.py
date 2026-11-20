"""Ask for JSON that matches a schema, validate it, and retry once with the error."""

from __future__ import annotations

import json
import re
from typing import Any

import jsonschema

from .providers import Completion, Provider


class StructuredOutputError(ValueError):
    def __init__(self, message: str, text: str):
        super().__init__(message)
        self.text = text


_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.S)


def parse_json(text: str) -> Any:
    """Parse a model reply as JSON, tolerating code fences and text around one object."""
    t = text.strip()
    m = _FENCE.match(t)
    if m:
        t = m.group(1)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        start = min((i for i in (t.find("{"), t.find("[")) if i >= 0), default=-1)
        end = max(t.rfind("}"), t.rfind("]"))
        if start >= 0 and end > start:
            return json.loads(t[start:end + 1])
        raise


def validate(data: Any, schema: dict) -> None:
    jsonschema.validate(data, schema)


async def structured_chat(provider: Provider, model: str, messages: list[dict], schema: dict, *,
                          key: str | None = None, max_tokens: int = 2048, retries: int = 1
                          ) -> tuple[Any, Completion]:
    msgs = list(messages)
    last_text = ""
    for attempt in range(retries + 1):
        comp = await provider.chat(model, msgs, key=key, schema=schema, max_tokens=max_tokens)
        last_text = comp.text
        try:
            data = parse_json(comp.text)
            validate(data, schema)
            return data, comp
        except (json.JSONDecodeError, jsonschema.ValidationError) as e:
            err = e.message if isinstance(e, jsonschema.ValidationError) else str(e)
            if attempt == retries:
                raise StructuredOutputError(f"output did not match the schema: {err}",
                                            last_text) from e
            msgs = msgs + [
                {"role": "assistant", "content": comp.text},
                {"role": "user", "content": f"That reply did not match the JSON schema ({err}). "
                                            "Reply again with only the corrected JSON."},
            ]
    raise AssertionError("unreachable")
