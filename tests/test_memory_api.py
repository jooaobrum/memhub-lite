"""Memory, scope(), add, get, history (checks C6-C9, C14-C26)."""
from __future__ import annotations

import asyncio
import uuid

import psycopg
import pytest
from fakes import DuckPool, FakeChatModel, FakeEmbeddings

from memhub_lite import ConfigError, Event, Memory, NotFound, Record, ValidationError, WriteResult

IDS = {"workspace_id": "plant-a", "user_id": "tech-42", "run_id": "ticket-881"}
TEXT = "Pump P-101 runs at 7 mm/s"


def _count(dsn, prefix):
    with psycopg.connect(dsn) as conn:
        return conn.execute(f"SELECT count(*) FROM {prefix}_memory").fetchone()[0]


# --- S1: what Memory(...) accepts, and the borrowed db ----------------------------------------------------------


@pytest.mark.parametrize("bad", ["postgresql://u:p@localhost/db", None])
def test_db_type_check_refuses(bad, llm, emb, cfg):
    with pytest.raises(TypeError) as err:
        Memory(db=bad, llm=llm, embedder=emb, config=cfg)
    assert "psycopg.Connection" in str(err.value) and "connection()" in str(err.value)


def test_db_type_check_refuses_async_connection(dsn, llm, emb, cfg):
    aconn = asyncio.run(psycopg.AsyncConnection.connect(dsn))
    try:
        with pytest.raises(TypeError):
            Memory(db=aconn, llm=llm, embedder=emb, config=cfg)
    finally:
        asyncio.run(aconn.close())


def test_db_type_check_accepts_pool_and_connection(dsn, pool, llm, emb, cfg):
    Memory(db=pool, llm=llm, embedder=emb, config=cfg)
    with psycopg.connect(dsn, autocommit=True) as conn:
        Memory(db=conn, llm=llm, embedder=emb, config=cfg)


@pytest.mark.parametrize("arg", ["llm", "embedder"])
def test_model_type_check(arg, pool, llm, emb, cfg):
    kwargs = {"db": pool, "llm": llm, "embedder": emb, "config": cfg, arg: object()}
    with pytest.raises(TypeError) as err:
        Memory(**kwargs)
    assert arg in str(err.value)
    assert pool.checkouts == 0


def test_never_closes_db(dsn, pool, llm, emb, cfg):
    mem = Memory(db=pool, llm=llm, embedder=emb, config=cfg)
    m = mem.scope(**IDS)
    mid = m.add(TEXT).events[0].id
    m.get(mid)
    m.history(mid)
    assert not pool.closed
    with pool.connection() as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)
    assert not hasattr(Memory, "close") and not hasattr(mem, "close")
    with psycopg.connect(dsn, autocommit=True) as conn:
        mc = Memory(db=conn, llm=llm, embedder=emb, config=cfg).scope(**IDS)
        mid = mc.add(TEXT).events[0].id
        mc.get(mid)
        mc.history(mid)
        assert conn.closed is False


def test_borrowed_transaction(dsn, prefix, llm, emb, cfg):
    with psycopg.connect(dsn) as conn:  # not autocommit: the app opens and ends the transaction
        m = Memory(db=conn, llm=llm, embedder=emb, config=cfg).scope(**IDS)
        conn.execute("SELECT 1")  # the app's transaction is open
        m.add("rolled back with the app")
        assert _count(dsn, prefix) == 0
        conn.rollback()
        assert _count(dsn, prefix) == 0
        conn.execute("SELECT 1")
        m.add("committed with the app")
        assert _count(dsn, prefix) == 0
        conn.commit()
        assert _count(dsn, prefix) == 1
    with psycopg.connect(dsn, autocommit=True) as conn:
        Memory(db=conn, llm=llm, embedder=emb, config=cfg).scope(**IDS).add("autocommit")
        assert _count(dsn, prefix) == 2


def test_embed_length_mismatch(dsn, prefix, pool, llm, cfg):
    m = Memory(db=pool, llm=llm, embedder=FakeEmbeddings(dims=8), config=cfg).scope(**IDS)
    with pytest.raises(ConfigError) as err:
        m.add(TEXT)
    assert "8" in str(err.value) and "16" in str(err.value)
    assert _count(dsn, prefix) == 0


