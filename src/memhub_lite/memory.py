"""`Memory`: memhub on the app's own Postgres connection and models.

    mem = Memory(db=pool, llm=chat_model, embedder=embeddings)   # creates its tables IF NOT EXISTS
    m = mem.scope(workspace_id="plant-a", user_id="tech-42", run_id=ticket_id)
    res = m.add("Pump P-101 runs at 7 mm/s")                      # WriteResult(events=[...], dropped=[])
    m.get(res.events[0].id); m.history(res.events[0].id)
    m.search("E47", filters={"entities": [{"type": "machine", "id": "P-101"}]}, widen=True)
    m.add(chat_messages, infer=True, entities=[{"type": "machine", "id": "P-101"}])

Every call carries `workspace_id`, `user_id` and `run_id` (bound once by `scope()`), checked before any database or
model call. memhub borrows `db` and never closes it. No result carries an embedding.

The rules live once, in `ScopedMemory` (one caller's view); each `Memory` method binds the ids and calls it. `Memory`
holds what needs no caller: settings, the project, the store, the models and the field checks.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import psycopg
from pydantic import BaseModel, Field

from memhub_lite import extract, pages, reconcile, schema, search
from memhub_lite.config import Project, Settings, load
from memhub_lite.errors import ConfigError, Forbidden, MemhubError, NotFound, SchemaError, ValidationError
from memhub_lite.filters import Declared, parse
from memhub_lite.pages import ARCHIVE, AUTO, Page, PageChange
from memhub_lite.reconcile import successor
from memhub_lite.schema import needs_review
from memhub_lite.store import Store

__all__ = ["ConfigError", "Dropped", "Event", "Forbidden", "Hit", "MemhubError", "Memory", "NotFound", "Page",
           "PageChange", "Record", "SchemaError", "ScopedMemory", "ValidationError", "WriteResult", "needs_review"]

TEXT_TYPE = "fact"  # a plain-text add (AD-004)
NOT_FOUND = "no such memory"
NOTHING_PENDING = "nothing is pending review for this memory"
STATUSES = ("active", "candidate", "archived", "rejected", "flag")
Status = Literal["active", "candidate", "archived", "rejected", "flag"]
Row = dict[str, Any]


# --- results (plan doors 2 and 5) --------------------------------------------------------------------------------


class Event(BaseModel):
    """One memory a write touched. `id` is the stable memory id apps store and pass back."""

    id: str
    version: int
    event: Literal["ADD", "UPDATE", "MERGE", "PENDING", "CONFLICT"]
    status: Status
    type: str
    scope: Literal["user", "workspace"]
    content: str


class Dropped(BaseModel):
    """Something a write decided not to keep, and why."""

    content: str | None = None
    reason: str


class WriteResult(BaseModel):
    events: list[Event]
    dropped: list[Dropped] = Field(default_factory=list)


class Record(BaseModel):
    """One version of a memory, as an app sees it: everything but the embedding."""

    id: str
    version: int
    type: str
    scope: Literal["user", "workspace"]
    status: Status
    content: str
    payload: dict[str, Any]
    entities: list[Any]
    areas: list[str]
    evidence: list[Any]
    workspace_id: str
    user_id: str
    run_id: str
    agent_id: str | None
    created_by: str
    reviewed_by: str | None = None
    observed_at: datetime
    created_at: datetime

    @classmethod
    def of(cls, row: Mapping[str, Any]) -> Record:
        return cls(**{**{k: v for k, v in row.items() if k not in ("id", "memory_id")}, "id": str(row["memory_id"])})


class Hit(Record):
    """A search hit (F3 door 2, F4 door 4): the record, its similarity (1 - cosine distance), which leg found it, and
    its tier when `widen=True`."""

    similarity: float | None  # None with no embedder (or a row stored without a vector)
    matched_by: Literal["vector", "keyword", "both"]
    tier: Literal["subject", "broader", "general"] | None = None


def _event(row: Row, event: str, content: str | None = None) -> Event:
    return Event(id=str(row["memory_id"]), version=row["version"], event=event, status=row["status"],
                 type=row["type"], scope=row["scope"], content=row["content"] if content is None else content)


# --- who a call is for ------------------------------------------------------------------------------------------


class CallContext(BaseModel):
    workspace_id: str
    user_id: str
    run_id: str
    agent_id: str | None = None
    roles: list[str] = Field(default_factory=list)

    @classmethod
    def of(cls, workspace_id: Any, user_id: Any, run_id: Any, agent_id: Any = None, roles: Any = ()) -> CallContext:
        missing = [n for n, v in (("workspace_id", workspace_id), ("user_id", user_id), ("run_id", run_id))
                   if v is None or not str(v).strip()]
        if missing:
            raise ValidationError(f"{', '.join(missing)} {'is' if len(missing) == 1 else 'are'} required on every "
                                  "memhub call")
        return cls(workspace_id=str(workspace_id), user_id=str(user_id), run_id=str(run_id),
                   agent_id=None if agent_id is None else str(agent_id), roles=[str(r) for r in roles or ()])


def _check_db(db: Any) -> None:
    if isinstance(db, psycopg.AsyncConnection) or not (
        isinstance(db, psycopg.Connection) or callable(getattr(db, "connection", None))
    ):
        raise TypeError(f"db must be a psycopg.Connection or a pool with .connection() (e.g. ConnectionPool), "
                        f"not {type(db).__name__}; memhub never opens its own connection")


def _check_model(name: str, model: Any, method: str) -> None:
    if not callable(getattr(model, method, None)):
        raise TypeError(f"{name} must offer .{method}() (a LangChain {'chat' if name != 'embedder' else 'embedding'} "
                        f"model), not {type(model).__name__}")


def _memory_id(value: Any) -> uuid.UUID:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except ValueError:
        raise NotFound(NOT_FOUND) from None


def _fields(value: Any, verb: str) -> dict[str, Any]:
    """A write's fields: a mapping as given, a text as `{"content": text}`."""
    if isinstance(value, str):
        return {"content": value}
    if not isinstance(value, dict):
        raise ValidationError(f"{verb} takes a text or a fields mapping, not {value.__class__.__name__}")
    return value


