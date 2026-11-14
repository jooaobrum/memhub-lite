"""`Memory`: memhub on the app's own Postgres connection and models.

    mem = Memory(db=pool, llm=chat_model, embedder=embeddings)   # creates its tables IF NOT EXISTS
    m = mem.scope(workspace_id="plant-a", user_id="tech-42", run_id=ticket_id)
    res = m.add("Pump P-101 runs at 7 mm/s")                      # WriteResult(events=[...], dropped=[])
    m.get(res.events[0].id); m.history(res.events[0].id)

Every call carries `workspace_id`, `user_id` and `run_id` (bound once by `scope()`), checked before any database or
model call. memhub borrows `db` and never closes it. No result carries an embedding.
"""
from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import psycopg
from pydantic import BaseModel, Field

from memhub_lite.config import Settings, resolve
from memhub_lite.errors import ConfigError, MemhubError, NotFound, SchemaError, ValidationError
from memhub_lite.store import Store

__all__ = ["ConfigError", "Dropped", "Event", "MemhubError", "Memory", "NotFound", "Record", "SchemaError",
           "ScopedMemory", "ValidationError", "WriteResult"]

TEXT_TYPE = "fact"  # a plain-text add (AD-004)
NOT_FOUND = "no such memory"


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
        self.settings: Settings = resolve(config)
        self.llm = llm
        self.embedder = embedder
        self.judge = judge if judge is not None else llm
        self.store = Store(db, self.settings.table_prefix, self.settings.embedding_dim)
        self.store.bootstrap()

    def scope(self, workspace_id: Any = None, user_id: Any = None, run_id: Any = None, agent_id: Any = None,
              roles: Any = ()) -> ScopedMemory:
        """A client with the ids bound: the same methods, no id arguments."""
        return ScopedMemory(self, CallContext.of(workspace_id, user_id, run_id, agent_id, roles))

    # --- writes -----------------------------------------------------------------------------------------------

    def add(self, data: str | dict[str, Any], *, type: str | None = None, scope: str = "user",
            workspace_id: Any = None, user_id: Any = None, run_id: Any = None, agent_id: Any = None,
            roles: Any = ()) -> WriteResult:
        """A memory from a text or `{"content": text}`, with no chat model call. User scope is active at once;
        a workspace memory waits as a candidate (`PENDING`)."""
        return self._add(CallContext.of(workspace_id, user_id, run_id, agent_id, roles), data, type, scope)

    def _add(self, ctx: CallContext, data: Any, type: str | None, scope: str) -> WriteResult:
        if isinstance(data, str):
            content = data
        elif isinstance(data, dict):
            if extra := sorted(set(data) - {"content"}):
                raise ValidationError(f"a {TEXT_TYPE} has only a 'content' field; got {', '.join(map(str, extra))}")
            content = data.get("content")
        else:
            raise ValidationError(f"add takes a text or {{'content': text}}, not {data.__class__.__name__}")
        if not isinstance(content, str) or not content.strip():
            raise ValidationError("content must be a non-empty text")
        if type not in (None, TEXT_TYPE):
            raise ValidationError(f"unknown type {type!r}: only {TEXT_TYPE!r} exists until memory.md declares types")
        if scope not in ("user", "workspace"):
            raise ValidationError(f"scope must be 'user' or 'workspace', not {scope!r}")
        vector = list(self.embedder.embed_query(content))
        if len(vector) != self.settings.embedding_dim:
            raise ConfigError(f"the embedder returned {len(vector)} dimensions but embedding_dim is "
                              f"{self.settings.embedding_dim}")
        status = "active" if scope == "user" else "candidate"
        memory_id = self.store.insert(
            memory_id=str(uuid.uuid4()), version=1, type=TEXT_TYPE, scope=scope, workspace_id=ctx.workspace_id,
            user_id=ctx.user_id, status=status, content=content, payload={"content": content}, embedding=vector,
            run_id=ctx.run_id, agent_id=ctx.agent_id, created_by=ctx.user_id,
        )
        event = "ADD" if status == "active" else "PENDING"
        return WriteResult(events=[Event(id=memory_id, version=1, event=event, status=status, type=TEXT_TYPE,
                                         scope=scope, content=content)])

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


class ScopedMemory:
    """`Memory` with `workspace_id`, `user_id`, `run_id` (and `agent_id`, `roles`) bound."""

    def __init__(self, memory: Memory, ctx: CallContext):
        self.memory = memory
        self.ctx = ctx

    def add(self, data: str | dict[str, Any], *, type: str | None = None, scope: str = "user") -> WriteResult:
        return self.memory._add(self.ctx, data, type, scope)

    def get(self, id: Any) -> Record:
        return self.memory._get(self.ctx, id)

    def history(self, id: Any) -> list[Record]:
        return self.memory._history(self.ctx, id)
