"""Postgres: the tables under `table_prefix`, the schema version row, and the borrowed connection.

memhub never opens or closes a connection. A pool lends one per call (`db.connection()`); a `Connection` is used
as given. Each call is one `conn.transaction()`: its own commit on an idle connection, a savepoint inside a
transaction the app opened. Vectors go to Postgres as text and are cast there, so no `pgvector` import.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from memhub_lite.errors import SchemaError
from memhub_lite.filters import AnyOf, EntityIs, Node

SCHEMA_VERSION = 5
HNSW_MAX_DIMS = 2000  # pgvector's HNSW limit for `vector`
STATUSES = ("active", "candidate", "archived", "rejected", "flag")
STATUS_SQL = "(" + ", ".join(f"'{s}'" for s in STATUSES) + ")"
PENDING = ("candidate", "flag")
UNOWNED = "dream"  # the dream's own proposals: owned by the reviewer who approves them (F4)

# name and declaration: version 2 of `{p}_memory` (F1 door 3; F6 door 6 adds `reviewed_by` and status `flag`)
COLUMNS: list[tuple[str, str]] = [
    ("id", "uuid PRIMARY KEY"),
    ("memory_id", "uuid NOT NULL"),
    ("version", "int NOT NULL"),
    ("type", "text NOT NULL"),
    ("scope", "text NOT NULL CHECK (scope IN ('user', 'workspace'))"),
    ("workspace_id", "text NOT NULL"),
    ("user_id", "text NOT NULL"),
    ("status", "text NOT NULL CHECK (status IN " + STATUS_SQL + ")"),
    ("content", "text NOT NULL"),
    ("payload", "jsonb NOT NULL DEFAULT '{}'"),
    ("entities", "jsonb NOT NULL DEFAULT '[]'"),
    ("areas", "text[] NOT NULL DEFAULT '{}'"),
    ("evidence", "jsonb NOT NULL DEFAULT '[]'"),
    ("embedding", "vector(<dims>)"),
    ("run_id", "text NOT NULL"),
    ("agent_id", "text"),
    ("created_by", "text NOT NULL"),
    ("reviewed_by", "text"),
    ("owner", "text"),  # F4: the person who owns the memory (shown `@user_id`), carried by every version
    ("observed_at", "timestamptz NOT NULL DEFAULT now()"),
    ("created_at", "timestamptz NOT NULL DEFAULT now()"),
]
READ_COLUMNS = [name for name, _ in COLUMNS if name != "embedding"]

# Steps that bring a table from the version before to this one, run for every version above the stored one.
# Version 1 is reached by adding any column a pre-1 table lacks (`id` and `memory_id` key every older table).
# `<memory>`, `<meta>` and `<dims>` are filled in when the step runs.
UPGRADES: dict[int, list[str]] = {
    1: [f"ALTER TABLE <memory> ADD COLUMN IF NOT EXISTS {name} {decl}" for name, decl in COLUMNS
        if name not in ("id", "reviewed_by", "owner")],
    2: ["ALTER TABLE <memory> ADD COLUMN IF NOT EXISTS reviewed_by text",
        # the status CHECK gains `flag`: drop it under whatever name Postgres gave it, add it again
        ("DO $$ DECLARE c text; BEGIN FOR c IN SELECT conname FROM pg_constraint WHERE conrelid = '<memory>'::regclass "
         "AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%status%' LOOP "
         "EXECUTE format('ALTER TABLE <memory> DROP CONSTRAINT %I', c); END LOOP; END $$"),
        "ALTER TABLE <memory> ADD CHECK (status IN " + STATUS_SQL + ")"],
    # F8: one watermark per thread (L18)
    3: [("CREATE TABLE IF NOT EXISTS <runs> (workspace_id text NOT NULL, thread_id text NOT NULL, "
         "last_message_id text NOT NULL, message_count int NOT NULL, run_id text NOT NULL, "
         "started_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(), "
         "counts jsonb NOT NULL DEFAULT '{}', PRIMARY KEY (workspace_id, thread_id))")],
    # F14: one dream state per workspace (watermark, lease, last counts)
    4: [("CREATE TABLE IF NOT EXISTS <dream> (workspace_id text PRIMARY KEY, last_dream_at timestamptz, "
         "last_row_seen timestamptz, running_until timestamptz, counts jsonb NOT NULL DEFAULT '{}')")],
    # F4: every memory has an owner: the author of its first version (a dream proposal's: its reviewer)
    5: ["ALTER TABLE <memory> ADD COLUMN IF NOT EXISTS owner text",
        ("UPDATE <memory> m SET owner = CASE WHEN f.user_id = '" + UNOWNED + "' THEN coalesce(m.reviewed_by, f.user_id) "
         "ELSE f.user_id END FROM (SELECT DISTINCT ON (memory_id) memory_id, user_id FROM <memory> "
         "ORDER BY memory_id, version) f WHERE f.memory_id = m.memory_id AND m.owner IS NULL")],
}


class Store:
    def __init__(self, db: Any, prefix: str, dims: int):
        self.db = db
        self.prefix = prefix
        self.dims = dims
        self.memory = sql.Identifier(f"{prefix}_memory")
        self.meta = sql.Identifier(f"{prefix}_meta")
        self.runs = sql.Identifier(f"{prefix}_runs")
        self.dream = sql.Identifier(f"{prefix}_dream")
        self._held: ContextVar[psycopg.Cursor | None] = ContextVar(f"memhub_lite_tx_{prefix}", default=None)

    # --- connection -------------------------------------------------------------------------------------------

    @contextmanager
    def tx(self) -> Iterator[psycopg.Cursor]:
        """One transaction on a borrowed connection; never closes it. A `tx()` opened inside another (same context)
        reuses its cursor, so `with store.tx(): store.write(a); store.write(b)` is one transaction (F12)."""
        held = self._held.get()
        if held is not None:
            yield held
            return
        if isinstance(self.db, psycopg.Connection):
            with self.db.transaction(), self.db.cursor(row_factory=dict_row) as cur:
                token = self._held.set(cur)
                try:
                    yield cur
                finally:
                    self._held.reset(token)
        else:
            with self.db.connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                token = self._held.set(cur)
                try:
                    yield cur
                finally:
                    self._held.reset(token)

    def _fill(self, cur: psycopg.Cursor, ddl: str) -> bytes:
        """DDL with the quoted table names and the embedding size written in (no `{}` formatting: DDL holds `'{}'`)."""
        return (ddl.replace("<memory>", self.memory.as_string(cur)).replace("<meta>", self.meta.as_string(cur))
                .replace("<runs>", self.runs.as_string(cur)).replace("<dream>", self.dream.as_string(cur))
                .replace("<dims>", str(self.dims))).encode()

    def _sql(self, text: str) -> sql.Composed:
        return sql.SQL(text).format(memory=self.memory, meta=self.meta, runs=self.runs, dream=self.dream)

    # --- schema -----------------------------------------------------------------------------------------------

    def bootstrap(self) -> None:
        """Create or upgrade the tables in one transaction; refuse a newer schema or another embedding size
        before any DDL."""
        with self.tx() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"memhub_lite:{self.prefix}",))
            stored, dims = self._stored(cur)
            if stored is not None and stored > SCHEMA_VERSION:
                raise SchemaError(f"tables under {self.prefix!r} are at schema version {stored}; this memhub-lite "
                                  f"supports up to version {SCHEMA_VERSION}: upgrade memhub-lite")
            if dims is not None and dims != self.dims:
                raise SchemaError(f"tables under {self.prefix!r} store {dims}-dimension embeddings, but embedding_dim "
                                  f"is {self.dims}: use the same embedder, or another table_prefix")
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended('memhub_lite:extension', 0))")
            try:
                cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            except psycopg.Error as exc:
                raise SchemaError(f"the pgvector extension is missing and could not be created ({exc}); "
                                  "run CREATE EXTENSION vector as a privileged role") from exc
            cols = ", ".join(f"{name} {decl}" for name, decl in COLUMNS)
            cur.execute(self._fill(cur, f"CREATE TABLE IF NOT EXISTS <memory> ({cols}, UNIQUE (memory_id, version))"))
            cur.execute(self._fill(cur, "CREATE TABLE IF NOT EXISTS <meta> (key text PRIMARY KEY, value jsonb NOT NULL)"))
            for version in range((stored or 0) + 1, SCHEMA_VERSION + 1):
                for step in UPGRADES[version]:
                    cur.execute(self._fill(cur, step))
            self._indexes(cur)
            for key, value in (("schema_version", SCHEMA_VERSION), ("embedding_dim", self.dims)):
                cur.execute(self._sql("INSERT INTO {meta} (key, value) VALUES (%s, %s) "
                                      "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"),
                            (key, json.dumps(value)))

    def _stored(self, cur: psycopg.Cursor) -> tuple[int | None, int | None]:
        cur.execute("SELECT to_regclass(%s) AS t", (f"{self.prefix}_meta",))
        if cur.fetchone()["t"] is None:
            return None, None
        cur.execute(self._sql("SELECT key, value FROM {meta} WHERE key IN ('schema_version', 'embedding_dim')"))
        meta = {r["key"]: r["value"] for r in cur.fetchall()}
        return meta.get("schema_version"), meta.get("embedding_dim")

    def _indexes(self, cur: psycopg.Cursor) -> None:
        p = self.prefix
        index = [
            (f"{p}_memory_ent", "USING gin (entities)"),
            (f"{p}_memory_owner", "(workspace_id, user_id, status)"),
            (f"{p}_memory_mid", "(memory_id)"),
        ]
        if self.dims <= HNSW_MAX_DIMS:
            index.insert(0, (f"{p}_memory_emb", "USING hnsw (embedding vector_cosine_ops)"))
        for name, how in index:
            cur.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} " + how).format(sql.Identifier(name), self.memory))

    # --- rows -------------------------------------------------------------------------------------------------

    def insert(self, **row: Any) -> str:
        """Write one version row; returns its `memory_id`."""
        with self.tx() as cur:
            self._insert(cur, row)
        return str(row["memory_id"])

    def _insert(self, cur: psycopg.Cursor, row: dict[str, Any]) -> None:
        cols = ["id", "memory_id", "version", "type", "scope", "workspace_id", "user_id", "status", "content",
                "payload", "entities", "areas", "evidence", "embedding", "run_id", "agent_id", "created_by",
                "reviewed_by", "owner"]
        values = [uuid.uuid4(), row["memory_id"], row["version"], row["type"], row["scope"], row["workspace_id"],
                  row["user_id"], row["status"], row["content"], json.dumps(row["payload"]),
                  json.dumps(row.get("entities") or []), list(row.get("areas") or []),
                  json.dumps(row.get("evidence") or []), vector_text(row["embedding"]), row["run_id"],
                  row.get("agent_id"), row["created_by"], row.get("reviewed_by"), row.get("owner") or row["user_id"]]
        if row.get("observed_at") is not None:
            cols.append("observed_at")
            values.append(row["observed_at"])
        marks = ", ".join("%s::vector" if c == "embedding" else "%s" for c in cols)
        cur.execute(self._sql("INSERT INTO {memory} (" + ", ".join(cols) + ") VALUES (" + marks + ")"), values)

    def lock(self, *key: Any) -> None:
        """Hold a transaction-scoped advisory lock on `key` (one reconcile slot) until the enclosing `tx()` ends: two
        writers of one slot reconcile one after the other (F4)."""
        with self.tx() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (json.dumps([self.prefix, *key], default=str),))

    def write(self, row: dict[str, Any], archive: Any = None) -> None:
        """Insert a version and, in the same transaction, set the version rows `archive` (a row id or a list) to
        archived. `UNIQUE (memory_id, version)` refuses a second writer of the same version."""
        with self.tx() as cur:
            for row_id in _ids(archive):
                cur.execute(self._sql("UPDATE {memory} SET status = 'archived' WHERE id = %s"), (row_id,))
            self._insert(cur, row)

    def settle(self, row_id: Any, status: str, reviewed_by: str, archive: Any = None) -> dict[str, Any] | None:
        """F6: a pending version (`candidate` or `flag`) set to `status` by a reviewer, and the rows `archive`
        archived, in one transaction. None when the version is no longer pending (another reviewer was first)."""
        with self.tx() as cur:
            cur.execute(self._sql("UPDATE {memory} SET status = %s, reviewed_by = %s, owner = CASE WHEN owner = %s "
                                  "AND %s = 'active' THEN %s ELSE owner END WHERE id = %s AND status IN "
                                  "('candidate', 'flag') RETURNING " + ", ".join(READ_COLUMNS)),
                        (status, reviewed_by, UNOWNED, status, reviewed_by, row_id))
            done = cur.fetchone()
            if done is None:
                return None
            for other in _ids(archive):
                cur.execute(self._sql("UPDATE {memory} SET status = 'archived' WHERE id = %s"), (other,))
            return done

    def _visible(self, extra: str) -> sql.Composed:
        return self._sql(
            "SELECT " + ", ".join(READ_COLUMNS) + " FROM {memory} WHERE memory_id = %s AND workspace_id = %s "
            "AND (scope = 'workspace' OR user_id = %s)" + extra)

    def active(self, memory_id: uuid.UUID, workspace_id: str, user_id: str) -> dict[str, Any] | None:
        with self.tx() as cur:
            cur.execute(self._visible(" AND status = 'active' ORDER BY version DESC LIMIT 1"),
                        (memory_id, workspace_id, user_id))
            return cur.fetchone()

    def versions(self, memory_id: uuid.UUID, workspace_id: str, user_id: str | None, *,
                 with_embedding: bool = False) -> list[dict[str, Any]]:
        """Every version of a visible memory, oldest first (`id` is the row id, for `write(archive=)`).
        `user_id=None` reads any user's rows: the caller decides who may see them (F6 review)."""
        cols = ", ".join(["id AS row_id", *READ_COLUMNS] + (["embedding::text AS embedding"] if with_embedding else []))
        mine = "" if user_id is None else " AND (scope = 'workspace' OR user_id = %s)"
        with self.tx() as cur:
            cur.execute(self._sql("SELECT " + cols + " FROM {memory} WHERE memory_id = %s AND workspace_id = %s"
                                  + mine + " ORDER BY version"),
                        (memory_id, workspace_id) + (() if user_id is None else (user_id,)))
            rows = cur.fetchall()
        for r in rows:
            if "embedding" in r:
                r["embedding"] = parse_vector(r["embedding"])
        return rows

    # --- search (F3) and subjects (F4) ------------------------------------------------------------------------

    def _where(self, workspace_id: str, user_id: str, flt: Node | None, params: list[Any]) -> str:
        """What a caller may find: active rows of the workspace, workspace scope or their own; and the filter."""
        params.extend([workspace_id, user_id])
        where = "workspace_id = %s AND status = 'active' AND (scope = 'workspace' OR user_id = %s)"
        return where + (" AND " + flt.sql(params) if flt is not None else "")

    def vector_leg(self, workspace_id: str, user_id: str, flt: Node | None, vector: list[float],
                   limit: int) -> list[dict[str, Any]]:
        params: list[Any] = [vector_text(vector)]
        where = self._where(workspace_id, user_id, flt, params)
        params.extend([vector_text(vector), limit])
        with self.tx() as cur:
            cur.execute(self._sql("SELECT " + ", ".join(READ_COLUMNS) + ", 1 - (embedding <=> %s::vector) AS "
                                  "similarity FROM {memory} WHERE ") + sql.SQL(where)
                        + sql.SQL(" ORDER BY embedding <=> %s::vector LIMIT %s"), params)
            return cur.fetchall()

    def keyword_leg(self, workspace_id: str, user_id: str, flt: Node | None, vector: list[float],
                    keywords: list[str]) -> tuple[list[dict[str, Any]], int]:
        """The searchable rows whose folded content holds a keyword as a substring (whole tokens are the caller's
        rule), and how many rows are searchable. Same WHERE as the vector leg; no index."""
        count_params: list[Any] = []
        where = self._where(workspace_id, user_id, flt, count_params)
        params: list[Any] = [vector_text(vector)]
        self._where(workspace_id, user_id, flt, params)
        holds = " OR ".join(f"strpos({FOLDED_CONTENT}, %s) > 0" for _ in keywords)
        for kw in keywords:
            params.extend([COMBINING_MARKS, kw])
        with self.tx() as cur:
            cur.execute(self._sql("SELECT count(*) AS n FROM {memory} WHERE ") + sql.SQL(where), count_params)
            count = cur.fetchone()["n"]
            cur.execute(self._sql("SELECT " + ", ".join(READ_COLUMNS) + ", 1 - (embedding <=> %s::vector) AS "
                                  "similarity FROM {memory} WHERE ") + sql.SQL(where + " AND (" + holds + ")"), params)
            return cur.fetchall(), count

    def co_subjects(self, workspace_id: str, user_id: str, subject: Node, isolated: list[str]) -> list[tuple[str, str]]:
        """The isolated `(type, id)` carried by the subject's searchable memories, other than the subject's types."""
        params: list[Any] = []
        where = self._where(workspace_id, user_id, subject, params)
        with self.tx() as cur:
            cur.execute(self._sql("SELECT DISTINCT e->>'type' AS t, e->>'id' AS i FROM {memory}, "
                                  "jsonb_array_elements(entities) e WHERE ") + sql.SQL(where), params)
            pairs = [(r["t"], r["i"]) for r in cur.fetchall()]
        own = _types_of(subject)
        return sorted(p for p in pairs if p[0] in isolated and p[0] not in own)

    # --- listing and writes (F3, F4) --------------------------------------------------------------------------

    def current(self, workspace_id: str, user_id: str, flt: Node | None) -> list[dict[str, Any]]:
        """Each visible memory's current version (its active one if any, else its newest) that passes `flt`, newest
        `created_at` first. The filter runs on the current version only."""
        params: list[Any] = [workspace_id, user_id]
        where = flt.sql(params) if flt is not None else "TRUE"
        with self.tx() as cur:
            cur.execute(self._sql("SELECT * FROM (SELECT DISTINCT ON (memory_id) " + ", ".join(READ_COLUMNS)
                                  + " FROM {memory} WHERE workspace_id = %s AND (scope = 'workspace' OR user_id = %s) "
                                  "ORDER BY memory_id, (status = 'active') DESC, version DESC) current WHERE ")
                        + sql.SQL(where) + sql.SQL(" ORDER BY created_at DESC"), params)
            return cur.fetchall()

    def peers(self, workspace_id: str, type: str, scope: str, owner: str | None,
              vector: list[float]) -> list[dict[str, Any]]:
        """F4 reconcile: the newest active or candidate version of each memory of this workspace, type, scope (and
        user, for user scope), nearest first, with `similarity` and `last_version` (the memory's highest version,
        whatever its status: a rejected n+1 must not hide an active n, F6)."""
        params: list[Any] = [vector_text(vector), workspace_id, type, scope]
        owner_sql = ""
        if owner is not None:
            owner_sql = " AND user_id = %s"
            params.append(owner)
        with self.tx() as cur:
            cur.execute(self._sql(
                "SELECT * FROM (SELECT DISTINCT ON (memory_id) id AS row_id, " + ", ".join(READ_COLUMNS)
                + ", embedding::text AS embedding, 1 - (embedding <=> %s::vector) AS similarity, "
                "max(version) OVER (PARTITION BY memory_id) AS last_version FROM {memory} "
                "WHERE workspace_id = %s AND type = %s AND scope = %s" + owner_sql
                + " ORDER BY memory_id, (status IN ('active', 'candidate')) DESC, version DESC) newest "
                "WHERE status IN ('active', 'candidate') ORDER BY similarity DESC"), params)
            rows = cur.fetchall()
        for r in rows:
            r["embedding"] = parse_vector(r["embedding"])
        return rows

    def folder_rows(self, workspace_id: str, scope: str, user_id: str) -> list[dict[str, Any]]:
        """F11 pages: the folder's active rows (workspace scope, or the caller's user scope) and the caller's own
        pending rows (`created_by` is the caller or `user:<caller>`), oldest first."""
        mine = "" if scope == "workspace" else " AND user_id = %s"
        params: list[Any] = [workspace_id, scope] + ([] if scope == "workspace" else [user_id])
        params += [user_id, f"user:{user_id}"]
        with self.tx() as cur:
            cur.execute(self._sql("SELECT " + ", ".join(READ_COLUMNS) + " FROM {memory} WHERE workspace_id = %s "
                                  "AND scope = %s" + mine + " AND (status = 'active' OR (status IN ('candidate', "
                                  "'flag') AND created_by IN (%s, %s))) ORDER BY created_at, version"), params)
            return cur.fetchall()

    def pending(self, workspace_id: str) -> list[dict[str, Any]]:
        """F6 queue: every pending version (`candidate`, `flag`) of the workspace, any user, oldest first; the caller
        keeps the ones it may review."""
        with self.tx() as cur:
            cur.execute(self._sql("SELECT " + ", ".join(READ_COLUMNS) + " FROM {memory} WHERE workspace_id = %s "
                                  "AND status IN ('candidate', 'flag') ORDER BY created_at, version"), (workspace_id,))
            return cur.fetchall()

    def rejected(self, workspace_id: str, type: str, scope: str, owner: str | None,
                 vector: list[float]) -> list[dict[str, Any]]:
        """F6 door 4: the rejected versions of this workspace, type, scope (and user, for user scope), nearest first,
        with `similarity`. A dismissed flag is archived, so it is never here. Read by F7 `propose` and #12."""
        params: list[Any] = [vector_text(vector), workspace_id, type, scope]
        owner_sql = ""
        if owner is not None:
            owner_sql = " AND user_id = %s"
            params.append(owner)
        with self.tx() as cur:
            cur.execute(self._sql("SELECT " + ", ".join(READ_COLUMNS) + ", 1 - (embedding <=> %s::vector) AS "
                                  "similarity FROM {memory} WHERE status = 'rejected' AND workspace_id = %s AND type = %s "
                                  "AND scope = %s" + owner_sql + " ORDER BY similarity DESC"), params)
            return cur.fetchall()

    # --- thread watermark (F8) ---------------------------------------------------------------------------------

    def watermark(self, workspace_id: str, thread_id: str) -> tuple[str, int] | None:
        """The thread's last extracted message id and how many messages the thread had then."""
        with self.tx() as cur:
            cur.execute(self._sql("SELECT last_message_id, message_count FROM {runs} WHERE workspace_id = %s "
                                  "AND thread_id = %s"), (workspace_id, thread_id))
            row = cur.fetchone()
        return None if row is None else (row["last_message_id"], row["message_count"])

    def advance(self, workspace_id: str, thread_id: str, last_message_id: str, message_count: int, run_id: str,
                counts: dict[str, int]) -> None:
        """Move the thread's watermark; `counts` are added to the ones stored."""
        with self.tx() as cur:
            cur.execute(self._sql(
                "INSERT INTO {runs} AS r (workspace_id, thread_id, last_message_id, message_count, run_id, counts) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (workspace_id, thread_id) DO UPDATE SET "
                "last_message_id = EXCLUDED.last_message_id, message_count = EXCLUDED.message_count, "
                "run_id = EXCLUDED.run_id, updated_at = now(), counts = (SELECT jsonb_object_agg(k, "
                "coalesce((r.counts->>k)::int, 0) + (EXCLUDED.counts->>k)::int) FROM jsonb_object_keys(EXCLUDED.counts) k)"),
                (workspace_id, thread_id, last_message_id, message_count, run_id, json.dumps(counts)))

    def archive(self, row_id: Any) -> None:
        with self.tx() as cur:
            cur.execute(self._sql("UPDATE {memory} SET status = 'archived' WHERE id = %s"), (row_id,))

    def erase(self, memory_id: uuid.UUID) -> None:
        with self.tx() as cur:
            cur.execute(self._sql("DELETE FROM {memory} WHERE memory_id = %s"), (memory_id,))

    def erase_user(self, workspace_id: str, user_id: str) -> int:
        """Every user-scope row of this workspace and user (AD-014); the number of memories erased."""
        with self.tx() as cur:
            cur.execute(self._sql("DELETE FROM {memory} WHERE scope = 'user' AND workspace_id = %s AND user_id = %s "
                                  "RETURNING memory_id"), (workspace_id, user_id))
            return len({r["memory_id"] for r in cur.fetchall()})


# Content folded in SQL as `search.fold` folds it (NFKD, combining marks removed, lower case).
FOLDED_CONTENT = "replace(lower(regexp_replace(normalize(content, NFKD), %s, '', 'g')), 'ß', 'ss')"
COMBINING_MARKS = "[\u0300-\u036f]"


def _ids(rows: Any) -> list[Any]:
    return [] if rows is None else list(rows) if isinstance(rows, (list, tuple)) else [rows]


def vector_text(embedding: list[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in embedding) + "]"


def parse_vector(text: str | None) -> list[float]:
    return [float(x) for x in text.strip("[]").split(",")] if text else []


def _types_of(node: Node) -> set[str]:
    if isinstance(node, EntityIs):
        return {node.type}
    if isinstance(node, AnyOf):
        return {t for p in node.parts for t in _types_of(p)}
    return set()
