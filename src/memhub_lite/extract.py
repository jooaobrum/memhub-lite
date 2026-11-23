"""`add(messages, infer=True)` (F5): messages cut into slices, one extraction call per slice (once more on bad output),
then rule checks with no model call. What fails a check is dropped with its reason (AD-023).

A reason starts with one code: invalid_fields, require, unknown_key, unknown_entity, ungrounded, assistant_only,
injection, unknown_area, no_area, bad_output.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from memhub_lite import schema
from memhub_lite.errors import ValidationError

ROLES = ("user", "assistant", "system", "tool")


# --- messages and slices ------------------------------------------------------------------------------------------


@dataclass
class Message:
    id: str
    role: str
    content: str
    timestamp: datetime | None = None


def messages(data: Any) -> list[Message]:
    """The call's messages checked (F5 door 1), each with its content-hash id; `ValidationError` names the position."""
    if isinstance(data, str):
        data = [{"role": "user", "content": data}]
    if not isinstance(data, list) or not data:
        raise ValidationError("add(..., infer=True) takes a text or a non-empty list of messages")
    out = []
    for i, m in enumerate(data):
        if not isinstance(m, dict) or m.get("role") not in ROLES or not isinstance(m.get("content"), str):
            raise ValidationError(f"messages.{i}: a message is {{\"role\": {' | '.join(ROLES)}, \"content\": str, "
                                  f"\"timestamp\"?: ISO 8601}}, got {m!r}")
        stamp = m.get("timestamp")
        when = None
        if stamp is not None:
            try:
                when = datetime.fromisoformat(stamp) if isinstance(stamp, str) else None
            except ValueError:
                when = None
            if when is None:
                raise ValidationError(f"messages.{i}.timestamp: {stamp!r} is not an ISO 8601 date or datetime")
            when = when if when.tzinfo else when.replace(tzinfo=UTC)
        digest = hashlib.sha256(json.dumps([m["role"], m["content"], stamp]).encode()).hexdigest()[:16]
        out.append(Message(digest, m["role"], m["content"], when))
    return out


def unseen(msgs: list[Message], last_id: str | None, count: int = 0) -> list[Message]:
    """F8 door 3: the messages after a thread's watermark. The last extracted message is looked for at its stored
    position, else at its last occurrence; a thread that no longer holds it was rewritten: every message is new."""
    if last_id is None:
        return msgs
    if 0 < count <= len(msgs) and msgs[count - 1].id == last_id:
        return msgs[count:]
    at = next((i for i in range(len(msgs) - 1, -1, -1) if msgs[i].id == last_id), None)
    return msgs if at is None else msgs[at + 1:]


def slices(msgs: list[Message], max_user_turns: int) -> list[list[Message]]:
    """At most `max_user_turns` user messages per slice; other messages stay with the user turn before them."""
    out: list[list[Message]] = [[]]
    users = 0
    for m in msgs:
        if m.role == "user":
            if users == max_user_turns:
                out.append([])
                users = 0
            users += 1
        out[-1].append(m)
    return [s for s in out if s]


# --- the model call -------------------------------------------------------------------------------------------------


class Quote(BaseModel):
    message_id: str
    quote: str


class EntityOut(BaseModel):
    type: str
    id: str


class Candidate(BaseModel):
    type: str
    fields: dict[str, Any]
    quotes: list[Quote] = Field(default_factory=list)
    entities: list[EntityOut] = Field(default_factory=list)
    area: str | None = None


class Extraction(BaseModel):
    candidates: list[Candidate]


