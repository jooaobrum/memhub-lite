"""`add(messages, infer=True)` (F5): messages cut into slices, one extraction call per slice (once more on bad output),
then rule checks with no model call. What fails a check is dropped with its reason (AD-023).

`check_line` (F10): one line an agent wrote on a page, read with the last messages of the conversation; one model
call returns at most one memory, kept only when its quote is a user's words (AD-031).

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
from memhub_lite.errors import MemhubError, ValidationError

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


def _types(project: Any, names: Any) -> list[str]:
    out = []
    for name in names:
        spec = project.types[name]
        keys = f" keys: {', '.join(spec.keys)}." if spec.keyed else ""
        req = f" require: {json.dumps(spec.require)}." if spec.require else ""
        out.append(f"- {name}: fields {json.dumps(spec.model.model_json_schema(by_alias=True)['properties'])}."
                   f"{keys}{req}")
    return out


def _lines(part: list[Message]) -> str:
    return "\n".join(f"[{m.id}] {m.role}: {m.content}" for m in part)


def prompt(project: Any, part: list[Message]) -> str:
    types = _types(project, project.types)
    lines = _lines(part)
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
    entities = schema.subjects(entities, [n for n, mode in project.entities.items() if mode["isolate"]])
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


_checked = messages  # check_line's `messages` argument shadows the function


# --- check_line (F10): one line an agent wrote ----------------------------------------------------------------------


LINE_INSTRUCTIONS = (
    "An agent wrote the line below on a memory page. Return at most ONE memory that states what the line states, and "
    "only when a USER message below says it: `quote` copies the words of that user message verbatim. Never quote the "
    "assistant, never quote the line itself, never add what the line does not say. If no user message says it, "
    "return `memory: null`."
)


class LineMemory(BaseModel):
    type: str
    fields: dict[str, Any]
    quote: str


class LineAnswer(BaseModel):
    memory: LineMemory | None  # required: an answer without the key is unreadable


def _bound(project: Any, subjects: Any) -> list[dict[str, Any]]:
    """The page's subjects checked, isolate ids normalised; the model never chooses them."""
    if not isinstance(subjects, (list, tuple)):
        raise ValidationError("subjects must be a list of {\"type\", \"id\", \"role\"?}")
    for i, e in enumerate(subjects):
        ok = (isinstance(e, dict) and set(e) <= {"type", "id", "role"} and {"type", "id"} <= set(e)
              and all(isinstance(e[k], str) and e[k].strip() for k in e))
        if not ok or e["type"] not in project.entities:
            raise ValidationError(f"subjects.{i}: a subject is {{\"type\", \"id\", \"role\"?}} of a declared entity "
                                  f"type ({', '.join(project.entities) or 'none'}), got {e!r}")
    return schema.subjects(list(subjects), [n for n, mode in project.entities.items() if mode["isolate"]])


def _cite(quote: str, window: list[Message]) -> str:
    """The id of the message the quote is found in: a user message first, else an assistant one, else ""."""
    q = _norm(quote)
    for role in ("user", "assistant"):
        for m in window:
            if q and m.role == role and q in _norm(m.content):
                return m.id
    return ""


def _answer(llm: Any, text: str) -> LineAnswer:
    for _ in range(2):
        try:
            out = llm.with_structured_output(LineAnswer).invoke([("human", text)])
            return out if isinstance(out, LineAnswer) else LineAnswer.model_validate(out)
        except Exception:  # noqa: BLE001, S112 - any failed or unreadable answer is sampled once more
            continue
    raise MemhubError("the line check got no readable answer from the model twice")


def check_line(llm: Any, project: Any, line: Any, messages: Any, *, types: Any = None, scope: Any,
               subjects: Any = (), context: int = 30) -> tuple[Kept | None, str | None]:
    """`(memory, None)`, `(None, reason)`, or `(None, None)` when nothing was said (AD-031). One model call when the
    line is checked; none for an injected line, a window with no user message, or no type the folder may hold."""
    if not isinstance(line, str) or not line.strip():
        raise ValidationError(f"line must be a non-blank text, not {line!r}")
    if scope not in ("user", "workspace"):
        raise ValidationError(f"scope must be 'user' or 'workspace', not {scope!r}")
    if not isinstance(messages, list):
        raise ValidationError(f"messages must be a list of {{\"role\", \"content\"}}, not {type(messages).__name__}")
    names = list(project.types) if types is None else types
    if not isinstance(names, (list, tuple)) or any(n not in project.types for n in names):
        raise ValidationError(f"types must name memory.md types ({', '.join(project.types)}), not {types!r}")
    bound = _bound(project, subjects)
    if hit := injection(line):
        return None, f"injection: {hit}"
    offered = [n for n in project.types if n in names and (not project.types[n].scopes
                                                           or scope in project.types[n].scopes)]
    if not offered:
        return None, f"invalid_fields: no memory type may be written in the {scope} folder"
    said = [m for m in messages if isinstance(m, dict) and m.get("role") in ("user", "assistant")
            and isinstance(m.get("content"), str)]
    said = said[-context:] if context > 0 else []
    if not any(m["role"] == "user" for m in said):
        return None, None
    window = _checked(said)
    text = (f"{project.prompt}\n\n{LINE_INSTRUCTIONS}\nTypes:\n" + "\n".join(_types(project, offered))
            + f"\n\nMessages:\n{_lines(window)}\n\nThe line: {line}")
    found = _answer(llm, text).memory
    if found is None:
        return None, None
    if found.type not in offered:
        return None, f"invalid_fields: type {found.type!r} is not offered here (offered: {', '.join(offered)})"
    c = Candidate(type=found.type, fields=found.fields, quotes=[Quote(message_id=_cite(found.quote, window),
                                                                      quote=found.quote)])
    kept = ground(c, window, project, bound)
    return (None, kept) if isinstance(kept, str) else (kept, None)
