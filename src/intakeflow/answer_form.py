"""Answer forms every Claude model accepts.

Up to version 5.5, which includes the small and cheap models, the API refuses a JSON schema in which more than 16 values
may be null, over all levels together. An invoice has more fields than that. For such a request the same form is asked for
without null: an absent value is empty text, and a number or yes/no that may be absent is written as text. `restore` turns
the answer back, so the agents, the recordings and the checks see the form they asked for.
"""

from __future__ import annotations

import re
from typing import Any

MAX_UNIONS = 16  # platform.claude.com, "Structured outputs on Claude 5.5 and earlier": parameters with union types
NOTE = """

ANSWER FORMAT
The answer format has no null. Where these instructions ask for null, write empty text (""). Numbers and yes/no values that
may be absent are written as text: "1250.5", "true", "false"."""


class Unreadable(ValueError):
    """The answer holds text where a number or a yes/no was asked for."""


def unlimited(model: str) -> bool:
    """Models from version 5.6 on have no fixed limit. An unknown name counts as limited: the plain form works everywhere."""
    m = re.search(r"claude-[a-z]+-(\d+)(?:-(\d{1,2}))?(?!\d)", model)
    return bool(m) and (int(m[1]), int(m[2] or 0)) >= (5, 6)


def unions(schema: Any) -> int:
    """How many values may have more than one type."""
    if isinstance(schema, list):
        return sum(map(unions, schema))
    if not isinstance(schema, dict):
        return 0
    here = "anyOf" in schema or isinstance(schema.get("type"), list)
    return here + sum(map(unions, schema.values()))


def _optional(schema: dict) -> dict | None:
    """The schema inside `nullable(...)`, or None if the value has to be there."""
    options = schema.get("anyOf") or []
    return options[0] if len(options) == 2 and options[1] == {"type": "null"} else None


def without_null(schema: dict) -> dict:
    inner = _optional(schema)
    if inner is not None:
        if "enum" in inner:
            return {**inner, "enum": [*inner["enum"], *([] if "" in inner["enum"] else [""])]}
        if inner["type"] == "boolean":
            return {"type": "string", "enum": ["true", "false", ""]}
        if inner["type"] in ("number", "integer"):
            return {"type": "string"}
        return without_null(inner)
    out = dict(schema)
    if "properties" in schema:
        out["properties"] = {k: without_null(v) for k, v in schema["properties"].items()}
    if "items" in schema:
        out["items"] = without_null(schema["items"])
    return out


def restore(schema: dict, answer: Any) -> Any:
    """The answer to `without_null(schema)` as an answer to `schema`."""
    inner = _optional(schema)
    if inner is not None:
        if answer is None or (isinstance(answer, str) and answer.strip() in ("", "null")):
            return None
        if inner["type"] in ("number", "integer") and isinstance(answer, str):
            return _number(answer, inner["type"])
        if inner["type"] == "boolean" and isinstance(answer, str):
            said = {"true": True, "false": False}.get(answer.strip().lower())
            if said is None:
                raise Unreadable(f"{answer[:40]!r} is neither true nor false")
            return said
        value = restore(inner, answer)
        return None if isinstance(value, dict) and all(v is None for v in value.values()) else value
    if "enum" in schema and isinstance(answer, str):  # these models may change the capitals of a listed value
        return next((e for e in schema["enum"] if isinstance(e, str) and e.lower() == answer.lower()), answer)
    if isinstance(answer, dict) and "properties" in schema:
        return {k: restore(schema["properties"][k], v) if k in schema["properties"] else v for k, v in answer.items()}
    if isinstance(answer, list) and "items" in schema:
        return [restore(schema["items"], v) for v in answer]
    return answer


def _number(text: str, kind: str) -> float | int:
    t = text.strip()
    if re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", t):
        t = t.replace(",", "")
    if not re.fullmatch(r"[-+]?(\d+\.?\d*|\.\d+)", t):
        raise Unreadable(f"{text[:40]!r} is not a number")
    n = float(t)
    if n.is_integer() and "." not in t:
        return int(t)
    if kind == "integer":
        if not n.is_integer():
            raise Unreadable(f"{text[:40]!r} is not a whole number")
        return int(n)
    return n