# --- S3: add, get, history --------------------------------------------------------------------------------------


def test_add_text_through_scope(dsn, prefix, mem):
    m = mem.scope(workspace_id="plant-a", user_id="tech-42", run_id="ticket-881", agent_id="agent-1")
    res = m.add(TEXT)
    assert isinstance(res, WriteResult)
    assert res.dropped == []
    assert len(res.events) == 1
    ev = res.events[0]
    assert uuid.UUID(ev.id)
    assert ev == Event(id=ev.id, version=1, event="ADD", status="active", type="fact", scope="user", content=TEXT)
    with psycopg.connect(dsn) as conn:
        row = conn.execute(
            f"SELECT memory_id::text, payload, vector_dims(embedding), workspace_id, user_id, run_id, created_by, "
            f"agent_id, status, scope, type, version FROM {prefix}_memory").fetchall()
    assert row == [(ev.id, {"content": TEXT}, 16, "plant-a", "tech-42", "ticket-881", "tech-42", "agent-1",
                    "active", "user", "fact", 1)]


@pytest.mark.parametrize("data", [TEXT, {"content": TEXT}])
def test_add_calls_embedder_once(data, m, llm, emb):
    m.add(data)
    assert emb.calls == 1
    assert llm.calls == 0


def _floats(v):
    return isinstance(v, list) and v and all(isinstance(x, float) for x in v)


def test_no_embedding_returned(m):
    res = m.add(TEXT)
    rec = m.get(res.events[0].id)
    hist = m.history(res.events[0].id)
    for obj in (res, res.events[0], rec, *hist):
        dumped = obj.model_dump()
        stack = [dumped]
        while stack:
            d = stack.pop()
            for k, v in d.items():
                assert k != "embedding"
                assert not _floats(v), k
                if isinstance(v, dict):
                    stack.append(v)
                if isinstance(v, list):
                    stack.extend(x for x in v if isinstance(x, dict))
        assert not hasattr(obj, "embedding")


def test_workspace_add_is_candidate(m):
    ev = m.add(TEXT, scope="workspace").events
    assert [(e.event, e.status, e.scope) for e in ev] == [("PENDING", "candidate", "workspace")]


@pytest.mark.parametrize("data,kw,named", [
    ("", {}, None),
    ("   ", {}, None),
    ({"content": "x", "cause": "y"}, {}, "cause"),
    ([{"role": "user", "content": "hi"}], {}, None),
    (TEXT, {"type": "fix"}, "fix"),
    (TEXT, {"scope": "team"}, "team"),
])
def test_add_input_rule_refused(data, kw, named, dsn, prefix, pool, llm, emb, cfg):
    m = Memory(db=pool, llm=llm, embedder=emb, config=cfg).scope(**IDS)
    before = pool.checkouts
    with pytest.raises(ValidationError) as err:
        m.add(data, **kw)
    if named:
        assert named in str(err.value)
    assert emb.calls == 0
    assert pool.checkouts == before


def test_add_input_rule_accepts_fact(m):
    assert m.add(TEXT, type="fact").events[0].type == "fact"


def test_get_returns_record(m):
    ev = m.add(TEXT).events[0]
    rec = m.get(ev.id)
    assert isinstance(rec, Record)
    assert (rec.id, rec.version, rec.type, rec.scope, rec.status, rec.content, rec.payload) == (
        ev.id, 1, "fact", "user", "active", TEXT, {"content": TEXT})
    assert (rec.entities, rec.areas, rec.evidence) == ([], [], [])
    assert (rec.workspace_id, rec.user_id, rec.run_id, rec.agent_id, rec.created_by) == (
        "plant-a", "tech-42", "ticket-881", "agent-1", "tech-42")
    assert rec.created_at is not None and rec.observed_at is not None


def test_history_orders_versions(mem, m, emb):
    mid = str(uuid.uuid4())
    base = {"memory_id": mid, "type": "fact", "scope": "user", "workspace_id": "plant-a", "user_id": "tech-42",
            "run_id": "ticket-881", "agent_id": None, "created_by": "tech-42"}
    # inserted out of order: the order must come from `version`, not insertion
    mem.store.insert(**base, version=2, status="active", content="v2", payload={"content": "v2"},
                     embedding=emb.embed_query("v2"))
    mem.store.insert(**base, version=1, status="archived", content="v1", payload={"content": "v1"},
                     embedding=emb.embed_query("v1"))
    hist = m.history(mid)
    assert [(r.version, r.status, r.content) for r in hist] == [(1, "archived", "v1"), (2, "active", "v2")]
    assert m.get(mid).version == 2


