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
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from memhub_lite.errors import SchemaError

SCHEMA_VERSION = 1
HNSW_MAX_DIMS = 2000  # pgvector's HNSW limit for `vector`

# name and declaration: version 1 of `{p}_memory` (plan door 3)
COLUMNS: list[tuple[str, str]] = [
    ("id", "uuid PRIMARY KEY"),
    ("memory_id", "uuid NOT NULL"),
    ("version", "int NOT NULL"),
    ("type", "text NOT NULL"),
    ("scope", "text NOT NULL CHECK (scope IN ('user', 'workspace'))"),
    ("workspace_id", "text NOT NULL"),
    ("user_id", "text NOT NULL"),
    ("status", "text NOT NULL CHECK (status IN ('active', 'candidate', 'archived', 'rejected'))"),
    ("content", "text NOT NULL"),
    ("payload", "jsonb NOT NULL DEFAULT '{}'"),
    ("entities", "jsonb NOT NULL DEFAULT '[]'"),
    ("areas", "text[] NOT NULL DEFAULT '{}'"),
    ("evidence", "jsonb NOT NULL DEFAULT '[]'"),
    ("embedding", "vector(<dims>)"),
    ("run_id", "text NOT NULL"),
    ("agent_id", "text"),
    ("created_by", "text NOT NULL"),
    ("observed_at", "timestamptz NOT NULL DEFAULT now()"),
    ("created_at", "timestamptz NOT NULL DEFAULT now()"),
]
READ_COLUMNS = [name for name, _ in COLUMNS if name != "embedding"]

# Steps that bring a table from the version before to this one, run for every version above the stored one.
# Version 1 is reached by adding any column a pre-1 table lacks (`id` and `memory_id` key every older table).
# `<memory>`, `<meta>` and `<dims>` are filled in when the step runs.
UPGRADES: dict[int, list[str]] = {
    1: [f"ALTER TABLE <memory> ADD COLUMN IF NOT EXISTS {name} {decl}" for name, decl in COLUMNS if name != "id"],
}


class Store:
    def __init__(self, db: Any, prefix: str, dims: int):
        self.db = db
        self.prefix = prefix
        self.dims = dims
        self.memory = sql.Identifier(f"{prefix}_memory")
        self.meta = sql.Identifier(f"{prefix}_meta")

    # --- connection -------------------------------------------------------------------------------------------

    @contextmanager
    def tx(self) -> Iterator[psycopg.Cursor]:
        """One transaction on a borrowed connection; never closes it."""
        if isinstance(self.db, psycopg.Connection):
            with self.db.transaction(), self.db.cursor(row_factory=dict_row) as cur:
                yield cur
        else:
            with self.db.connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                yield cur

    def _fill(self, cur: psycopg.Cursor, ddl: str) -> bytes:
        """DDL with the quoted table names and the embedding size written in (no `{}` formatting: DDL holds `'{}'`)."""
        return (ddl.replace("<memory>", self.memory.as_string(cur)).replace("<meta>", self.meta.as_string(cur))
                .replace("<dims>", str(self.dims))).encode()

    def _sql(self, text: str) -> sql.Composed:
        return sql.SQL(text).format(memory=self.memory, meta=self.meta)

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

    def insert(self, *, memory_id: str, version: int, type: str, scope: str, workspace_id: str, user_id: str,
               status: str, content: str, payload: dict[str, Any], embedding: list[float], run_id: str,
               agent_id: str | None, created_by: str, entities: list | None = None, areas: list | None = None,
               evidence: list | None = None) -> str:
        """Write one version row; returns its `memory_id`."""
        vector = "[" + ",".join(repr(float(x)) for x in embedding) + "]"
        with self.tx() as cur:
            cur.execute(self._sql(
                "INSERT INTO {memory} (id, memory_id, version, type, scope, workspace_id, user_id, status, content, "
                "payload, entities, areas, evidence, embedding, run_id, agent_id, created_by) VALUES (%s, %s, %s, %s, "
                "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s)"),
                (uuid.uuid4(), memory_id, version, type, scope, workspace_id, user_id, status, content,
                 json.dumps(payload), json.dumps(entities or []), list(areas or []), json.dumps(evidence or []),
                 vector, run_id, agent_id, created_by))
        return str(memory_id)

    def _visible(self, extra: str) -> sql.Composed:
        return self._sql(
            "SELECT " + ", ".join(READ_COLUMNS) + " FROM {memory} WHERE memory_id = %s AND workspace_id = %s "
            "AND (scope = 'workspace' OR user_id = %s)" + extra)

    def active(self, memory_id: uuid.UUID, workspace_id: str, user_id: str) -> dict[str, Any] | None:
        with self.tx() as cur:
            cur.execute(self._visible(" AND status = 'active' ORDER BY version DESC LIMIT 1"),
                        (memory_id, workspace_id, user_id))
            return cur.fetchone()

    def versions(self, memory_id: uuid.UUID, workspace_id: str, user_id: str) -> list[dict[str, Any]]:
        with self.tx() as cur:
            cur.execute(self._visible(" ORDER BY version"), (memory_id, workspace_id, user_id))
            return cur.fetchall()
