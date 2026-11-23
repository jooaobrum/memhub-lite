"""`Memory`: memhub on the app's own Postgres connection and models.

    mem = Memory(db=pool, llm=chat_model, embedder=embeddings)   # creates its tables IF NOT EXISTS
    m = mem.scope(workspace_id="plant-a", user_id="tech-42", run_id=ticket_id)
    res = m.add("Pump P-101 runs at 7 mm/s")                      # WriteResult(events=[...], dropped=[])
    m.get(res.events[0].id); m.history(res.events[0].id)
    m.search("E47", filters={"entities": [{"type": "machine", "id": "P-101"}]}, widen=True)
    m.add(chat_messages, infer=True, entities=[{"type": "machine", "id": "P-101"}])

Every call carries `workspace_id`, `user_id` and `run_id` (bound once by `scope()`), checked before any database or
model call. memhub borrows `db` and never closes it. No result carries an embedding.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import psycopg
from pydantic import BaseModel, Field

from memhub_lite import extract, reconcile, schema, search
from memhub_lite.config import Project, Settings, load
from memhub_lite.errors import ConfigError, Forbidden, MemhubError, NotFound, SchemaError, ValidationError
from memhub_lite.filters import Declared, parse
from memhub_lite.store import Store

__all__ = ["ConfigError", "Dropped", "Event", "Forbidden", "Hit", "MemhubError", "Memory", "NotFound", "Record",
           "SchemaError", "ScopedMemory", "ValidationError", "WriteResult"]

TEXT_TYPE = "fact"  # a plain-text add (AD-004)
NOT_FOUND = "no such memory"
STATUSES = ("active", "candidate", "archived", "rejected")


# --- results (plan doors 2 and 5) --------------------------------------------------------------------------------


class Event(BaseModel):
    """One memory a write touched. `id` is the stable memory id apps store and pass back."""

    id: str
    version: int
    event: Literal["ADD", "UPDATE", "MERGE", "PENDING", "CONFLICT"]
    status: Literal["active", "candidate", "archived", "rejected"]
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
    status: Literal["active", "candidate", "archived", "rejected"]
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
    observed_at: datetime
    created_at: datetime

    @classmethod
    def of(cls, row: Mapping[str, Any]) -> Record:
        return cls(**{**{k: v for k, v in row.items() if k not in ("id", "memory_id")}, "id": str(row["memory_id"])})


class Hit(Record):
    """A search hit (F3 door 2, F4 door 4): the record, its similarity (1 - cosine distance), which leg found it, and
    its tier when `widen=True`."""

    similarity: float
    matched_by: Literal["vector", "keyword", "both"]
    tier: Literal["subject", "broader", "general"] | None = None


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


class Memory:
    """memhub for one app. See the module docstring."""

    def __init__(self, db: Any, llm: Any, embedder: Any, judge: Any = None,
                 config: str | Path | Mapping[str, Any] | None = None) -> None:
        _check_db(db)
        _check_model("llm", llm, "with_structured_output")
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

    # --- writes ---------------------------------------------------------------------------------------------

    def add(self, data: Any, *, type: str | None = None, scope: str | None = None, entities: Any = None,
            evidence: Any = None, infer: bool = False, workspace_id: Any = None, user_id: Any = None,
            run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> WriteResult:
        """A memory from fields of a memory.md type (a text is `{"content": text}`, type `fact`), with no chat model
        call; or, with `infer=True`, the memories a conversation holds (F5). `scope=None` is the type's only scope,
        else user (AD-006). Every write is reconciled against what is stored (F4)."""
        return self._add(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), data, type, scope,
                         entities, evidence, infer)

    def check_fields(self, type: str, fields: dict[str, Any]) -> dict[str, Any]:
        """`{"content", "payload"}` that `add` would store for these fields, or the `ValidationError` it would raise.
        Saves nothing: no SQL, no model call, no ids needed."""
        return schema.check(self._type(type), fields)

    def _type(self, name: Any) -> schema.TypeSpec:
        spec = self.project.types.get(name) if isinstance(name, str) else None
        if spec is None:
            raise ValidationError(f"unknown type {name!r}: {self.project.path.name} declares "
                                  f"{', '.join(sorted(self.project.types))}")
        return spec

    def _isolated(self) -> list[str]:
        return [n for n, mode in self.project.entities.items() if mode["isolate"]]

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
        return out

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

    def _embed(self, content: str) -> list[float]:
        vector = list(self.embedder.embed_query(content))
        if len(vector) != self.settings.embedding_dim:
            raise ConfigError(f"the embedder returned {len(vector)} dimensions but embedding_dim is "
                              f"{self.settings.embedding_dim}")
        return vector

    def _add(self, ctx: CallContext, data: Any, type: str | None, scope: str | None, entities: Any = None,
             evidence: Any = None, infer: bool = False) -> WriteResult:
        if not isinstance(infer, bool):
            raise ValidationError(f"infer must be True or False, not {infer!r}")
        bound = self._entities(entities)
        extra = self._evidence(evidence)
        if infer:
            return self._learn(ctx, extract.messages(data), bound, extra)
        if isinstance(data, str):
            data = {"content": data}
        elif not isinstance(data, dict):
            raise ValidationError(f"add takes a text or a fields mapping, not {data.__class__.__name__}")
        spec = self._type(TEXT_TYPE if type is None else type)
        scope = self._scope(spec, scope)
        checked = schema.check(spec, data)
        return WriteResult(events=[self._write(ctx, spec, scope, checked, bound, extra)])

    def _write(self, ctx: CallContext, spec: schema.TypeSpec, scope: str, checked: dict[str, Any],
               entities: list[dict[str, Any]], evidence: list[dict[str, Any]], areas: list[str] | None = None,
               observed_at: datetime | None = None) -> Event:
        """Embed once, reconcile against the peers (F4), write the version the decision asks for."""
        content, payload = checked["content"], checked["payload"]
        vector = self._embed(content)
        peers = self.store.peers(ctx.workspace_id, spec.name, scope, ctx.user_id if scope == "user" else None, vector)
        new = reconcile.New(spec.name, content, payload, entities, ctx.run_id, keyed=spec.keyed)
        d = reconcile.decide(new, peers, isolated=self._isolated(), duplicate=self.settings.reconcile.duplicate,
                             judge_band=self.settings.reconcile.judge_band, judge=self.judge)
        base = {"type": spec.name, "scope": scope, "workspace_id": ctx.workspace_id, "user_id": ctx.user_id,
                    "run_id": ctx.run_id, "agent_id": ctx.agent_id, "created_by": ctx.user_id}
        if d.action == "add":
            status = "active" if scope == "user" else "candidate"
            row = dict(base, memory_id=str(uuid.uuid4()), version=1, status=status, content=content, payload=payload,
                       embedding=vector, entities=d.entities, areas=areas or [], evidence=evidence,
                       observed_at=observed_at)
            self.store.write(row)
            return Event(id=row["memory_id"], version=1, event="ADD" if status == "active" else "PENDING",
                         status=status, type=spec.name, scope=scope, content=content)
        t = d.target
        assert t is not None
        keep = {k: t[k] for k in ("memory_id", "type", "scope", "workspace_id", "user_id", "areas", "observed_at")}
        evidence_all = reconcile.merge_evidence(t["evidence"], evidence)
        if d.action == "merge":  # evidence (and same-run subjects) only: content, status, author unchanged (AD-017)
            row = dict(t, **keep, version=t["version"] + 1, entities=d.entities, evidence=evidence_all)
            self.store.write(row, archive=t["row_id"])
            return Event(id=str(t["memory_id"]), version=row["version"], event="MERGE", status=t["status"],
                         type=spec.name, scope=scope, content=t["content"])
        status = "active" if d.action == "update" and scope == "user" else "candidate"
        row = dict(base, **keep, version=t["version"] + 1, status=status, content=content, payload=payload,
                   embedding=vector, entities=d.entities, evidence=evidence_all)
        replaces = d.action == "update" and not (t["status"] == "active" and status == "candidate")
        self.store.write(row, archive=t["row_id"] if replaces else None)  # AD-018, AD-019
        return Event(id=str(t["memory_id"]), version=row["version"], event=d.action.upper(), status=status,
                     type=spec.name, scope=scope, content=content)

    def _learn(self, ctx: CallContext, msgs: list[extract.Message], bound: list[dict[str, Any]],
               evidence: list[dict[str, Any]]) -> WriteResult:
        """F5: one extraction call per slice, ground, then reconcile and write each kept candidate."""
        result = WriteResult(events=[])
        for part in extract.slices(msgs, self.settings.extraction.segment_max_user_turns):
            candidates = extract.extract(self.llm, extract.prompt(self.project, part))
            if candidates is None:
                result.dropped.append(Dropped(content=None, reason="bad_output: the model's answer could not be read "
                                                                   "twice; nothing was kept from this slice"))
                continue
            for c in candidates:
                kept = extract.ground(c, part, self.project, bound)
                if isinstance(kept, str):
                    result.dropped.append(Dropped(content=json.dumps({"type": c.type, "fields": c.fields},
                                                                     default=str), reason=kept))
                    continue
                quotes = [{"kind": "message", "id": q.message_id, "quote": q.quote} for q in kept.quotes]
                result.events.append(self._write(ctx, kept.spec, self._scope(kept.spec, None), kept.checked,
                                                 kept.entities, [*quotes, *evidence], kept.areas, kept.observed_at))
        return result

    def update(self, id: Any, fields: Any, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
               agent_id: Any = None, roles: Any = ()) -> WriteResult:
        """A new active version: `fields` merged over the active version's payload, checked, re-embedded (AD-015).
        A workspace memory needs the approver role (AD-011)."""
        return self._update(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), id, fields)

    def _update(self, ctx: CallContext, id: Any, fields: Any) -> WriteResult:
        mid = _memory_id(id)
        if isinstance(fields, str):
            fields = {"content": fields}
        elif not isinstance(fields, dict):
            raise ValidationError(f"update takes a text or a fields mapping, not {fields.__class__.__name__}")
        for attempt in range(2):
            rows = self.store.versions(mid, ctx.workspace_id, ctx.user_id)
            active = next((r for r in reversed(rows) if r["status"] == "active"), None)
            if active is None:
                raise NotFound(NOT_FOUND)
            self._may_change(ctx, active, "updating")
            spec = self._type(active["type"])
            if spec.keyed and "key" in fields and not (
                    isinstance(fields["key"], str)
                    and fields["key"].strip().casefold() == str(active["payload"].get("key", "")).casefold()):
                raise ValidationError(f"{spec.name}: key cannot change on update ({active['payload'].get('key')!r} "
                                      f"-> {fields['key']!r}): add a new memory instead")
            checked = schema.check(spec, {**active["payload"], **fields})
            vector = self._embed(checked["content"])
            version = max(r["version"] for r in rows) + 1
            row = {"memory_id": str(mid), "version": version, "type": active["type"], "scope": active["scope"],
                       "workspace_id": active["workspace_id"], "user_id": active["user_id"], "status": "active",
                       "content": checked["content"], "payload": checked["payload"], "embedding": vector,
                       "entities": active["entities"], "areas": active["areas"], "evidence": active["evidence"],
                       "observed_at": active["observed_at"], "run_id": ctx.run_id, "agent_id": ctx.agent_id,
                       "created_by": f"user:{ctx.user_id}"}  # a person's edit (AD-020)
            try:
                self.store.write(row, archive=active["row_id"])
            except psycopg.errors.UniqueViolation:
                if attempt:
                    raise
                continue  # another update took this version: read again and merge over it
            return WriteResult(events=[Event(id=str(mid), version=version, event="UPDATE", status="active",
                                             type=active["type"], scope=active["scope"], content=checked["content"])])
        raise AssertionError("unreachable")

    def _may_change(self, ctx: CallContext, row: Mapping[str, Any], doing: str) -> None:
        role = self.settings.roles.approve
        if row["scope"] == "workspace" and role not in ctx.roles:
            raise Forbidden(f"{doing} a workspace memory needs the {role!r} role")

    def delete(self, id: Any, *, hard: bool = False, workspace_id: Any = None, user_id: Any = None,
               run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> None:
        """Archive the active version (`hard=False`), or erase every version (`hard=True`)."""
        self._delete(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), id, hard)

    def _delete(self, ctx: CallContext, id: Any, hard: bool) -> None:
        if not isinstance(hard, bool):
            raise ValidationError(f"hard must be True or False, not {hard!r}")
        mid = _memory_id(id)
        rows = self.store.versions(mid, ctx.workspace_id, ctx.user_id)
        if not rows:
            raise NotFound(NOT_FOUND)
        self._may_change(ctx, rows[-1], "deleting")
        if hard:
            self.store.erase(mid)
            return
        active = next((r for r in reversed(rows) if r["status"] == "active"), None)
        if active is None:
            raise NotFound(NOT_FOUND)
        self.store.archive(active["row_id"])

    def delete_all(self, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None, agent_id: Any = None,
                   roles: Any = ()) -> int:
        """Erase every user-scope row of the caller in this workspace; workspace memories stay (AD-014)."""
        ctx = CallContext.of(workspace_id, user_id, run_id, agent_id, roles)
        return self.store.erase_user(ctx.workspace_id, ctx.user_id)

    # --- reads ------------------------------------------------------------------------------------------------

    def get(self, id: Any, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
            agent_id: Any = None, roles: Any = ()) -> Record:
        """The active version of a memory the caller may see."""
        return self._get(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), id)

    def _get(self, ctx: CallContext, id: Any) -> Record:
        row = self.store.active(_memory_id(id), ctx.workspace_id, ctx.user_id)
        if row is None:
            raise NotFound(NOT_FOUND)
        return Record.of(row)

    def history(self, id: Any, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
                agent_id: Any = None, roles: Any = ()) -> list[Record]:
        """Every version of a memory the caller may see, oldest first."""
        return self._history(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), id)

    def _history(self, ctx: CallContext, id: Any) -> list[Record]:
        rows = self.store.versions(_memory_id(id), ctx.workspace_id, ctx.user_id)
        if not rows:
            raise NotFound(NOT_FOUND)
        return [Record.of(r) for r in rows]

    def _declared(self) -> Declared:
        return Declared(tuple(sorted(self.project.types)), tuple(sorted(self.project.areas)),
                        tuple(sorted(self.project.entities)))

    def search(self, query: Any, *, top_k: Any = 5, types: Any = None, filters: Any = None, widen: Any = False,
               hybrid: Any = None, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
               agent_id: Any = None, roles: Any = ()) -> list[Hit]:
        """Active memories the caller may see: vector and keyword legs fused (F3), filtered inside the query;
        `widen=True` adds the subject's broader subjects, then general memories (F4)."""
        return self._search(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), query, top_k, types,
                            filters, widen, hybrid)

    def _search(self, ctx: CallContext, query: Any, top_k: Any, types: Any, filters: Any, widen: Any,
                hybrid: Any) -> list[Hit]:
        if not isinstance(query, str) or not query.strip():
            raise ValidationError(f"query must be a non-blank text, not {query!r}")
        if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < 1:
            raise ValidationError(f"top_k must be an int >= 1, not {top_k!r}")
        if hybrid is not None and not isinstance(hybrid, bool):
            raise ValidationError(f"hybrid must be True, False or None, not {hybrid!r}")
        if not isinstance(widen, bool):
            raise ValidationError(f"widen must be True or False, not {widen!r}")
        parsed = parse(filters, self._declared(), types=types, widen=widen)
        vector = self._embed(query)
        args = {"workspace_id": ctx.workspace_id, "user_id": ctx.user_id, "vector": vector, "query": query,
                "top_k": top_k, "hybrid": self.settings.search.hybrid if hybrid is None else hybrid,
                "stopwords": self.settings.search.stopwords, "min_similarity": self.settings.search.min_similarity}
        if widen:
            rows = search.tiers(self.store, parsed, self._isolated(), **args)
        else:
            rows = search.run(self.store, flt=parsed.tree(), **args)
        return [Hit(**{k: v for k, v in r.items() if k not in ("id", "memory_id", "_score")}, id=str(r["memory_id"]))
                for r in rows]

    def get_all(self, *, status: Any = "active", types: Any = None, filters: Any = None, workspace_id: Any = None,
                user_id: Any = None, run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> list[Record]:
        """Every visible memory whose current version (its active one, else its newest) has `status` (None: any),
        newest first. No embedding, no model call."""
        return self._get_all(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), status, types, filters)

    def _get_all(self, ctx: CallContext, status: Any, types: Any, filters: Any) -> list[Record]:
        if status is not None and status not in STATUSES:
            raise ValidationError(f"status must be one of {', '.join(STATUSES)} or None, not {status!r}")
        tree = parse(filters, self._declared(), types=types).tree()
        rows = self.store.current(ctx.workspace_id, ctx.user_id, tree)
        return [Record.of(r) for r in rows if status is None or r["status"] == status]