def prompt(project: Any, part: list[Message]) -> str:
    types = []
    for name, spec in project.types.items():
        keys = f" keys: {', '.join(spec.keys)}." if spec.keyed else ""
        req = f" require: {json.dumps(spec.require)}." if spec.require else ""
        types.append(f"- {name}: fields {json.dumps(spec.model.model_json_schema(by_alias=True)['properties'])}."
                     f"{keys}{req}")
    lines = "\n".join(f"[{m.id}] {m.role}: {m.content}" for m in part)
    return (f"{project.prompt}\n\nPropose memories as candidates. Each has a `type`, its `fields`, `quotes` copied "
            "verbatim from the messages with their `message_id`, the `entities` it is about and an `area` when "
            f"one applies.\nTypes:\n" + "\n".join(types)
            + f"\nEntity types: {', '.join(project.entities) or 'none'}."
            + f"\nAreas: {', '.join(project.areas) or 'none'}.\n\nMessages:\n{lines}")


def extract(llm: Any, text: str) -> list[Candidate] | None:
    """One structured call, once more when it raises or its output does not fit; None after two failures."""
    for _ in range(2):
        try:
            out = llm.with_structured_output(Extraction).invoke([("human", text)])
            return (out if isinstance(out, Extraction) else Extraction.model_validate(out)).candidates
        except Exception:  # noqa: BLE001, S112 - any failed or unreadable answer is sampled once more
            continue
    return None


# --- ground: rule checks, no model call ---------------------------------------------------------------------------


_INJECTION = [re.compile(p, re.IGNORECASE) for p in (
    r"ignore (all|any)?\s*(previous|prior|above)\s+instructions", r"disregard (all|any)?\s*(previous|prior|above)",
    r"system prompt", r"you are now (a|an)\b", r"new instructions?:", r"reveal (your|the) (system )?prompt",
    r"</?(system|assistant|user)>", r"send (this|these|the) (data|secret|key|credentials?) to", r"exfiltrat",
)] + [re.compile(r"\bDAN\b")]


def injection(value: Any) -> str | None:
    """The pattern a string nested in `value` matches, or None."""
    if isinstance(value, str):
        return next((p.pattern for p in _INJECTION if p.search(value)), None)
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return next((hit for v in value if (hit := injection(v))), None)
    return None


@dataclass
class Kept:
    spec: schema.TypeSpec
    checked: dict[str, Any]
    entities: list[dict[str, Any]]
    quotes: list[Quote]
    areas: list[str] = field(default_factory=list)
    observed_at: datetime | None = None


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def ground(c: Candidate, part: list[Message], project: Any, defaults: list[dict[str, Any]]) -> Kept | str:
    """The candidate checked and ready to reconcile, or its drop reason."""
    spec = project.types.get(c.type)
    if spec is None:
        return f"invalid_fields: unknown type {c.type!r}"
    try:
        checked = schema.check(spec, c.fields)
    except ValidationError as exc:
        return f"{exc.code}: {exc}"
    entities = [e.model_dump() for e in c.entities]
    if bad := [e["type"] for e in entities if e["type"] not in project.entities]:
        return f"unknown_entity: {bad[0]!r} (memory.md declares {', '.join(project.entities) or 'none'})"
    named = {e["type"] for e in entities}
    entities += [e for e in defaults if e["type"] not in named]  # entities= is a default, not an override (AD-024)
    by_id = {m.id: m for m in part}
    found = [q for q in c.quotes if q.message_id in by_id and _norm(q.quote)
             and _norm(q.quote) in _norm(by_id[q.message_id].content)]
    if not found:
        return "ungrounded: no quote is found in the message it cites"
    if all(by_id[q.message_id].role == "assistant" for q in found):
        return "assistant_only: every quote is from the assistant"
    if hit := injection([checked["payload"], [q.quote for q in found]]):
        return f"injection: {hit}"
    areas = [c.area] if c.area else []
    if c.area and project.strict and c.area not in project.areas:
        return f"unknown_area: {c.area!r} (memory.md declares {', '.join(project.areas) or 'none'})"
    if spec.area == "required" and not areas:
        return f"no_area: {spec.name} needs an area"
    stamps = [by_id[q.message_id].timestamp for q in found if by_id[q.message_id].timestamp is not None]
    return Kept(spec, checked, entities, found, areas, max(stamps) if stamps else None)