def test_visibility_rule(mem):
    mine = mem.scope(**IDS)
    other_user = mem.scope(workspace_id="plant-a", user_id="tech-7", run_id="r2")
    other_ws = mem.scope(workspace_id="plant-b", user_id="tech-42", run_id="r3")
    private = other_user.add("tech-7's own note").events[0].id
    elsewhere = other_ws.add("plant-b note").events[0].id
    cases = [str(uuid.uuid4()), "not-a-uuid", elsewhere, private]
    messages = set()
    for mid in cases:
        for call in (mine.get, mine.history):
            with pytest.raises(NotFound) as err:
                call(mid)
            messages.add(str(err.value))
    assert len(messages) == 1
    # another user's workspace-scope active memory in the same workspace is visible
    shared = mem.store.insert(memory_id=str(uuid.uuid4()), version=1, type="fact", scope="workspace",
                              workspace_id="plant-a", user_id="tech-7", run_id="r2", agent_id=None,
                              created_by="tech-7", status="active", content="shared", payload={"content": "shared"},
                              embedding=[0.25] * 16)
    assert mine.get(shared).content == "shared"
    assert [r.content for r in mine.history(shared)] == ["shared"]


def test_get_candidate_not_found(m):
    mid = m.add(TEXT, scope="workspace").events[0].id
    with pytest.raises(NotFound):
        m.get(mid)
    assert [(r.version, r.status) for r in m.history(mid)] == [(1, "candidate")]


# --- S4: required ids -------------------------------------------------------------------------------------------


def test_scope_required_ids(mem):
    with pytest.raises(ValidationError) as err:
        mem.scope(workspace_id="w", user_id="u", run_id=None)
    msg = str(err.value)
    assert "run_id" in msg and "user_id" not in msg and "workspace_id" not in msg
    with pytest.raises(ValidationError) as err:
        mem.scope(workspace_id="w", user_id="  ", run_id="")
    msg = str(err.value)
    assert "user_id" in msg and "run_id" in msg and "workspace_id" not in msg
    with pytest.raises(ValidationError) as err:
        mem.scope(workspace_id=None, user_id="u", run_id="r")
    assert "workspace_id" in str(err.value)
    assert mem.scope(workspace_id="w", user_id=42, run_id="r").add("int id").events[0].id


@pytest.mark.parametrize("missing", ["workspace_id", "user_id", "run_id"])
@pytest.mark.parametrize("method", ["add", "get", "history"])
def test_unscoped_missing_id_no_sql(missing, method, pool, llm, emb, cfg):
    mem = Memory(db=pool, llm=llm, embedder=emb, config=cfg)
    before = pool.checkouts
    ids = {**IDS, missing: None}
    arg = TEXT if method == "add" else str(uuid.uuid4())
    with pytest.raises(ValidationError) as err:
        getattr(mem, method)(arg, **ids)
    assert missing in str(err.value)
    assert pool.checkouts == before
    assert emb.calls == 0


def test_unscoped_equals_scoped(mem):
    # F4: the same text twice for one user is a MERGE, so the unscoped and the scoped write go to two users
    other = {**IDS, "user_id": "tech-43"}
    scoped = mem.scope(**other)
    a = mem.add(TEXT, **IDS)
    b = scoped.add(TEXT)
    assert a.events[0].model_dump(exclude={"id"}) == b.events[0].model_dump(exclude={"id"})
    assert mem.get(b.events[0].id, **other) == scoped.get(b.events[0].id)
    assert mem.history(b.events[0].id, **other) == scoped.history(b.events[0].id)


def test_fake_models_are_the_ported_fakes(llm, emb):
    assert isinstance(llm, FakeChatModel) and isinstance(emb, FakeEmbeddings)


def test_duck_pool_is_used(pool):
    assert isinstance(pool, DuckPool)
