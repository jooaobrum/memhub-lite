"""`add(messages, infer=True)` (F5): messages cut into slices, one extraction call per slice (once more on bad output),
then rule checks with no model call. What fails a check is dropped with its reason (AD-023).

`check_line` (F10): one line an agent wrote on a page, read with the last messages of the conversation; one model
call returns at most one memory, kept only when its quote is a user's words (AD-031).

A reason starts with one code: invalid_fields, require, unknown_key, ungrounded, assistant_only, injection,
unknown_area, no_area, guess, stale, expired, bad_output. An entity of a type memory.md does not declare is left off
the memory, which is kept.

Every structured call goes through `structured()`: function calling where the model offers it (OpenAI's default strict
json_schema mode refuses the free-form `fields` mapping).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from memhub_lite import schema
from memhub_lite.errors import MemhubError, ValidationError

ROLES = ("user", "assistant", "system", "tool")
# words that make a statement a guess: a guess is never team memory (F9)
HEDGE = re.compile(r"\b(i guess|i think|i suppose|i assume|i believe|not sure|unsure|maybe|perhaps|probably|possibly|"
                   r"might|could be|may be|likely|seems?|apparently)\b", re.IGNORECASE)


def _fc(llm: Any, schema: Any) -> Any:
    try:
        return llm.with_structured_output(schema, method="function_calling")
    except (TypeError, ValueError, NotImplementedError):
        return llm.with_structured_output(schema)


_RESPONSES: set[int] = set()  # models whose function tools work only through the Responses API


class _Routed:
    """A call that first goes the model's usual way. A model that can use the Responses API (LangChain's OpenAI and
    Azure OpenAI models: `use_responses_api`) and answers HTTP 400 - a reasoning model whose Chat Completions endpoint
    refuses function tools, e.g. gpt-5.6-luna, whatever the provider's wording - is asked once more through the
    Responses API on a copy of the app's model (never changed); when that works, the model goes that way from then on.
    When it fails too (an Azure api_version without the Responses API, a request bad either way), the first error is
    raised."""

    def __init__(self, llm: Any, build: Any) -> None:
        self.llm, self.build = llm, build

    def _via_responses(self) -> Any:
        return self.build(self.llm.model_copy(update={"use_responses_api": True}))

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        if id(self.llm) in _RESPONSES:
            return self._via_responses().invoke(*args, **kwargs)
        try:
            return self.build(self.llm).invoke(*args, **kwargs)
        except Exception as exc:
            if not (getattr(exc, "status_code", None) == 400 and getattr(self.llm, "use_responses_api", True) is not True
                    and callable(getattr(self.llm, "model_copy", None))):
                raise
            try:
                out = self._via_responses().invoke(*args, **kwargs)
            except Exception:  # noqa: BLE001 - the Responses API did not help: the model's own error is the answer
                raise exc from None
            _RESPONSES.add(id(self.llm))
            return out


def structured(llm: Any, schema: Any) -> Any:
    """`llm.with_structured_output(schema)` answered by function calling when the model takes `method=` (F6), through
    the Responses API when the model needs it for function tools."""
    return _Routed(llm, lambda m: _fc(m, schema))


def with_tools(llm: Any, tools: list[Any]) -> Any:
    """`llm.bind_tools(tools)`, routed like `structured`."""
    return _Routed(llm, lambda m: m.bind_tools(tools))


def _require(*names: str) -> Any:
    """A JSON schema hook listing `names` as required while parsing still tolerates their absence (the check that
    follows drops what lacks them, instead of the whole answer)."""
    def extra(schema: dict[str, Any]) -> None:
        schema["required"] = sorted({*schema.get("required", []), *names})
    return extra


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
    message_id: str = Field(description="the id in brackets of the message the words are copied from")
    quote: str = Field(description="words copied verbatim from that message")


class EntityOut(BaseModel):
    type: str = Field(description="one of the entity types listed; never another")
    id: str


class Candidate(BaseModel):
    model_config = ConfigDict(json_schema_extra=_require("quotes", "entities"))

    type: str
    fields: dict[str, Any] = Field(description="the type's fields, each a plain value")
    quotes: list[Quote] = Field(default_factory=list, description="REQUIRED: at least one verbatim quote; a "
                                                                  "candidate without one is discarded")
    entities: list[EntityOut] = Field(default_factory=list, description="only of the entity types listed; empty "
                                                                         "when none applies")
    area: str | None = None


class Extraction(BaseModel):
    candidates: list[Candidate]


def _kind(f: schema.FieldSpec) -> str:
    """A field as memory.md declares it: `str`, `list[str]`, `list[{cause: str, action: str?}]`, `?` when optional."""
    items = ", ".join(n + ": " + k + ("?" if o else "") for n, k, o in f.items)
    kind = f"list[{{{items}}}]" if f.kind == "objects" else f.kind
    return f"{f.name}: {kind}{'?' if f.optional else ''}" + (f" ({f.description})" if f.description else "")


def _types(project: Any, names: Any) -> list[str]:
    """One line per type: its fields as declared in memory.md (F8: never JSON Schema, which a model copies back as
    values and whose nested `$ref` it cannot see)."""
    out = []
    for name in names:
        spec = project.types[name]
        keys = f" key is one of: {', '.join(spec.keys)}." if spec.keyed else ""
        req = f" require: {json.dumps(spec.require)}." if spec.require else ""
        out.append(f"- {name}: fields {{{', '.join(_kind(f) for f in spec.fields.values())}}}.{keys}{req}")
    return out


def _lines(part: list[Message]) -> str:
    """Each message with its id, and its date when it has one (relative dates become absolute)."""
    return "\n".join(f"[{m.id}] ({m.timestamp:%Y-%m-%d %H:%M}) {m.role}: {m.content}" if m.timestamp
                     else f"[{m.id}] {m.role}: {m.content}" for m in part)


INSTRUCTIONS = (
    "Propose memories as candidates. Each has a `type` and its `fields` (plain values). Every candidate MUST have "
    "`quotes`: words copied verbatim from the message that states it, with that message's `message_id`; a candidate "
    "without a quote is discarded. Name `entities` only of the entity types listed (none listed: leave `entities` "
    "empty), and an `area` only when one is listed and applies.")


def prompt(project: Any, part: list[Message]) -> str:
    types = _types(project, project.types)
    lines = _lines(part)
    return (f"{project.prompt}\n\n{INSTRUCTIONS}\nTypes:\n" + "\n".join(types)
            + f"\nEntity types: {', '.join(project.entities) or 'none'}."
            + f"\nAreas: {', '.join(project.areas) or 'none'}.\n\nMessages:\n{lines}")


def extract(llm: Any, text: str) -> list[Candidate] | None:
    """One structured call, once more when it raises or its output does not fit; None after two failures."""
    for _ in range(2):
        try:
            out = structured(llm, Extraction).invoke([("human", text)])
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
    hedged: bool = False  # F9: the user only guessed it: never team memory, `inferred` in personal memory


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def hedged(quote: str, message: str) -> bool:
    """The quote, read with the start of its sentence, says the user is guessing (`I guess X could be Y`)."""
    text, q = _norm(message), _norm(quote)
    at = text.find(q)
    if at < 0:
        return bool(HEDGE.search(q))
    start = max(text.rfind(c, 0, at) for c in ".!?\n") + 1
    return bool(HEDGE.search(text[start:at + len(q)]))


def ground(c: Candidate, part: list[Message], project: Any, defaults: list[dict[str, Any]]) -> Kept | str:
    """The candidate checked and ready to reconcile, or its drop reason."""
    spec = project.types.get(c.type)
    if spec is None:
        return f"invalid_fields: unknown type {c.type!r}"
    try:  # a field the type does not declare is the model's addition (the page's machine, say): left off
        checked = schema.check(spec, {k: v for k, v in c.fields.items() if k in spec.fields})
    except ValidationError as exc:
        return f"{exc.code}: {exc}"
    # an entity of a type memory.md does not declare is invented: left off, the memory kept (F8)
    entities = [e.model_dump() for e in c.entities if e.type in project.entities]
    entities = schema.subjects(entities, [n for n, mode in project.entities.items() if mode["isolate"]])
    named = {e["type"] for e in entities}
    entities += [e for e in defaults if e["type"] not in named]  # entities= is a default, not an override (AD-024)
    by_id = {m.id: m for m in part}
    found = []
    for q in c.quotes:  # grounded by the words: a mis-copied id is looked up by the quote (user messages first)
        if not (q.message_id in by_id and _norm(q.quote) and _norm(q.quote) in _norm(by_id[q.message_id].content)):
            q = Quote(message_id=_cite(q.quote, part), quote=q.quote)
        if q.message_id:
            found.append(q)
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
    guess = any(hedged(q.quote, by_id[q.message_id].content) for q in found if by_id[q.message_id].role == "user")
    return Kept(spec, checked, entities, found, areas, max(stamps) if stamps else None, guess)


_checked = messages  # check_line's `messages` argument shadows the function


# --- check_line (F10): one line an agent wrote ----------------------------------------------------------------------


LINE_INSTRUCTIONS = (
    "An agent wrote the line below on a memory page. Return at most ONE memory that states what the line states, and "
    "only when a USER message below says it: `quote` copies the words of that user message verbatim. Never quote the "
    "assistant, never quote the line itself, never add what the line does not say. If no user message says it, "
    "return `memory: null`."
)


class LineMemory(BaseModel):
    model_config = ConfigDict(json_schema_extra=_require("quote"))

    type: str
    fields: dict[str, Any] = Field(description="the type's fields, each a plain value")
    quote: str = Field("", description="REQUIRED: the user's words copied verbatim; without them nothing is kept")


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
            out = structured(llm, LineAnswer).invoke([("human", text)])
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
    if isinstance(kept, str):
        return None, kept
    if kept.hedged and scope == "workspace":
        return None, f"guess: the user only guessed it ({found.quote!r}); a guess is never team memory"
    return kept, None
