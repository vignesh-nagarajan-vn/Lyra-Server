"""Prompts and output schemas shared by tools, workflows and the eval set."""

from __future__ import annotations

SYSTEM = (
    "You are Lyra, a careful assistant that other agents delegate work to. "
    "Be correct before being complete. If something is uncertain, say so in the output. "
    "When a JSON schema is given, reply with JSON only."
)

FINDINGS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "file": {"type": "string"},
            "line": {"type": ["integer", "null"]},
            "severity": {"type": "string", "enum": ["high", "medium", "low"]},
            "issue": {"type": "string"},
            "fix": {"type": "string"},
        },
        "required": ["file", "line", "severity", "issue", "fix"],
        "additionalProperties": False,
    },
}

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}, "findings": FINDINGS},
    "required": ["summary", "findings"],
    "additionalProperties": False,
}

DIGEST_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "key_terms": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "key_terms"],
    "additionalProperties": False,
}


def review_messages(diff: str, context: str = "") -> list[dict]:
    head = f"{context}\n\n" if context else ""
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": (
            f"{head}Review this diff. Report real bugs, security problems and risky changes, "
            "most severe first. Skip style nits. Use line numbers from the new file when you "
            "can, otherwise null. An empty findings list is a valid answer.\n\n"
            f"```diff\n{diff}\n```"
        )},
    ]


def digest_messages(path: str, text: str) -> list[dict]:
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": (
            f"Summarize the note `{path}` in at most 120 words for later search, and list "
            f"its key terms (names, concepts, tools).\n\n{text}"
        )},
    ]