class ScopedMemory:
    """`Memory` with `workspace_id`, `user_id`, `run_id` (and `agent_id`, `roles`) bound."""

    def __init__(self, memory: Memory, ctx: CallContext):
        self.memory = memory
        self.ctx = ctx

    def add(self, data: Any, *, type: str | None = None, scope: str | None = None, entities: Any = None,
            evidence: Any = None, infer: bool = False) -> WriteResult:
        return self.memory._add(self.ctx, data, type, scope, entities, evidence, infer)

    def check_fields(self, type: str, fields: dict[str, Any]) -> dict[str, Any]:
        return self.memory.check_fields(type, fields)

    def get(self, id: Any) -> Record:
        return self.memory._get(self.ctx, id)

    def history(self, id: Any) -> list[Record]:
        return self.memory._history(self.ctx, id)

    def search(self, query: Any, *, top_k: Any = 5, types: Any = None, filters: Any = None, widen: Any = False,
               hybrid: Any = None) -> list[Hit]:
        return self.memory._search(self.ctx, query, top_k, types, filters, widen, hybrid)

    def get_all(self, *, status: Any = "active", types: Any = None, filters: Any = None) -> list[Record]:
        return self.memory._get_all(self.ctx, status, types, filters)

    def update(self, id: Any, fields: Any) -> WriteResult:
        return self.memory._update(self.ctx, id, fields)

    def delete(self, id: Any, *, hard: bool = False) -> None:
        self.memory._delete(self.ctx, id, hard)

    def delete_all(self) -> int:
        return self.memory.store.erase_user(self.ctx.workspace_id, self.ctx.user_id)
