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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import psycopg
from pydantic import BaseModel, Field

from memhub_lite import extract, pages, reconcile, schema, search
from memhub_lite.config import Project, Settings, load
from memhub_lite.errors import ConfigError, Forbidden, MemhubError, NotFound, SchemaError, ValidationError
from memhub_lite.filters import Declared, parse
from memhub_lite.pages import Page, PageChange
from memhub_lite.store import Store

__all__ = ["ConfigError", "Dropped", "Event", "Forbidden", "Hit", "MemhubError", "Memory", "NotFound", "Page",
           "PageChange", "Record", "SchemaError", "ScopedMemory", "ValidationError", "WriteResult"]

TEXT_TYPE = "fact"  # a plain-text add (AD-004)
NOT_FOUND = "no such memory"
STATUSES = ("active", "candidate", "archived", "rejected", "flag")
Status = Literal["active", "candidate", "archived", "rejected", "flag"]
AUTO = "auto"  # `reviewed_by` of a version the review rule let in without a person (L11)
ARCHIVE = "archive"  # `payload["_action"]` of an archive proposal (F6 door 5)
PAGE_AGENT = "deepagents"  # `agent_id` of a page write when the caller names none (F12)
FLAGGED = ("ungrounded", "assistant_only", "guess")  # check_line reasons that keep the line as a flag (F12, F9)
UNOWNED = "dream"  # the dream's proposals have no owner until a reviewer approves them (F4)
INFERRED = "inferred"  # evidence `assertion` of a guessed statement: personal only, never promoted (F9)