def _same_key(spec: schema.TypeSpec, payload: Mapping[str, Any], fields: Mapping[str, Any], verb: str,
              instead: str) -> None:
    """A keyed type keeps its `key` when fields are merged over a version (AD-015)."""
    key = payload.get("key")
    if spec.keyed and "key" in fields and not (
            isinstance(fields["key"], str) and fields["key"].strip().casefold() == str(key or "").casefold()):
        raise ValidationError(f"{spec.name}: key cannot change on {verb} ({key!r} -> {fields['key']!r}): {instead}")


class Memory:
    """memhub for one app. See the module docstring; the rules are in `ScopedMemory`."""

    def __init__(self, db: Any, llm: Any, embedder: Any = None, judge: Any = None,
                 config: str | Path | Mapping[str, Any] | None = None) -> None:
        _check_db(db)
        _check_model("llm", llm, "with_structured_output")
        if embedder is not None:  # None: keyword-only memory, nothing is embedded (F15)
            _check_model("embedder", embedder, "embed_query")
        if judge is not None:
            _check_model("judge", judge, "with_structured_output")
        self.settings: Settings
        self.project: Project
        self.settings, self.project = load(config)
        self.llm = llm
        self.embedder = embedder
        self.judge = judge if judge is not None else llm
        self.store = Store(db, self.settings.table_prefix, self.settings.embedding_dim)
        self.store.bootstrap()

    def scope(self, workspace_id: Any = None, user_id: Any = None, run_id: Any = None, agent_id: Any = None,
              roles: Any = ()) -> ScopedMemory:
        """A client with the ids bound: the same methods, no id arguments."""
        return ScopedMemory(self, CallContext.of(workspace_id, user_id, run_id, agent_id, roles))

    def check_fields(self, type: str, fields: dict[str, Any]) -> dict[str, Any]:
        """`{"content", "payload"}` that `add` would store for these fields, or the `ValidationError` it would raise.
        Saves nothing: no SQL, no model call, no ids needed."""
        return schema.check(self._type(type), fields)

    # --- the calls: each binds the ids (checked before any SQL) and runs the ScopedMemory method of that name -------

    def add(self, data: Any, *, type: str | None = None, scope: str | None = None, entities: Any = None,
            evidence: Any = None, infer: bool = False, thread_id: Any = None, workspace_id: Any = None,
            user_id: Any = None, run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> WriteResult:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).add(
            data, type=type, scope=scope, entities=entities, evidence=evidence, infer=infer, thread_id=thread_id)

    def update(self, id: Any, fields: Any, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
               agent_id: Any = None, roles: Any = ()) -> WriteResult:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).update(id, fields)

    def propose(self, type: str, fields: Any, *, scope: str | None = None, entities: Any = None, evidence: Any = None,
                approve: bool = False, memory_id: Any = None, user_requested: bool = False, workspace_id: Any = None,
                user_id: Any = None, run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> WriteResult:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).propose(
            type, fields, scope=scope, entities=entities, evidence=evidence, approve=approve, memory_id=memory_id,
            user_requested=user_requested)

    def queue(self, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None, agent_id: Any = None,
              roles: Any = ()) -> list[Record]:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).queue()

    def approve(self, id: Any, fields: Any = None, *, workspace_id: Any = None, user_id: Any = None,
                run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> Record:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).approve(id, fields)

    def reject(self, id: Any, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
               agent_id: Any = None, roles: Any = ()) -> Record:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).reject(id)

    def promote(self, id: Any, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
                agent_id: Any = None, roles: Any = ()) -> WriteResult:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).promote(id)

    def delete(self, id: Any, *, hard: bool = False, workspace_id: Any = None, user_id: Any = None,
               run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> None:
        self.scope(workspace_id, user_id, run_id, agent_id, roles).delete(id, hard=hard)

    def delete_all(self, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None, agent_id: Any = None,
                   roles: Any = ()) -> int:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).delete_all()

    def get(self, id: Any, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
            agent_id: Any = None, roles: Any = ()) -> Record:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).get(id)

    def history(self, id: Any, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
                agent_id: Any = None, roles: Any = ()) -> list[Record]:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).history(id)

    def search(self, query: Any, *, top_k: Any = 5, types: Any = None, filters: Any = None, widen: Any = False,
               hybrid: Any = None, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
               agent_id: Any = None, roles: Any = ()) -> list[Hit]:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).search(
            query, top_k=top_k, types=types, filters=filters, widen=widen, hybrid=hybrid)

    def get_all(self, *, status: Any = "active", types: Any = None, filters: Any = None, workspace_id: Any = None,
                user_id: Any = None, run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> list[Record]:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).get_all(status=status, types=types,
                                                                                   filters=filters)

    def render(self, path: Any, *, personal: Any = False, workspace_id: Any = None, user_id: Any = None,
               run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> Page:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).render(path, personal=personal)

    def write_page(self, path: Any, text: Any, *, personal: Any = False, edit: Any = False, messages: Any = None,
                   workspace_id: Any = None, user_id: Any = None, run_id: Any = None, agent_id: Any = None,
                   roles: Any = ()) -> list[PageChange]:
        return self.scope(workspace_id, user_id, run_id, agent_id, roles).write_page(
            path, text, personal=personal, edit=edit, messages=messages)

    # --- what needs no caller -------------------------------------------------------------------------------------

    def _type(self, name: Any) -> schema.TypeSpec:
        spec = self.project.types.get(name) if isinstance(name, str) else None
        if spec is None:
            raise ValidationError(f"unknown type {name!r}: {self.project.path.name} declares "
                                  f"{', '.join(sorted(self.project.types))}")
        return spec

    def _isolated(self) -> list[str]:
        return [n for n, mode in self.project.entities.items() if mode["isolate"]]

    def _declared(self) -> Declared:
        return Declared(tuple(sorted(self.project.types)), tuple(sorted(self.project.areas)),
                        tuple(sorted(self.project.entities)), tuple(self._isolated()))

    def _entities(self, entities: Any) -> list[dict[str, Any]]:
        """F4 door 1: `[{"type", "id", "role"?}]`, types declared in memory.md."""
        if entities is None:
            return []
        declared = ", ".join(self.project.entities) or "none"
        if not isinstance(entities, list):
            raise ValidationError(f"entities must be a list of {{\"type\", \"id\"}} (declared types: {declared})")
        out = []
        for i, e in enumerate(entities):
            ok = (isinstance(e, dict) and set(e) <= {"type", "id", "role"} and {"type", "id"} <= set(e)
                  and all(isinstance(e[k], str) and e[k].strip() for k in e))
            if not ok:
                raise ValidationError(f"entities.{i}: an entity is {{\"type\": str, \"id\": str, \"role\"?: str}}, "
                                      f"got {e!r} (declared types: {declared})")
            if e["type"] not in self.project.entities:
                raise ValidationError(f"entities.{i}: unknown entity type {e['type']!r} (declared types: {declared})")
            out.append(dict(e))
        return schema.subjects(out, self._isolated())  # AD-032

    @staticmethod
    def _evidence(evidence: Any) -> list[dict[str, Any]]:
        if evidence is None:
            return []
        if not isinstance(evidence, list) or not all(
                isinstance(e, dict) and all(isinstance(e.get(k), str) and e[k].strip() for k in ("kind", "id"))
                for e in evidence):
            raise ValidationError('evidence must be a list of {"kind": str, "id": str, ...} mappings')
        return [dict(e) for e in evidence]

    def _scope(self, spec: schema.TypeSpec, scope: str | None) -> str:
        if scope is None:
            scope = spec.scopes[0] if spec.scopes and len(spec.scopes) == 1 else "user"
        if scope not in ("user", "workspace"):
            raise ValidationError(f"scope must be 'user' or 'workspace', not {scope!r}")
        if spec.scopes and scope not in spec.scopes:
            raise ValidationError(f"scope {scope!r} is not allowed for {spec.name} (allowed: {', '.join(spec.scopes)})")
        return scope

    def _embed(self, content: str) -> list[float] | None:
        """The content's vector, or None with no embedder (stored as NULL; search and merges go by text)."""
        if self.embedder is None:
            return None
        vector = list(self.embedder.embed_query(content))
        if len(vector) != self.settings.embedding_dim:
            raise ConfigError(f"the embedder returned {len(vector)} dimensions but embedding_dim is "
                              f"{self.settings.embedding_dim}")
        return vector

    def _requires_review(self, row: Mapping[str, Any]) -> bool:
        spec = self.project.types.get(row["type"])
        return spec is None or spec.review is True  # a type memory.md no longer declares: the approver decides


