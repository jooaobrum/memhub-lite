"""Bootstrap and schema version (checks C3, C4, C5, C11, C12, C13)."""
from __future__ import annotations

import threading

import psycopg
import pytest
from fakes import DuckPool, FakeChatModel, FakeEmbeddings

from memhub_lite import Memory, SchemaError


def _q(dsn, sql, *args):
    with psycopg.connect(dsn, autocommit=True) as conn:
        cur = conn.execute(sql, args)
        return cur.fetchall() if cur.description else []


def _meta(dsn, prefix):
    return dict(_q(dsn, f"SELECT key, value FROM {prefix}_meta"))


def _indexes(dsn, prefix):
    return {r[0]: r[1] for r in _q(dsn, "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = %s",
                                   f"{prefix}_memory")}


def _relations(dsn, prefix):
    return sorted(r[0] for r in _q(dsn, "SELECT relname FROM pg_class WHERE relname LIKE %s", f"{prefix}%"))


def test_bootstrap_creates_tables_indexes_and_version(dsn, prefix, pool, llm, emb, cfg):
    _q(dsn, "CREATE TABLE IF NOT EXISTS other_memory (x int)")
    _q(dsn, "DELETE FROM other_memory")
    _q(dsn, "INSERT INTO other_memory VALUES (7)")
    try:
        Memory(db=pool, llm=llm, embedder=emb, config=cfg)
        tables = {r[0] for r in _q(dsn, "SELECT tablename FROM pg_tables WHERE tablename LIKE %s", f"{prefix}%")}
        assert tables == {f"{prefix}_memory", f"{prefix}_meta"}
        meta = _meta(dsn, prefix)
        assert meta["schema_version"] == 1
        assert meta["embedding_dim"] == 16
        defs = list(_indexes(dsn, prefix).values())
        assert any("USING hnsw" in d and "vector_cosine_ops" in d for d in defs)
        assert any("USING gin (entities)" in d for d in defs)
        assert any("(workspace_id, user_id, status)" in d for d in defs)
        assert any(d.endswith("(memory_id)") for d in defs)
        assert any("UNIQUE" in d and "(memory_id, version)" in d for d in defs)
        assert _q(dsn, "SELECT x FROM other_memory") == [(7,)]
        cols = {r[0] for r in _q(dsn, "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                                 f"{prefix}_memory")}
        assert cols == {"id", "memory_id", "version", "type", "scope", "workspace_id", "user_id", "status", "content",
                        "payload", "entities", "areas", "evidence", "embedding", "run_id", "agent_id", "created_by",
                        "observed_at", "created_at"}
    finally:
        _q(dsn, "DROP TABLE other_memory")


@pytest.mark.parametrize("dims,hnsw", [(2000, True), (2001, False), (3072, False)])
def test_bootstrap_creates_tables_indexes_and_version_hnsw_limit(dims, hnsw, dsn, prefix, pool, llm):
    """HNSW only up to pgvector's 2,000-dimension limit; above it bootstrap, add and get still work (door 3)."""
    mem = Memory(db=pool, llm=llm, embedder=FakeEmbeddings(dims), config={"table_prefix": prefix, "embedding_dim": dims})
    defs = list(_indexes(dsn, prefix).values())
    assert any("USING hnsw" in d for d in defs) is hnsw
    assert len([d for d in defs if "USING gin" in d]) == 1
    m = mem.scope(workspace_id="w", user_id="u", run_id="r")
    assert m.get(m.add("wide vectors").events[0].id).content == "wide vectors"


def test_bootstrap_twice_is_noop(dsn, prefix, pool, llm, emb, cfg):
    mem = Memory(db=pool, llm=llm, embedder=emb, config=cfg)
    mem.scope(workspace_id="w", user_id="u", run_id="r").add("first")
    before = (_q(dsn, f"SELECT count(*) FROM {prefix}_memory"), _meta(dsn, prefix), _relations(dsn, prefix))
    Memory(db=pool, llm=llm, embedder=emb, config=cfg)
    after = (_q(dsn, f"SELECT count(*) FROM {prefix}_memory"), _meta(dsn, prefix), _relations(dsn, prefix))
    assert before == after
    assert after[0] == [(1,)]


def test_concurrent_bootstrap(dsn, prefix, cfg):
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)
    pools = [DuckPool(dsn), DuckPool(dsn)]

    def build(p):
        try:
            barrier.wait()
            Memory(db=p, llm=FakeChatModel(), embedder=FakeEmbeddings(16), config=cfg)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=build, args=(p,)) for p in pools]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for p in pools:
        p.close()
    assert errors == []
    assert _meta(dsn, prefix)["schema_version"] == 1
    assert _q(dsn, "SELECT count(*) FROM pg_tables WHERE tablename = %s", f"{prefix}_memory") == [(1,)]


def test_older_schema_upgraded(dsn, prefix, pool, llm, emb, cfg):
    mem = Memory(db=pool, llm=llm, embedder=emb, config=cfg)
    mid = mem.scope(workspace_id="w", user_id="u", run_id="r").add("kept across upgrade").events[0].id
    _q(dsn, f"ALTER TABLE {prefix}_memory DROP COLUMN evidence")
    _q(dsn, f"UPDATE {prefix}_meta SET value = '0' WHERE key = 'schema_version'")
    mem2 = Memory(db=pool, llm=llm, embedder=emb, config=cfg)
    cols = {r[0] for r in _q(dsn, "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                             f"{prefix}_memory")}
    assert "evidence" in cols
    assert _meta(dsn, prefix)["schema_version"] == 1
    rec = mem2.scope(workspace_id="w", user_id="u", run_id="r").get(mid)
    assert rec.content == "kept across upgrade"
    assert rec.evidence == []


def test_newer_schema_refused(dsn, prefix, pool, llm, emb, cfg):
    Memory(db=pool, llm=llm, embedder=emb, config=cfg)
    gin = next(n for n, d in _indexes(dsn, prefix).items() if "USING gin" in d)
    _q(dsn, f"DROP INDEX {gin}")
    _q(dsn, f"UPDATE {prefix}_meta SET value = '2' WHERE key = 'schema_version'")
    before = _relations(dsn, prefix)
    with pytest.raises(SchemaError) as err:
        Memory(db=pool, llm=llm, embedder=emb, config=cfg)
    msg = str(err.value)
    assert "schema version 2" in msg and "up to version 1" in msg
    assert _meta(dsn, prefix)["schema_version"] == 2
    assert _relations(dsn, prefix) == before
    assert gin not in _indexes(dsn, prefix)


def test_embedding_dim_mismatch(dsn, prefix, pool, llm, cfg):
    Memory(db=pool, llm=llm, embedder=FakeEmbeddings(16), config=cfg)
    Memory(db=pool, llm=llm, embedder=FakeEmbeddings(16), config=cfg)  # same dims: accepted
    with pytest.raises(SchemaError) as err:
        Memory(db=pool, llm=llm, embedder=FakeEmbeddings(1536), config={**cfg, "embedding_dim": 1536})
    msg = str(err.value)
    assert "16-dimension" in msg and "is 1536" in msg