def needs_review(type_review: bool | None, scope: str, project_review: str) -> bool:
    """F6 door 1: the type's `review` wins; else the project's (none, workspace scope only, all)."""
    if type_review is not None:
        return type_review
    return project_review == "all" or (project_review == "workspace" and scope == "workspace")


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
    owner: str | None = None  # F4: who owns the memory (`@user_id` on team pages)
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
            evidence: Any = None, infer: bool = False, thread_id: Any = None, workspace_id: Any = None,
            user_id: Any = None, run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> WriteResult:
        """A memory from fields of a memory.md type (a text is `{"content": text}`, type `fact`), with no chat model
        call; or, with `infer=True`, the memories a conversation holds (F5). `scope=None` is the type's only scope,
        else user (AD-006). Every write is reconciled against what is stored (F4). A thread (`thread_id`, default
        `run_id`) is extracted once: messages already extracted are skipped (F8)."""
        return self._add(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), data, type, scope,
                         entities, evidence, infer, thread_id)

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

    def _embed(self, content: str) -> list[float]:
        vector = list(self.embedder.embed_query(content))
        if len(vector) != self.settings.embedding_dim:
            raise ConfigError(f"the embedder returned {len(vector)} dimensions but embedding_dim is "
                              f"{self.settings.embedding_dim}")
        return vector

    def _add(self, ctx: CallContext, data: Any, type: str | None, scope: str | None, entities: Any = None,
             evidence: Any = None, infer: bool = False, thread_id: Any = None) -> WriteResult:
        if not isinstance(infer, bool):
            raise ValidationError(f"infer must be True or False, not {infer!r}")
        if thread_id is not None and not (infer and isinstance(thread_id, str) and thread_id.strip()):
            raise ValidationError(f"thread_id must be a non-blank text, given with infer=True, not {thread_id!r}")
        bound = self._entities(entities)
        extra = self._evidence(evidence)
        if infer:
            return self._learn(ctx, extract.messages(data), bound, extra, thread_id or ctx.run_id)
        if isinstance(data, str):
            data = {"content": data}
        elif not isinstance(data, dict):
            raise ValidationError(f"add takes a text or a fields mapping, not {data.__class__.__name__}")
        spec = self._type(TEXT_TYPE if type is None else type)
        scope = self._scope(spec, scope)
        checked = schema.check(spec, data)
        return _result(self._write(ctx, spec, scope, checked, bound, extra))

    def _write(self, ctx: CallContext, spec: schema.TypeSpec, scope: str, checked: dict[str, Any],
               entities: list[dict[str, Any]], evidence: list[dict[str, Any]], areas: list[str] | None = None,
               observed_at: datetime | None = None, vector: list[float] | None = None,
               route: Literal["rule", "candidate", "approved"] = "rule") -> Event | Dropped:
        """Embed once, reconcile against the peers (F4), write the version the decision asks for, routed by the review
        rule (F6) or, for `propose` (F7), always waiting or approved by the caller. Reading the peers and writing run
        under one lock per slot, so two writers of one fact reconcile in turn (F4). A value observed before the one in
        force is dropped as `stale` (F1)."""
        content = checked["content"]
        vector = self._embed(content) if vector is None else vector
        owner = ctx.user_id if scope == "user" else None
        with self.store.tx():
            self.store.lock(ctx.workspace_id, spec.name, scope, owner)
            return self._reconciled(ctx, spec, scope, checked, entities, evidence, areas, observed_at, vector, route)

    def _reconciled(self, ctx: CallContext, spec: schema.TypeSpec, scope: str, checked: dict[str, Any],
                    entities: list[dict[str, Any]], evidence: list[dict[str, Any]], areas: list[str] | None,
                    observed_at: datetime | None, vector: list[float],
                    route: Literal["rule", "candidate", "approved"]) -> Event | Dropped:
        content, payload = checked["content"], checked["payload"]
        peers = self.store.peers(ctx.workspace_id, spec.name, scope, ctx.user_id if scope == "user" else None, vector)
        new = reconcile.New(spec.name, content, payload, entities, ctx.run_id, keyed=spec.keyed,
                            observed_at=observed_at)
        d = reconcile.decide(new, peers, isolated=self._isolated(), duplicate=self.settings.reconcile.duplicate,
                             judge_band=self.settings.reconcile.judge_band, judge=self.judge)
        base = {"type": spec.name, "scope": scope, "workspace_id": ctx.workspace_id, "user_id": ctx.user_id,
                    "run_id": ctx.run_id, "agent_id": ctx.agent_id, "created_by": ctx.user_id}
        rule = needs_review(spec.review, scope, self.settings.review) if route == "rule" else route == "candidate"
        waits = d.action == "conflict" or rule  # L11: a conflict always waits
        status = "candidate" if waits else "active"
        base["reviewed_by"] = None if waits else AUTO if route == "rule" else ctx.user_id
        if d.action == "add":
            row = dict(base, memory_id=str(uuid.uuid4()), version=1, status=status, content=content, payload=payload,
                       embedding=vector, entities=d.entities, areas=areas or [], evidence=evidence,
                       observed_at=observed_at)
            self.store.write(row)
            return Event(id=row["memory_id"], version=1, event="ADD" if status == "active" else "PENDING",
                         status=status, type=spec.name, scope=scope, content=content)
        t = d.target
        assert t is not None
        if d.action == "stale":
            return Dropped(content=content, reason=f"stale: #{str(t['memory_id'])[:8]} holds {t['content']!r}, observed "
                                                   f"{t['observed_at']:%Y-%m-%d}, after this ({observed_at:%Y-%m-%d})")
        keep = {k: t[k] for k in ("memory_id", "type", "scope", "workspace_id", "user_id", "areas", "observed_at")}
        keep["owner"] = t.get("owner") or t["user_id"]
        evidence_all = reconcile.merge_evidence(t["evidence"], evidence)
        if d.action == "merge":  # evidence (and same-run subjects) only: content, status, author unchanged (AD-017)
            row = dict(t, **keep, version=t["last_version"] + 1, entities=d.entities, evidence=evidence_all)
            self.store.write(row, archive=t["row_id"])
            return Event(id=str(t["memory_id"]), version=row["version"], event="MERGE", status=t["status"],
                         type=spec.name, scope=scope, content=t["content"])
        row = dict(base, **keep, version=t["last_version"] + 1, status=status, content=content, payload=payload,
                   embedding=vector, entities=d.entities, evidence=evidence_all)
        replaces = d.action == "update" and not (t["status"] == "active" and waits)
        self.store.write(row, archive=t["row_id"] if replaces else None)  # AD-018, AD-019
        return Event(id=str(t["memory_id"]), version=row["version"], event=d.action.upper(), status=status,
                     type=spec.name, scope=scope, content=content)

    def _learn(self, ctx: CallContext, msgs: list[extract.Message], bound: list[dict[str, Any]],
               evidence: list[dict[str, Any]], thread: str) -> WriteResult:
        """F5: one extraction call per slice, ground, then reconcile and write each kept candidate. F8: only the
        messages after the thread's watermark, which then moves to the last message (not if a write raised)."""
        result = WriteResult(events=[])
        mark = self.store.watermark(ctx.workspace_id, thread)
        new = extract.unseen(msgs, *mark) if mark else msgs
        if not new:
            return result
        first = len(msgs) - len(new)  # position of the slice's first message in the call
        for part in extract.slices(new, self.settings.extraction.segment_max_user_turns):
            first += len(part)
            candidates = extract.extract(self.llm, extract.prompt(self.project, part))
            if candidates is None:
                result.dropped.append(Dropped(content=None, reason="bad_output: the model's answer could not be read "
                                                                   "twice; nothing was kept from messages "
                                                                   f"{first - len(part)}-{first - 1}"))
                continue
            for c in candidates:
                kept = extract.ground(c, part, self.project, bound)
                if isinstance(kept, str):
                    result.dropped.append(Dropped(content=json.dumps({"type": c.type, "fields": c.fields},
                                                                     default=str), reason=kept))
                    continue
                ttl = kept.spec.ttl
                if ttl and kept.observed_at and datetime.now(UTC) - kept.observed_at > ttl:  # F14: a backfill
                    result.dropped.append(Dropped(content=kept.checked["content"], reason=f"expired: older than {ttl}"))
                    continue
                scope = self._scope(kept.spec, None)
                if kept.hedged and scope == "workspace":  # F9: a guess is never team memory
                    result.dropped.append(Dropped(content=kept.checked["content"], reason="guess: the user only "
                                                  f"guessed it ({kept.quotes[0].quote!r}); a guess is never team memory"))
                    continue
                role = {m.id: m.role for m in part}  # a page tells the user's words from the assistant's (AD-034)
                quotes = [{"kind": "message", "id": q.message_id, "quote": q.quote, "role": role[q.message_id],
                           **({"assertion": INFERRED} if kept.hedged else {})} for q in kept.quotes]
                out = self._write(ctx, kept.spec, scope, kept.checked, kept.entities, [*quotes, *evidence], kept.areas,
                                  kept.observed_at)
                (result.events if isinstance(out, Event) else result.dropped).append(out)
        self.store.advance(ctx.workspace_id, thread, msgs[-1].id, len(msgs), ctx.run_id,
                           {"messages": len(new), "events": len(result.events), "dropped": len(result.dropped)})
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
            # F6: the owner's edit of a type that requires review is an edit proposal; an approver's edit of a
            # workspace memory is reviewed by them; any other edit is let in by the rule
            proposal = active["scope"] == "user" and spec.review is True
            status = "candidate" if proposal else "active"
            reviewed_by = None if proposal else ctx.user_id if active["scope"] == "workspace" else AUTO
            pending = [r["row_id"] for r in rows if r["status"] == "candidate" and r["version"] > active["version"]]
            row = {"memory_id": str(mid), "version": version, "type": active["type"], "scope": active["scope"],
                       "workspace_id": active["workspace_id"], "user_id": active["user_id"], "status": status,
                       "content": checked["content"], "payload": checked["payload"], "embedding": vector,
                       "entities": active["entities"], "areas": active["areas"], "evidence": active["evidence"],
                       "observed_at": active["observed_at"], "run_id": ctx.run_id, "agent_id": ctx.agent_id,
                       "created_by": f"user:{ctx.user_id}", "reviewed_by": reviewed_by,  # a person's edit (AD-020)
                       "owner": active.get("owner") or active["user_id"]}
            try:
                self.store.write(row, archive=pending if proposal else [active["row_id"], *pending])
            except psycopg.errors.UniqueViolation:
                if attempt:
                    raise
                continue  # another update took this version: read again and merge over it
            return WriteResult(events=[Event(id=str(mid), version=version, event="UPDATE", status=status,
                                             type=active["type"], scope=active["scope"], content=checked["content"])])
        raise AssertionError("unreachable")

    def _may_change(self, ctx: CallContext, row: Mapping[str, Any], doing: str) -> None:
        role = self.settings.roles.approve
        if row["scope"] == "workspace" and role not in ctx.roles:
            raise Forbidden(f"{doing} a workspace memory needs the {role!r} role")

    # --- proposals (F7) ---------------------------------------------------------------------------------------

    def propose(self, type: str, fields: Any, *, scope: str | None = None, entities: Any = None, evidence: Any = None,
                approve: bool = False, memory_id: Any = None, user_requested: bool = False, workspace_id: Any = None,
                user_id: Any = None, run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> WriteResult:
        """A memory that waits for review whatever the rule says, or is active when `approve=True` and the caller may
        approve it. `memory_id` corrects the caller's own pending candidate. A proposal close to one a reviewer
        rejected is refused (a `rejected:` drop) unless `user_requested`."""
        return self._propose(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), type, fields, scope,
                             entities, evidence, approve, memory_id, user_requested)

    def _propose(self, ctx: CallContext, type: str, fields: Any, scope: str | None, entities: Any, evidence: Any,
                 approve: Any, memory_id: Any, user_requested: Any) -> WriteResult:
        for name, value in (("approve", approve), ("user_requested", user_requested)):
            if not isinstance(value, bool):
                raise ValidationError(f"{name} must be True or False, not {value!r}")
        spec = self._type(type)
        scope = self._scope(spec, scope)
        if isinstance(fields, str):
            fields = {"content": fields}
        elif not isinstance(fields, dict):
            raise ValidationError(f"propose takes a text or a fields mapping, not {fields.__class__.__name__}")
        checked = schema.check(spec, fields)
        bound = self._entities(entities)
        extra = self._evidence(evidence)
        if approve and not self._may_review(ctx, {"scope": scope, "type": spec.name, "user_id": ctx.user_id}):
            raise Forbidden(f"approving a {spec.name} needs the {self.settings.roles.approve!r} role")
        route: Literal["candidate", "approved"] = "approved" if approve else "candidate"
        if memory_id is not None:
            return self._correct(ctx, spec, memory_id, checked, bound, extra, route)
        vector = self._embed(checked["content"])
        if not user_requested:
            r = self._rejected(ctx, spec.name, scope, checked, bound, vector)
            if r is not None:
                return WriteResult(events=[], dropped=[Dropped(
                    content=json.dumps(checked["payload"], default=str),
                    reason=f"rejected: a reviewer rejected this before (#{r['memory_id']})")])
        return _result(self._write(ctx, spec, scope, checked, bound, extra, vector=vector, route=route))

    def _rejected(self, ctx: CallContext, type: str, scope: str, checked: dict[str, Any],
                  entities: list[dict[str, Any]], vector: list[float]) -> dict[str, Any] | None:
        """AD-030: a rejected version of the same comparable subjects with the same text or a similarity at or above
        `reconcile.duplicate`, or None."""
        new = reconcile.New(type, checked["content"], checked["payload"], entities, ctx.run_id)
        owner = ctx.user_id if scope == "user" else None
        for r in self.store.rejected(ctx.workspace_id, type, scope, owner, vector):
            if reconcile.comparable(new, r, self._isolated()) and (
                    reconcile.same_text(r["content"], new.content)
                    or r["similarity"] >= self.settings.reconcile.duplicate):
                return r
        return None

    def _correct(self, ctx: CallContext, spec: schema.TypeSpec, memory_id: Any, checked: dict[str, Any],
                 entities: list[dict[str, Any]], evidence: list[dict[str, Any]], route: str) -> WriteResult:
        """F7 door 4: the caller's own pending candidate gets version n+1; n is archived."""
        rows = self.store.versions(_memory_id(memory_id), ctx.workspace_id, ctx.user_id)
        if not rows or rows[-1]["created_by"] != ctx.user_id:
            raise NotFound(NOT_FOUND)
        last = rows[-1]
        if last["status"] != "candidate":
            raise ValidationError("only a pending candidate can be corrected")
        if last["type"] != spec.name:
            raise ValidationError(f"memory {memory_id} is a {last['type']}, not a {spec.name}")
        status = "active" if route == "approved" else "candidate"
        row = dict(last, version=last["version"] + 1, status=status, content=checked["content"],
                   payload=checked["payload"], embedding=self._embed(checked["content"]),
                   entities=entities or last["entities"],
                   evidence=reconcile.merge_evidence(last["evidence"], evidence), run_id=ctx.run_id,
                   agent_id=ctx.agent_id, reviewed_by=ctx.user_id if status == "active" else None)
        archive = [last["row_id"]] + ([r["row_id"] for r in rows if r["status"] == "active"] if status == "active"
                                      else [])
        self.store.write(row, archive=archive)
        return WriteResult(events=[Event(id=str(last["memory_id"]), version=row["version"], event="UPDATE",
                                         status=status, type=spec.name, scope=last["scope"],
                                         content=checked["content"])])

    # --- dream (F14) -----------------------------------------------------------------------------------------

    def report(self, text: Any, *, subjects: Any = None, memory_id: Any = None, suggestion: Any = None,
               scope: str | None = None, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
               agent_id: Any = None, roles: Any = ()) -> Record:
        """An agent says a memory is wrong (`memory_id`) or something is missing: one `flag` row for the dream to
        triage. No model call; the memory it names is not changed."""
        return self._report(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), text, subjects, memory_id,
                            suggestion, scope)

    def _report(self, ctx: CallContext, text: Any, subjects: Any, memory_id: Any, suggestion: Any,
                scope: str | None) -> Record:
        for name, value in (("text", text), ("suggestion", suggestion)):
            if not (isinstance(value, str) and value.strip()) and (name == "text" or value is not None):
                raise ValidationError(f"report {name} must be a non-blank text, not {value!r}")
        entities, evidence = self._entities(subjects), [{"kind": "run", "id": ctx.run_id}]
        payload = {"content": text, "_report": "missing"} | ({"_suggestion": suggestion} if suggestion else {})
        if memory_id is not None:
            if (t := self.store.active(_memory_id(memory_id), ctx.workspace_id, ctx.user_id)) is None:
                raise NotFound(NOT_FOUND)
            type_name, scope, entities = t["type"], t["scope"], reconcile.union(t["entities"], entities)
            evidence, payload["_report"] = [{"kind": "memory", "id": str(t["memory_id"])}, *evidence], "wrong"
        elif (scope := scope or "workspace") not in ("user", "workspace"):
            raise ValidationError(f"scope must be 'user' or 'workspace', not {scope!r}")
        else:
            type_name = next(n for n, t in self.project.types.items() if not t.scopes or scope in t.scopes)
        row = {"memory_id": str(uuid.uuid4()), "version": 1, "type": type_name, "scope": scope, "status": "flag",
               "workspace_id": ctx.workspace_id, "user_id": ctx.user_id, "content": text, "payload": payload,
               "embedding": self._embed(text), "entities": entities, "areas": [], "evidence": evidence,
               "run_id": ctx.run_id, "agent_id": ctx.agent_id, "created_by": ctx.user_id, "reviewed_by": None}
        self.store.write(row)
        return self._get_version(ctx, row)

    def dream(self, workspace_id: Any, *, force: Any = False, tools: Any = None) -> Any:
        """A DreamReport: the workspace tidied when due (`force=True`: now). See `memhub_lite.dream`."""
        from memhub_lite import dream
        return dream.run(self, workspace_id, force, tools)

    def dream_due(self, workspace_id: Any) -> Any:
        """A DreamDue: whether `dream` would run now, and why not. One read, no write."""
        from memhub_lite import dream
        return dream.due(self, dream.workspace(workspace_id))

    # --- review (F6) -----------------------------------------------------------------------------------------

    def _requires_review(self, row: Mapping[str, Any]) -> bool:
        spec = self.project.types.get(row["type"])
        return spec is None or spec.review is True  # a type memory.md no longer declares: the approver decides

    def _sees(self, ctx: CallContext, row: Mapping[str, Any]) -> bool:
        """Workspace rows and the caller's own; an approver also sees user rows of types that require review."""
        return (row["scope"] == "workspace" or row["user_id"] == ctx.user_id
                or (self.settings.roles.approve in ctx.roles and self._requires_review(row)))

    def _may_review(self, ctx: CallContext, row: Mapping[str, Any]) -> bool:
        """AD-027: the approver for workspace rows and user rows whose type requires review; else the owner."""
        if row["scope"] == "workspace" or self._requires_review(row):
            return self.settings.roles.approve in ctx.roles
        return row["user_id"] == ctx.user_id

    def queue(self, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None, agent_id: Any = None,
              roles: Any = ()) -> list[Record]:
        """The pending versions (candidates and flags) this caller may review, oldest first."""
        return self._queue(CallContext.of(workspace_id, user_id, run_id, agent_id, roles))

    def _queue(self, ctx: CallContext) -> list[Record]:
        return [Record.of(r) for r in self.store.pending(ctx.workspace_id)
                if self._sees(ctx, r) and self._may_review(ctx, r)]

    def _pending(self, ctx: CallContext, id: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """The memory's pending version and all its versions; NotFound if the caller cannot see it or nothing waits,
        Forbidden if they see it but may not review it."""
        rows = self.store.versions(_memory_id(id), ctx.workspace_id, None)
        if not rows or not self._sees(ctx, rows[-1]):
            raise NotFound(NOT_FOUND)
        pending = next((r for r in reversed(rows) if r["status"] in ("candidate", "flag")), None)
        if pending is None:
            raise NotFound("nothing is pending review for this memory")
        if not self._may_review(ctx, pending):
            raise Forbidden(f"reviewing this memory needs the {self.settings.roles.approve!r} role")
        return pending, rows

    def approve(self, id: Any, fields: Any = None, *, workspace_id: Any = None, user_id: Any = None,
                run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> Record:
        """Make the pending version the one in force (or archive the memory, for an archive proposal). With `fields`,
        edit it first: merged, checked and re-embedded like any write; the proposed text stays in `history`."""
        return self._approve(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), id, fields)

    def _approve(self, ctx: CallContext, id: Any, fields: Any) -> Record:
        pending, rows = self._pending(ctx, id)
        if pending["status"] == "flag":
            raise ValidationError("a flag is not a memory: reject it to dismiss it")
        active = [r["row_id"] for r in rows if r["status"] == "active"] + self._flags_of(ctx, pending)
        if pending["payload"].get("_action") == ARCHIVE:
            if fields is not None:
                raise ValidationError("an archive proposal takes no fields: approve or reject it")
            return self._settle(pending, "archived", ctx, active)
        if fields is None:
            return self._settle(pending, "active", ctx, active)
        if isinstance(fields, str):
            fields = {"content": fields}
        elif not isinstance(fields, dict):
            raise ValidationError(f"approve takes a text or a fields mapping, not {fields.__class__.__name__}")
        spec = self._type(pending["type"])
        key = pending["payload"].get("key")
        if spec.keyed and "key" in fields and not (
                isinstance(fields["key"], str) and fields["key"].strip().casefold() == str(key).casefold()):
            raise ValidationError(f"{spec.name}: key cannot change on approve ({key!r} -> {fields['key']!r}): "
                                  "reject it and add a new memory instead")
        checked = schema.check(spec, {**pending["payload"], **fields})
        row = dict(pending, version=max(r["version"] for r in rows) + 1, status="active", content=checked["content"],
                   payload=checked["payload"], embedding=self._embed(checked["content"]), run_id=ctx.run_id,
                   agent_id=ctx.agent_id, created_by=f"reviewer:{ctx.user_id}", reviewed_by=ctx.user_id,
                   owner=ctx.user_id if pending.get("owner") in (None, UNOWNED) else pending["owner"])
        try:
            self.store.write(row, archive=[pending["row_id"], *active])
        except psycopg.errors.UniqueViolation:
            raise NotFound("nothing is pending review for this memory") from None
        return self._get_version(ctx, row)

    def _flags_of(self, ctx: CallContext, pending: Mapping[str, Any], note: str | None = None) -> list[Any]:
        """F14: row ids of the open flags a dream fix names; with `note` (a rejected fix) each gets it as `_triage`."""
        out = []
        for e in pending["evidence"]:
            for f in self.store.versions(_memory_id(e["id"]), ctx.workspace_id, None, with_embedding=True) \
                    if e.get("kind") == "flag" else []:
                if f["status"] == "flag" and note:
                    self.store.write(dict(f, version=f["version"] + 1, payload={**f["payload"], "_triage": note}),
                                     archive=f["row_id"])
                elif f["status"] == "flag":
                    out.append(f["row_id"])
        return out

    def _settle(self, pending: dict[str, Any], status: str, ctx: CallContext, archive: list[Any]) -> Record:
        done = self.store.settle(pending["row_id"], status, ctx.user_id, archive)
        if done is None:  # another reviewer settled it first
            raise NotFound("nothing is pending review for this memory")
        return Record.of(done)

    def _get_version(self, ctx: CallContext, row: Mapping[str, Any]) -> Record:
        rows = self.store.versions(_memory_id(row["memory_id"]), ctx.workspace_id, None)
        return Record.of(next(r for r in rows if r["version"] == row["version"]))

    def reject(self, id: Any, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
               agent_id: Any = None, roles: Any = ()) -> Record:
        """The pending version becomes `rejected` (still findable, F6 door 4); a flag is dismissed (`archived`). An
        active version below it stays in force."""
        return self._reject(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), id)

    def _reject(self, ctx: CallContext, id: Any) -> Record:
        pending, _ = self._pending(ctx, id)
        done = self._settle(pending, "archived" if pending["status"] == "flag" else "rejected", ctx, [])
        self._flags_of(ctx, pending, "fix rejected")
        return done

    def promote(self, id: Any, *, workspace_id: Any = None, user_id: Any = None, run_id: Any = None,
                agent_id: Any = None, roles: Any = ()) -> WriteResult:
        """Share the caller's active user memory with the workspace: written again as a workspace memory, reconciled
        and routed like any add; the user memory stays as it is."""
        return self._promote(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), id)

    def _promote(self, ctx: CallContext, id: Any) -> WriteResult:
        mid = _memory_id(id)
        row = self.store.active(mid, ctx.workspace_id, ctx.user_id)
        if row is None or row["scope"] != "user":
            raise NotFound(NOT_FOUND)
        if guessed(row):
            raise ValidationError("this memory is the user's guess: a guess is never team memory")
        spec = self._type(row["type"])
        scope = self._scope(spec, "workspace")
        checked = schema.check(spec, row["payload"])
        evidence = reconcile.merge_evidence(row["evidence"], [{"kind": "memory", "id": str(mid)}])
        return _result(self._write(ctx, spec, scope, checked, row["entities"], evidence, row["areas"],
                                   row["observed_at"]))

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
                        tuple(sorted(self.project.entities)), tuple(self._isolated()))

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

    # --- pages (F11) ------------------------------------------------------------------------------------------

    def render(self, path: Any, *, personal: Any = False, workspace_id: Any = None, user_id: Any = None,
               run_id: Any = None, agent_id: Any = None, roles: Any = ()) -> Page:
        """A page rebuilt from the database: `README.md`, `general.md` or `<entity type>/<id>.md` of the team folder
        (workspace memories) or, with `personal=True`, of the caller's own memories (AD-033). Nothing is stored."""
        return self._render(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), path, personal)

    def _render(self, ctx: CallContext, path: Any, personal: Any) -> Page:
        if not isinstance(path, str):
            raise ValidationError(f"path must be a text such as 'machine/P-101.md', not {path!r}")
        if not isinstance(personal, bool):
            raise ValidationError(f"personal must be True or False, not {personal!r}")
        where = pages.parse_path(path, self._isolated())
        folder = pages.Folder("user" if personal else "workspace", ctx.workspace_id, ctx.user_id)
        rows = self.store.folder_rows(folder.workspace_id, folder.scope, ctx.user_id)
        return pages.build_page(self.project, folder, where, rows, datetime.now(UTC))


    def write_page(self, path: Any, text: Any, *, personal: Any = False, edit: Any = False, messages: Any = None,
                   workspace_id: Any = None, user_id: Any = None, run_id: Any = None, agent_id: Any = None,
                   roles: Any = ()) -> list[PageChange]:
        """A page an agent wrote back, turned into changes by `#<id>` (F12): one `PageChange` per changed line, all
        written in one transaction. A new or edited line needs the user's own words in `messages` (one `check_line`
        call each), else it is kept as a flag. Saved or pending follows the review rule (F6). A whole-page write
        (`edit=False`) whose stamp is not the current page's raises `ValidationError`, nothing written."""
        return self._write_page(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), path, text, personal,
                                edit, messages)

    def _write_page(self, ctx: CallContext, path: Any, text: Any, personal: Any, edit: Any,
                    messages: Any) -> list[PageChange]:
        for name, value, kind in (("path", path, str), ("text", text, str), ("personal", personal, bool),
                                  ("edit", edit, bool)):
            if not isinstance(value, kind):
                raise ValidationError(f"{name} must be a {'text' if kind is str else 'True or False'}, not {value!r}")
        if messages is not None and not isinstance(messages, list):
            raise ValidationError(f"messages must be a list of {{\"role\", \"content\"}}, not {messages!r}")
        isolated = self._isolated()
        forms = f"pages are {', '.join(f'{t}/<id>.md' for t in isolated)}{' or ' if isolated else ''}general.md"
        try:
            where = pages.parse_path(path, isolated)
        except NotFound:
            raise ValidationError(forms) from None
        if where == pages.README:
            raise ValidationError(forms)
        subject = None if where == pages.GENERAL else where
        folder = pages.Folder("user" if personal else "workspace", ctx.workspace_id, ctx.user_id)
        rows = self.store.folder_rows(folder.workspace_id, folder.scope, ctx.user_id)
        try:
            page = pages.build_page(self.project, folder, where, rows, datetime.now(UTC))
        except NotFound:  # a subject with no memory yet: its first line makes the page (F12 AC 16)
            page = Page(path=path, title="", text="", stamp="")
        if not edit and page.lines:
            m = pages.STAMP.search(text)
            if m is None or m.group(1) != page.stamp:
                raise ValidationError(pages.STALE)
        w = _PageWriter(self, ctx, folder, subject, rows, page, list(messages or []))
        planned = [w.plan(op) for op in pages.diff(page, text, subject, isolated)]
        changes = [p for p in planned if p is not None]
        try:
            with self.store.tx():
                for _, writes in changes:
                    for row, archive in writes:
                        if row is None:
                            for row_id in archive:
                                self.store.archive(row_id)
                        else:
                            self.store.write(row, archive=archive)
        except psycopg.errors.UniqueViolation:  # another writer took a version first: nothing of this call stays
            raise ValidationError(pages.STALE) from None
        return [c for c, _ in changes] or [PageChange("no change", "no change")]