class ScopedMemory:
    """`Memory` with `workspace_id`, `user_id`, `run_id` (and `agent_id`, `roles`) bound; every rule of a call."""

    def __init__(self, memory: Memory, ctx: CallContext):
        self.memory = memory
        self.ctx = ctx

    def check_fields(self, type: str, fields: dict[str, Any]) -> dict[str, Any]:
        return self.memory.check_fields(type, fields)

    # --- writes ---------------------------------------------------------------------------------------------

    def add(self, data: Any, *, type: str | None = None, scope: str | None = None, entities: Any = None,
            evidence: Any = None, infer: bool = False, thread_id: Any = None) -> WriteResult:
        """A memory from fields of a memory.md type (a text is `{"content": text}`, type `fact`), with no chat model
        call; or, with `infer=True`, the memories a conversation holds (F5). `scope=None` is the type's only scope,
        else user (AD-006). Every write is reconciled against what is stored (F4). A thread (`thread_id`, default
        `run_id`) is extracted once: messages already extracted are skipped (F8)."""
        m = self.memory
        if not isinstance(infer, bool):
            raise ValidationError(f"infer must be True or False, not {infer!r}")
        if thread_id is not None and not (infer and isinstance(thread_id, str) and thread_id.strip()):
            raise ValidationError(f"thread_id must be a non-blank text, given with infer=True, not {thread_id!r}")
        bound, extra = m._entities(entities), m._evidence(evidence)
        if infer:
            return self._learn(extract.messages(data), bound, extra, thread_id or self.ctx.run_id)
        data = _fields(data, "add")
        spec = m._type(TEXT_TYPE if type is None else type)
        scope = m._scope(spec, scope)
        return WriteResult(events=[self._write(spec, scope, schema.check(spec, data), bound, extra)])

    def _write(self, spec: schema.TypeSpec, scope: str, checked: dict[str, Any], entities: list[dict[str, Any]],
               evidence: list[dict[str, Any]], areas: list[str] | None = None, observed_at: datetime | None = None,
               vector: list[float] | None = None, route: Literal["rule", "candidate", "approved"] = "rule") -> Event:
        """Embed once, reconcile against the peers (F4), write the version the decision asks for, routed by the review
        rule (F6) or, for `propose` (F7), always waiting or approved by the caller."""
        m, ctx = self.memory, self.ctx
        content, payload = checked["content"], checked["payload"]
        vector = m._embed(content) if vector is None else vector
        peers = m.store.peers(ctx.workspace_id, spec.name, scope, ctx.user_id if scope == "user" else None, vector)
        new = reconcile.New(spec.name, content, payload, entities, ctx.run_id, keyed=spec.keyed)
        d = reconcile.decide(new, peers, isolated=m._isolated(), duplicate=m.settings.reconcile.duplicate,
                             judge_band=m.settings.reconcile.judge_band, judge=m.judge)
        rule = needs_review(spec.review, scope, m.settings.review) if route == "rule" else route == "candidate"
        waits = d.action == "conflict" or rule  # L11: a conflict always waits
        status = "candidate" if waits else "active"
        written = {"run_id": ctx.run_id, "agent_id": ctx.agent_id, "created_by": ctx.user_id, "status": status,
                   "reviewed_by": None if waits else AUTO if route == "rule" else ctx.user_id, "content": content,
                   "payload": payload, "embedding": vector, "entities": d.entities}
        if d.action == "add":
            row = dict(written, memory_id=str(uuid.uuid4()), version=1, type=spec.name, scope=scope,
                       workspace_id=ctx.workspace_id, user_id=ctx.user_id, areas=areas or [], evidence=evidence,
                       observed_at=observed_at)
            m.store.write(row)
            return _event(row, "ADD" if status == "active" else "PENDING")
        t = d.target
        assert t is not None
        evidence_all = reconcile.merge_evidence(t["evidence"], evidence)
        if d.action == "merge":  # evidence (and same-run subjects) only: content, status, author unchanged (AD-017)
            row = successor(t, t["last_version"] + 1, entities=d.entities, evidence=evidence_all)
            m.store.write(row, archive=t["row_id"])
            return _event(row, "MERGE")
        row = successor(t, t["last_version"] + 1, **written, evidence=evidence_all)
        replaces = d.action == "update" and not (t["status"] == "active" and waits)
        m.store.write(row, archive=t["row_id"] if replaces else None)  # AD-018, AD-019
        return _event(row, d.action.upper())

    def _learn(self, msgs: list[extract.Message], bound: list[dict[str, Any]], evidence: list[dict[str, Any]],
               thread: str) -> WriteResult:
        """F5: one extraction call per slice, ground, then reconcile and write each kept candidate. F8: only the
        messages after the thread's watermark, which then moves to the last message (not if a write raised)."""
        m, ctx = self.memory, self.ctx
        result = WriteResult(events=[])
        mark = m.store.watermark(ctx.workspace_id, thread)
        new = extract.unseen(msgs, *mark) if mark else msgs
        if not new:
            return result
        first = len(msgs) - len(new)  # position of the slice's first message in the call
        for part in extract.slices(new, m.settings.extraction.segment_max_user_turns):
            first += len(part)
            candidates = extract.extract(m.llm, extract.prompt(m.project, part))
            if candidates is None:
                result.dropped.append(Dropped(content=None, reason="bad_output: the model's answer could not be read "
                                                                   "twice; nothing was kept from messages "
                                                                   f"{first - len(part)}-{first - 1}"))
                continue
            for c in candidates:
                kept = extract.ground(c, part, m.project, bound)
                if isinstance(kept, str):
                    result.dropped.append(Dropped(content=json.dumps({"type": c.type, "fields": c.fields},
                                                                     default=str), reason=kept))
                    continue
                role = {msg.id: msg.role for msg in part}  # a page tells the user's words from the assistant's (AD-034)
                quotes = [{"kind": "message", "id": q.message_id, "quote": q.quote, "role": role[q.message_id]}
                          for q in kept.quotes]
                result.events.append(self._write(kept.spec, m._scope(kept.spec, None), kept.checked, kept.entities,
                                                 [*quotes, *evidence], kept.areas, kept.observed_at))
        m.store.advance(ctx.workspace_id, thread, msgs[-1].id, len(msgs), ctx.run_id,
                        {"messages": len(new), "events": len(result.events), "dropped": len(result.dropped)})
        return result

    def update(self, id: Any, fields: Any) -> WriteResult:
        """A new active version: `fields` merged over the active version's payload, checked, re-embedded (AD-015).
        A workspace memory needs the approver role (AD-011)."""
        m, ctx = self.memory, self.ctx
        mid = _memory_id(id)
        fields = _fields(fields, "update")
        for attempt in range(2):
            rows = m.store.versions(mid, ctx.workspace_id, ctx.user_id)
            active = next((r for r in reversed(rows) if r["status"] == "active"), None)
            if active is None:
                raise NotFound(NOT_FOUND)
            self._may_change(active, "updating")
            spec = m._type(active["type"])
            _same_key(spec, active["payload"], fields, "update", "add a new memory instead")
            checked = schema.check(spec, {**active["payload"], **fields})
            # F6: the owner's edit of a type that requires review is an edit proposal; an approver's edit of a
            # workspace memory is reviewed by them; any other edit is let in by the rule
            proposal = active["scope"] == "user" and spec.review is True
            pending = [r["row_id"] for r in rows if r["status"] == "candidate" and r["version"] > active["version"]]
            row = successor(active, max(r["version"] for r in rows) + 1, status="candidate" if proposal else "active",
                            content=checked["content"], payload=checked["payload"],
                            embedding=m._embed(checked["content"]), run_id=ctx.run_id, agent_id=ctx.agent_id,
                            created_by=f"user:{ctx.user_id}",  # a person's edit (AD-020)
                            reviewed_by=None if proposal else ctx.user_id if active["scope"] == "workspace" else AUTO)
            try:
                m.store.write(row, archive=pending if proposal else [active["row_id"], *pending])
            except psycopg.errors.UniqueViolation:
                if attempt:
                    raise
                continue  # another update took this version: read again and merge over it
            return WriteResult(events=[_event(row, "UPDATE")])
        raise AssertionError("unreachable")

    def _may_change(self, row: Mapping[str, Any], doing: str) -> None:
        role = self.memory.settings.roles.approve
        if row["scope"] == "workspace" and role not in self.ctx.roles:
            raise Forbidden(f"{doing} a workspace memory needs the {role!r} role")

    # --- proposals (F7) ---------------------------------------------------------------------------------------

    def propose(self, type: str, fields: Any, *, scope: str | None = None, entities: Any = None, evidence: Any = None,
                approve: bool = False, memory_id: Any = None, user_requested: bool = False) -> WriteResult:
        """A memory that waits for review whatever the rule says, or is active when `approve=True` and the caller may
        approve it. `memory_id` corrects the caller's own pending candidate. A proposal close to one a reviewer
        rejected is refused (a `rejected:` drop) unless `user_requested`."""
        m = self.memory
        for name, value in (("approve", approve), ("user_requested", user_requested)):
            if not isinstance(value, bool):
                raise ValidationError(f"{name} must be True or False, not {value!r}")
        spec = m._type(type)
        scope = m._scope(spec, scope)
        checked = schema.check(spec, _fields(fields, "propose"))
        bound, extra = m._entities(entities), m._evidence(evidence)
        if approve and not self._may_review({"scope": scope, "type": spec.name, "user_id": self.ctx.user_id}):
            raise Forbidden(f"approving a {spec.name} needs the {m.settings.roles.approve!r} role")
        route: Literal["candidate", "approved"] = "approved" if approve else "candidate"
        if memory_id is not None:
            return self._correct(spec, memory_id, checked, bound, extra, route)
        vector = m._embed(checked["content"])
        if not user_requested:
            r = self._rejected(spec.name, scope, checked, bound, vector)
            if r is not None:
                return WriteResult(events=[], dropped=[Dropped(
                    content=json.dumps(checked["payload"], default=str),
                    reason=f"rejected: a reviewer rejected this before (#{r['memory_id']})")])
        return WriteResult(events=[self._write(spec, scope, checked, bound, extra, vector=vector, route=route)])

    def _rejected(self, type: str, scope: str, checked: dict[str, Any], entities: list[dict[str, Any]],
                  vector: list[float] | None) -> Row | None:
        """AD-030: a rejected version of the same comparable subjects with the same text or a similarity at or above
        `reconcile.duplicate`, or None."""
        m, ctx = self.memory, self.ctx
        new = reconcile.New(type, checked["content"], checked["payload"], entities, ctx.run_id)
        owner = ctx.user_id if scope == "user" else None
        for r in m.store.rejected(ctx.workspace_id, type, scope, owner, vector):
            if reconcile.comparable(new, r, m._isolated()) and (
                    reconcile.same_text(r["content"], new.content)
                    or (r["similarity"] is not None and r["similarity"] >= m.settings.reconcile.duplicate)):
                return r
        return None

    def _correct(self, spec: schema.TypeSpec, memory_id: Any, checked: dict[str, Any], entities: list[dict[str, Any]],
                 evidence: list[dict[str, Any]], route: str) -> WriteResult:
        """F7 door 4: the caller's own pending candidate gets version n+1; n is archived."""
        m, ctx = self.memory, self.ctx
        rows = m.store.versions(_memory_id(memory_id), ctx.workspace_id, ctx.user_id)
        if not rows or rows[-1]["created_by"] != ctx.user_id:
            raise NotFound(NOT_FOUND)
        last = rows[-1]
        if last["status"] != "candidate":
            raise ValidationError("only a pending candidate can be corrected")
        if last["type"] != spec.name:
            raise ValidationError(f"memory {memory_id} is a {last['type']}, not a {spec.name}")
        status = "active" if route == "approved" else "candidate"
        row = successor(last, last["version"] + 1, status=status, content=checked["content"],
                        payload=checked["payload"], embedding=m._embed(checked["content"]),
                        entities=entities or last["entities"],
                        evidence=reconcile.merge_evidence(last["evidence"], evidence), run_id=ctx.run_id,
                        agent_id=ctx.agent_id, reviewed_by=ctx.user_id if status == "active" else None)
        active = [r["row_id"] for r in rows if r["status"] == "active"] if status == "active" else []
        m.store.write(row, archive=[last["row_id"], *active])
        return WriteResult(events=[_event(row, "UPDATE")])

    # --- review (F6) -----------------------------------------------------------------------------------------

    def _sees(self, row: Mapping[str, Any]) -> bool:
        """Workspace rows and the caller's own; an approver also sees user rows of types that require review."""
        m = self.memory
        return (row["scope"] == "workspace" or row["user_id"] == self.ctx.user_id
                or (m.settings.roles.approve in self.ctx.roles and m._requires_review(row)))

    def _may_review(self, row: Mapping[str, Any]) -> bool:
        """AD-027: the approver for workspace rows and user rows whose type requires review; else the owner."""
        if row["scope"] == "workspace" or self.memory._requires_review(row):
            return self.memory.settings.roles.approve in self.ctx.roles
        return row["user_id"] == self.ctx.user_id

    def queue(self) -> list[Record]:
        """The pending versions (candidates and flags) this caller may review, oldest first."""
        return [Record.of(r) for r in self.memory.store.pending(self.ctx.workspace_id)
                if self._sees(r) and self._may_review(r)]

    def _pending(self, id: Any) -> tuple[Row, list[Row]]:
        """The memory's pending version and all its versions; NotFound if the caller cannot see it or nothing waits,
        Forbidden if they see it but may not review it."""
        rows = self.memory.store.versions(_memory_id(id), self.ctx.workspace_id, None)
        if not rows or not self._sees(rows[-1]):
            raise NotFound(NOT_FOUND)
        pending = next((r for r in reversed(rows) if r["status"] in ("candidate", "flag")), None)
        if pending is None:
            raise NotFound(NOTHING_PENDING)
        if not self._may_review(pending):
            raise Forbidden(f"reviewing this memory needs the {self.memory.settings.roles.approve!r} role")
        return pending, rows

    def approve(self, id: Any, fields: Any = None) -> Record:
        """Make the pending version the one in force (or archive the memory, for an archive proposal). With `fields`,
        edit it first: merged, checked and re-embedded like any write; the proposed text stays in `history`."""
        m, ctx = self.memory, self.ctx
        pending, rows = self._pending(id)
        if pending["status"] == "flag":
            raise ValidationError("a flag is not a memory: reject it to dismiss it")
        active = [r["row_id"] for r in rows if r["status"] == "active"]
        if pending["payload"].get("_action") == ARCHIVE:
            if fields is not None:
                raise ValidationError("an archive proposal takes no fields: approve or reject it")
            return self._settle(pending, "archived", active)
        if fields is None:
            return self._settle(pending, "active", active)
        fields = _fields(fields, "approve")
        spec = m._type(pending["type"])
        _same_key(spec, pending["payload"], fields, "approve", "reject it and add a new memory instead")
        checked = schema.check(spec, {**pending["payload"], **fields})
        row = successor(pending, max(r["version"] for r in rows) + 1, status="active", content=checked["content"],
                        payload=checked["payload"], embedding=m._embed(checked["content"]), run_id=ctx.run_id,
                        agent_id=ctx.agent_id, created_by=f"reviewer:{ctx.user_id}", reviewed_by=ctx.user_id)
        try:
            m.store.write(row, archive=[pending["row_id"], *active])
        except psycopg.errors.UniqueViolation:
            raise NotFound(NOTHING_PENDING) from None
        stored = m.store.versions(_memory_id(row["memory_id"]), ctx.workspace_id, None)
        return Record.of(next(r for r in stored if r["version"] == row["version"]))

    def _settle(self, pending: Row, status: str, archive: list[Any]) -> Record:
        done = self.memory.store.settle(pending["row_id"], status, self.ctx.user_id, archive)
        if done is None:  # another reviewer settled it first
            raise NotFound(NOTHING_PENDING)
        return Record.of(done)

    def reject(self, id: Any) -> Record:
        """The pending version becomes `rejected` (still findable, F6 door 4); a flag is dismissed (`archived`). An
        active version below it stays in force."""
        pending, _ = self._pending(id)
        return self._settle(pending, "archived" if pending["status"] == "flag" else "rejected", [])

    def promote(self, id: Any) -> WriteResult:
        """Share the caller's active user memory with the workspace: written again as a workspace memory, reconciled
        and routed like any add; the user memory stays as it is."""
        m = self.memory
        mid = _memory_id(id)
        row = m.store.active(mid, self.ctx.workspace_id, self.ctx.user_id)
        if row is None or row["scope"] != "user":
            raise NotFound(NOT_FOUND)
        spec = m._type(row["type"])
        scope = m._scope(spec, "workspace")
        evidence = reconcile.merge_evidence(row["evidence"], [{"kind": "memory", "id": str(mid)}])
        return WriteResult(events=[self._write(spec, scope, schema.check(spec, row["payload"]), row["entities"],
                                               evidence, row["areas"], row["observed_at"])])

    def delete(self, id: Any, *, hard: bool = False) -> None:
        """Archive the active version (`hard=False`), or erase every version (`hard=True`)."""
        store = self.memory.store
        if not isinstance(hard, bool):
            raise ValidationError(f"hard must be True or False, not {hard!r}")
        mid = _memory_id(id)
        rows = store.versions(mid, self.ctx.workspace_id, self.ctx.user_id)
        if not rows:
            raise NotFound(NOT_FOUND)
        self._may_change(rows[-1], "deleting")
        if hard:
            store.erase(mid)
            return
        active = next((r for r in reversed(rows) if r["status"] == "active"), None)
        if active is None:
            raise NotFound(NOT_FOUND)
        store.archive(active["row_id"])

    def delete_all(self) -> int:
        """Erase every user-scope row of the caller in this workspace; workspace memories stay (AD-014)."""
        return self.memory.store.erase_user(self.ctx.workspace_id, self.ctx.user_id)

    # --- reads ------------------------------------------------------------------------------------------------

    def get(self, id: Any) -> Record:
        """The active version of a memory the caller may see."""
        row = self.memory.store.active(_memory_id(id), self.ctx.workspace_id, self.ctx.user_id)
        if row is None:
            raise NotFound(NOT_FOUND)
        return Record.of(row)

    def history(self, id: Any) -> list[Record]:
        """Every version of a memory the caller may see, oldest first."""
        rows = self.memory.store.versions(_memory_id(id), self.ctx.workspace_id, self.ctx.user_id)
        if not rows:
            raise NotFound(NOT_FOUND)
        return [Record.of(r) for r in rows]

    def search(self, query: Any, *, top_k: Any = 5, types: Any = None, filters: Any = None, widen: Any = False,
               hybrid: Any = None) -> list[Hit]:
        """Active memories the caller may see: vector and keyword legs fused (F3), filtered inside the query;
        `widen=True` adds the subject's broader subjects, then general memories (F4). No embedder: keyword only."""
        m = self.memory
        if not isinstance(query, str) or not query.strip():
            raise ValidationError(f"query must be a non-blank text, not {query!r}")
        if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < 1:
            raise ValidationError(f"top_k must be an int >= 1, not {top_k!r}")
        if hybrid is not None and not isinstance(hybrid, bool):
            raise ValidationError(f"hybrid must be True, False or None, not {hybrid!r}")
        if hybrid is False and m.embedder is None:
            raise ValidationError("hybrid=False searches by vector only, and this Memory has no embedder: "
                                  "leave hybrid unset for a keyword search")
        if not isinstance(widen, bool):
            raise ValidationError(f"widen must be True or False, not {widen!r}")
        parsed = parse(filters, m._declared(), types=types, widen=widen)
        args = {"workspace_id": self.ctx.workspace_id, "user_id": self.ctx.user_id, "vector": m._embed(query),
                "query": query, "top_k": top_k, "hybrid": m.settings.search.hybrid if hybrid is None else hybrid,
                "stopwords": m.settings.search.stopwords, "min_similarity": m.settings.search.min_similarity}
        rows = (search.tiers(m.store, parsed, m._isolated(), **args) if widen
                else search.run(m.store, flt=parsed.tree(), **args))
        return [Hit(**{k: v for k, v in r.items() if k not in ("id", "memory_id", "_score")}, id=str(r["memory_id"]))
                for r in rows]

    def get_all(self, *, status: Any = "active", types: Any = None, filters: Any = None) -> list[Record]:
        """Every visible memory whose current version (its active one, else its newest) has `status` (None: any),
        newest first. No embedding, no model call."""
        if status is not None and status not in STATUSES:
            raise ValidationError(f"status must be one of {', '.join(STATUSES)} or None, not {status!r}")
        tree = parse(filters, self.memory._declared(), types=types).tree()
        rows = self.memory.store.current(self.ctx.workspace_id, self.ctx.user_id, tree)
        return [Record.of(r) for r in rows if status is None or r["status"] == status]

    # --- pages (F11, F12) -------------------------------------------------------------------------------------

    def render(self, path: Any, *, personal: Any = False) -> Page:
        """A page rebuilt from the database: `README.md`, `general.md` or `<entity type>/<id>.md` of the team folder
        (workspace memories) or, with `personal=True`, of the caller's own memories (AD-033). Nothing is stored."""
        m = self.memory
        if not isinstance(path, str):
            raise ValidationError(f"path must be a text such as 'machine/P-101.md', not {path!r}")
        if not isinstance(personal, bool):
            raise ValidationError(f"personal must be True or False, not {personal!r}")
        where = pages.parse_path(path, m._isolated())
        folder = pages.Folder("user" if personal else "workspace", self.ctx.workspace_id, self.ctx.user_id)
        rows = m.store.folder_rows(folder.workspace_id, folder.scope, self.ctx.user_id)
        return pages.build_page(m.project, folder, where, rows, datetime.now(UTC))

    def write_page(self, path: Any, text: Any, *, personal: Any = False, edit: Any = False,
                   messages: Any = None) -> list[PageChange]:
        """A page an agent wrote back, turned into changes by `#<id>` (F12): one `PageChange` per changed line, all
        written in one transaction. A new or edited line needs the user's own words in `messages` (one `check_line`
        call each), else it is kept as a flag. Saved or pending follows the review rule (F6). A whole-page write
        (`edit=False`) whose stamp is not the current page's raises `ValidationError`, nothing written."""
        return pages.write_page(self, path, text, personal=personal, edit=edit, messages=messages)