Write = tuple[dict[str, Any] | None, list[Any]]  # (a version row to insert or None, row ids to archive)


def _result(out: Event | Dropped) -> WriteResult:
    return WriteResult(events=[out]) if isinstance(out, Event) else WriteResult(events=[], dropped=[out])


def guessed(row: Mapping[str, Any]) -> bool:
    """A memory resting on a user's guess (F9): personal only, never promoted."""
    return any(isinstance(e, dict) and e.get("assertion") == INFERRED for e in row.get("evidence") or [])


class _PageWriter:
    """F12: what each op of one written page becomes, planned before anything is written (model, embed and reads);
    `Memory._write_page` writes the plans in one transaction."""

    def __init__(self, mem: Memory, ctx: CallContext, folder: pages.Folder, subject: pages.Subject | None,
                 rows: list[dict[str, Any]], page: Page, messages: list[Any]):
        self.mem, self.ctx, self.folder, self.subject, self.page = mem, ctx, folder, subject, page
        self.messages = messages
        self.isolated = mem._isolated()
        self.active = [r for r in rows if r["status"] == "active"]
        here = [r for r in rows if r["status"] in ("candidate", "flag")
                and (subject in pages.subjects(r, self.isolated) if subject else not pages.subjects(r, self.isolated))]
        self.known = ({pages.norm(pages.unquote(ln.text)) for ln in page.lines}  # what this page already says
                      | {pages.norm(r["content"]) for r in [*(ln.row for ln in page.lines), *here]})
        self.touched: set[str] = set()  # memories this call already gives a new version (one change each)
        self.fresh: dict[tuple[str, str], dict[str, Any]] = {}  # new rows of this call by (type, content)

    def plan(self, op: pages.Op) -> tuple[PageChange, list[Write]] | None:
        if op.kind == "refused":
            return self._refused(op.reason), []
        if op.kind == "new":
            return self._new(op)
        assert op.line is not None
        if self._twice(op.line.memory_id):
            return self._refused(f"#{op.line.id} changes twice in one write: write one change, then the other"), []
        current = self._current(op.line)
        if current is None:
            return self._refused(pages.STALE), []
        if op.kind == "edit":
            return self._edit(op, current)
        if op.kind == "subjects":
            return self._subjects(op, current)
        return self._remove(op, current)

    # --- helpers --------------------------------------------------------------------------------------------

    def _twice(self, memory_id: Any) -> bool:
        """True when this call already changes the memory; else it is marked as changed now."""
        mid = str(memory_id)
        if mid in self.touched:
            return True
        self.touched.add(mid)
        return False

    @staticmethod
    def _refused(reason: str) -> PageChange:
        return PageChange("refused", f"refused: {reason}")

    def _waits(self, type_name: str) -> bool:
        spec = self.mem.project.types.get(type_name)
        return needs_review(spec.review if spec else True, self.folder.scope, self.mem.settings.review)

    def _pending(self, text: str, mid: Any, needs: bool = False) -> PageChange:
        return PageChange("pending", f"pending review: {text}{' (needs review)' if needs else ''}", str(mid))

    def _base(self) -> dict[str, Any]:
        return {"run_id": self.ctx.run_id, "agent_id": self.ctx.agent_id or PAGE_AGENT, "created_by": self.ctx.user_id}

    def _current(self, line: pages.PageLine) -> dict[str, Any] | None:
        """The line's memory, every version read now; None when its active version is no longer the one shown."""
        rows = self.mem.store.versions(_memory_id(line.memory_id), self.ctx.workspace_id, self.ctx.user_id,
                                       with_embedding=True)
        active = next((r for r in reversed(rows) if r["status"] == "active"), None)
        if active is None or active["version"] != line.row["version"]:
            return None
        return dict(active, last_version=max(r["version"] for r in rows))

    def _entities(self, base: list[dict[str, Any]], written: dict[pages.Subject, bool]) -> list[dict[str, Any]]:
        """`base`'s tag entities, then the written subjects (`role: cause` on causes)."""
        tags = [e for e in base if e.get("type") not in self.isolated]
        return tags + [{"type": t, "id": i, **({"role": "cause"} if cause else {})}
                       for (t, i), cause in written.items()]

    def _evidence(self, kept: extract.Kept) -> list[dict[str, Any]]:
        return [{"kind": "message", "id": q.message_id, "quote": q.quote, "role": "user", "run_id": self.ctx.run_id,
                 **({"assertion": INFERRED} if kept.hedged else {})} for q in kept.quotes]

    def _check(self, text: str, types: list[str] | None, entities: list[dict[str, Any]]
               ) -> tuple[extract.Kept | None, PageChange | None]:
        """One `check_line` call: the kept memory, or the change the line becomes (a flag or a refusal)."""
        subjects = [e for e in entities if e["type"] in self.isolated]
        try:
            kept, reason = extract.check_line(self.mem.llm, self.mem.project, text, self.messages, types=types,
                                              scope=self.folder.scope, subjects=subjects,
                                              context=self.mem.settings.ingestion.remember_context)
        except MemhubError:
            return None, self._refused("memory check failed, try again")
        if kept is not None:
            return kept, None
        if reason is not None and not reason.startswith(FLAGGED):
            return None, self._refused(reason)
        return None, None

    def _flag(self, text: str, entities: list[dict[str, Any]]) -> tuple[PageChange, list[Write]]:
        """A line nobody said: a `flag` row for a reviewer, never a memory (F12 AC 2)."""
        type_name = next(n for n, t in self.mem.project.types.items()
                         if not t.scopes or self.folder.scope in t.scopes)
        row = dict(self._base(), memory_id=str(uuid.uuid4()), version=1, type=type_name, scope=self.folder.scope,
                   workspace_id=self.ctx.workspace_id, user_id=self.ctx.user_id, status="flag", content=text,
                   payload={"content": text}, embedding=self.mem._embed(text), entities=entities, areas=[],
                   evidence=[{"kind": "run", "id": self.ctx.run_id}], reviewed_by=None)
        return PageChange("flag", f"flag: {text} (no supporting quote)", row["memory_id"]), [(row, [])]

    def _version(self, current: dict[str, Any], waits: bool, **changes: Any) -> Write:
        """Version n+1 of `current` with `changes`: a candidate above the active n, or active with n archived."""
        row = {k: v for k, v in current.items() if k not in ("row_id", "last_version", "id")}
        row.update(self._base(), version=current["last_version"] + 1, status="candidate" if waits else "active",
                   reviewed_by=None if waits else AUTO, **changes)
        return row, [] if waits else [current["row_id"]]

    # --- ops ------------------------------------------------------------------------------------------------

    def _new(self, op: pages.Op) -> tuple[PageChange, list[Write]] | None:
        if pages.norm(op.text) in self.known:
            return None  # already on the page or waiting: writing it again changes nothing
        self.known.add(pages.norm(op.text))
        entities = self._entities([], op.subjects)
        kept, change = self._check(op.text, None, entities)
        if change is not None:
            return change, []
        if kept is None:
            return self._flag(op.text, entities)
        spec, content = kept.spec, kept.checked["content"]
        vector = self.mem._embed(content)
        if self.mem._rejected(self.ctx, spec.name, self.folder.scope, kept.checked, kept.entities, vector):
            return self._refused("a reviewer rejected this before"), []
        waits = self._waits(spec.name)
        planned = self.fresh.get((spec.name, pages.norm(content)))
        if planned is not None:  # an earlier line of this call makes the same memory: widen it, never a copy
            return self._widen_fresh(planned, kept)
        widen = self._widen(spec.name, content, kept.entities, self._evidence(kept))
        if widen is not None:
            return widen if isinstance(widen, tuple) else None
        row = dict(self._base(), memory_id=str(uuid.uuid4()), version=1, type=spec.name, scope=self.folder.scope,
                   workspace_id=self.ctx.workspace_id, user_id=self.ctx.user_id,
                   status="candidate" if waits else "active", content=content, payload=kept.checked["payload"],
                   embedding=vector, entities=kept.entities, areas=[], evidence=self._evidence(kept),
                   observed_at=kept.observed_at, reviewed_by=None if waits else AUTO)
        mid = row["memory_id"]
        self.fresh[(spec.name, pages.norm(content))] = row
        if waits:
            return self._pending(content, mid, self.folder.scope == "user"), [(row, [])]
        return PageChange("saved", f"saved #{uuid.UUID(mid).hex[:8]}: {content}", mid), [(row, [])]

    def _widen_fresh(self, row: dict[str, Any], kept: extract.Kept) -> tuple[PageChange, list[Write]] | None:
        """A second line of this call with a new row's type and content: its subjects join that row."""
        have = {(e["type"], e["id"]) for e in row["entities"]}
        added = [e for e in kept.entities if e["type"] in self.isolated and (e["type"], e["id"]) not in have]
        if not added:
            return None
        row["entities"] = [*row["entities"], *added]
        row["evidence"] = reconcile.merge_evidence(row["evidence"], self._evidence(kept))
        names, short = ", ".join(e["id"] for e in added), uuid.UUID(row["memory_id"]).hex[:8]
        if row["status"] == "candidate":
            return self._pending(f"widen #{short} to {names}", row["memory_id"]), []
        return PageChange("widened", f"widened #{short}: also {names}", row["memory_id"]), []

    def _widen(self, type_name: str, content: str, entities: list[dict[str, Any]],
               evidence: list[dict[str, Any]]) -> Any:
        """Door 5: an active memory of the folder with this type and content that lacks a line subject gets those
        subjects (version n+1), never a copy. `False`: it already holds them all (no change); None: no such memory."""
        mine = pages.subjects({"entities": entities}, self.isolated)
        if not mine:
            return None
        for r in self.active:
            if r["type"] != type_name or not reconcile.same_text(r["content"], content):
                continue
            have = pages.subjects(r, self.isolated)
            missing = [s for s in mine if s not in have]
            if not missing:
                return False
            short = uuid.UUID(str(r["memory_id"])).hex[:8]
            if self._twice(r["memory_id"]):
                return self._refused(f"#{short} changes twice in one write: write one change, then the other"), []
            current = self._current(pages.PageLine("", str(r["memory_id"]), "", "", "", dict(r)))
            if current is None:
                return self._refused(pages.STALE), []
            waits = self._waits(type_name)
            added = [e for e in entities if e["type"] in self.isolated
                     and (e["type"], e["id"]) in {(t, i) for t, i in missing}]
            names = ", ".join(i for _, i in missing)
            write = self._version(current, waits, entities=[*current["entities"], *added],
                                  evidence=reconcile.merge_evidence(current["evidence"], evidence))
            if waits:
                return self._pending(f"widen #{short} to {names}", r["memory_id"]), [write]
            return PageChange("widened", f"widened #{short}: also {names}", str(r["memory_id"])), [write]
        return None

    def _short(self, op: pages.Op) -> str:
        assert op.line is not None
        return op.line.id

    def _edit(self, op: pages.Op, current: dict[str, Any]) -> tuple[PageChange, list[Write]]:
        """Text changed, id kept: one check, then version n+1 of the same memory (F12 AC 7)."""
        entities = self._entities(current["entities"], op.subjects)
        kept, change = self._check(op.text, [current["type"]], entities)
        if change is not None:
            return change, []
        if kept is None:
            return self._flag(op.text, entities)
        spec = self.mem._type(current["type"])
        fresh = {k: v for k, v in kept.checked["payload"].items() if not (spec.keyed and k == "key")}
        try:
            checked = schema.check(spec, {**current["payload"], **fresh})
        except ValidationError as exc:
            return self._refused(str(exc)), []
        vector = self.mem._embed(checked["content"])
        if self.mem._rejected(self.ctx, spec.name, self.folder.scope, checked, entities, vector):
            return self._refused("a reviewer rejected this before"), []
        waits = self._waits(spec.name)
        write = self._version(current, waits, content=checked["content"], payload=checked["payload"],
                              embedding=vector, entities=entities,
                              evidence=reconcile.merge_evidence(current["evidence"], self._evidence(kept)))
        mid = str(current["memory_id"])
        if waits:
            return self._pending(checked["content"], mid, self.folder.scope == "user"), [write]
        return PageChange("saved", f"saved #{self._short(op)}: {checked['content']}", mid), [write]

    def _subjects(self, op: pages.Op, current: dict[str, Any]) -> tuple[PageChange, list[Write]]:
        """Only a suffix changed: version n+1 with the written subjects, no model call (F12 AC 8)."""
        write = self._version(current, self._waits(current["type"]),
                              entities=self._entities(current["entities"], op.subjects))
        mid = str(current["memory_id"])
        if write[0]["status"] == "candidate":
            return self._pending(current["content"], mid, self.folder.scope == "user"), [write]
        return PageChange("saved", f"saved #{self._short(op)}: {current['content']}", mid), [write]

    def _remove(self, op: pages.Op, current: dict[str, Any]) -> tuple[PageChange, list[Write]]:
        """The line is gone: this page's subject is taken off, or the memory archived when it was the last one."""
        waits = self._waits(current["type"])
        mid, short = str(current["memory_id"]), self._short(op)
        have = pages.subjects(current, self.isolated)
        if self.subject is not None and any(s != self.subject for s in have):
            name = self.subject[1]
            left = [e for e in current["entities"] if not (
                e.get("type") == self.subject[0] and isinstance(e.get("id"), str)
                and schema.subject_id(e["id"]) == name)]
            write = self._version(current, waits, entities=left)
            if waits:
                return self._pending(f"remove {name} from #{short}", mid), [write]
            return PageChange("removed", f"removed {name} from #{short}", mid), [write]
        if waits:  # an archive proposal (F6): approve archives the memory
            write = self._version(current, True, payload={**current["payload"], "_action": ARCHIVE})
            return self._pending(f"archive #{short}", mid), [write]
        return PageChange("archived", f"archived #{short}", mid), [(None, [current["row_id"]])]


class ScopedMemory:
    """`Memory` with `workspace_id`, `user_id`, `run_id` (and `agent_id`, `roles`) bound."""

    def __init__(self, memory: Memory, ctx: CallContext):
        self.memory = memory
        self.ctx = ctx

    def add(self, data: Any, *, type: str | None = None, scope: str | None = None, entities: Any = None,
            evidence: Any = None, infer: bool = False, thread_id: Any = None) -> WriteResult:
        return self.memory._add(self.ctx, data, type, scope, entities, evidence, infer, thread_id)

    def check_fields(self, type: str, fields: dict[str, Any]) -> dict[str, Any]:
        return self.memory.check_fields(type, fields)

    def get(self, id: Any) -> Record:
        return self.memory._get(self.ctx, id)

    def report(self, text: Any, *, subjects: Any = None, memory_id: Any = None, suggestion: Any = None,
               scope: str | None = None) -> Record:
        return self.memory._report(self.ctx, text, subjects, memory_id, suggestion, scope)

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

    def queue(self) -> list[Record]:
        return self.memory._queue(self.ctx)

    def propose(self, type: str, fields: Any, *, scope: str | None = None, entities: Any = None, evidence: Any = None,
                approve: bool = False, memory_id: Any = None, user_requested: bool = False) -> WriteResult:
        return self.memory._propose(self.ctx, type, fields, scope, entities, evidence, approve, memory_id,
                                    user_requested)

    def approve(self, id: Any, fields: Any = None) -> Record:
        return self.memory._approve(self.ctx, id, fields)

    def reject(self, id: Any) -> Record:
        return self.memory._reject(self.ctx, id)

    def promote(self, id: Any) -> WriteResult:
        return self.memory._promote(self.ctx, id)

    def render(self, path: Any, *, personal: Any = False) -> Page:
        return self.memory._render(self.ctx, path, personal)

    def write_page(self, path: Any, text: Any, *, personal: Any = False, edit: Any = False,
                   messages: Any = None) -> list[PageChange]:
        return self.memory._write_page(self.ctx, path, text, personal, edit, messages)
