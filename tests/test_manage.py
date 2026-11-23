"""F3 get_all, update, delete, delete_all and the public surface (checks C24-C38, C44)."""
from __future__ import annotations

import threading
import uuid

import psycopg
import pytest
from conftest import MAINTENANCE_F2 as MAINTENANCE
from seed import A42, machine, seed

import memhub_lite
from memhub_lite import Forbidden, MemhubError, Memory, NotFound, ValidationError

FIX = {"symptom": "XXX",
       "steps": [{"cause": "DSQPODPO", "action": "IODSQOIDIQ"}, {"cause": "BBBBBB", "action": "9DSIQJDIJ"}],
       "outcome": "solved"}
LEAD = {**A42, "roles": ["approver"]}


def rows_of(dsn, prefix, mid):
    with psycopg.connect(dsn) as conn:
        return conn.execute(f"SELECT version, status, created_by, run_id FROM {prefix}_memory WHERE memory_id = %s "
                            "ORDER BY version", (mid,)).fetchall()


@pytest.fixture
def maint(pool, llm, emb, cfg):
    return Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(MAINTENANCE)})


# --- S4 -------------------------------------------------------------------------------------------------------


def test_get_all_lists_visible_active(plant, pm, emb, llm):
    old = seed(plant, "first")
    new = seed(plant, "second", scope="user")
    seed(plant, "tech-17 private", scope="user", user_id="tech-17")
    seed(plant, "other plant", workspace_id="plant-b")
    seed(plant, "waiting", status="candidate")
    calls, chats = emb.calls, llm.calls
    got = pm.get_all()
    assert [r.id for r in got] == [new, old]
    assert emb.calls == calls and llm.calls == chats


def test_get_all_status(plant, pm, pool):
    cand = seed(plant, "waiting", status="candidate")
    rej = seed(plant, "no", status="rejected")
    upd = pm.add("night shift").events[0].id
    pm.update(upd, "night shift, pumps line 2")
    gone = pm.add("to delete").events[0].id
    pm.delete(gone)
    assert [r.id for r in pm.get_all()].count(upd) == 1
    assert upd not in [r.id for r in pm.get_all(status="archived")]
    assert [r.id for r in pm.get_all(status="archived")] == [gone]
    assert gone not in [r.id for r in pm.get_all()]
    assert [r.id for r in pm.get_all(status="candidate")] == [cand]
    assert [r.id for r in pm.get_all(status="rejected")] == [rej]
    assert {upd, gone, cand, rej} <= {r.id for r in pm.get_all(status=None)}
    before = pool.checkouts
    with pytest.raises(ValidationError):
        pm.get_all(status="deleted")
    assert pool.checkouts == before


def test_get_all_filters(plant, pm):
    fix = seed(plant, "a fix", type="fix", entities=[machine("P-101")])
    seed(plant, "a fact", entities=[machine("P-102")])
    assert [r.id for r in pm.get_all(types=["fix"])] == [fix]
    assert [r.id for r in pm.get_all(filters={"entities": machine("P-101")})] == [fix]
    with pytest.raises(ValidationError):
        pm.get_all(types=["fix"], filters={"types": ["fix"]})


# --- S5 -------------------------------------------------------------------------------------------------------


def test_update_own_user_memory(plant, pm, emb):
    mid = pm.add("night shift").events[0].id
    calls = emb.calls
    res = pm.update(mid, "night shift, pumps line 2")
    ev = res.events[0]
    assert (ev.event, ev.status, ev.version, ev.content) == ("UPDATE", "active", 2, "night shift, pumps line 2")
    assert pm.get(mid).version == 2
    assert [(r.version, r.status) for r in pm.history(mid)] == [(1, "archived"), (2, "active")]
    assert emb.calls == calls + 1


def test_update_merges_fields(maint):
    lead = maint.scope(**LEAD)
    mid = lead.add(FIX, type="fix").events[0].id
    _activate(maint, mid)  # the fix waits as a candidate; F6 approve would make it active
    ev = lead.update(mid, {"symptom": "P-101 vibrates at 7 mm/s"}).events[0]
    assert ev.content == "P-101 vibrates at 7 mm/s -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ"
    got = lead.get(mid).payload
    assert got["steps"] == FIX["steps"] and got["outcome"] == "solved"


def test_update_text_sets_content(pm):
    mid = pm.add("night shift").events[0].id
    assert pm.update(mid, "day shift").events[0].content == "day shift"
    assert pm.get(mid).payload == {"content": "day shift"}


def _activate(mem, mid):
    """Approve by hand (F6 is not built yet): every version of `mid` becomes active."""
    with psycopg.connect(mem.store.db.dsn, autocommit=True) as c:
        c.execute(f"UPDATE {mem.settings.table_prefix}_memory SET status = 'active' WHERE memory_id = %s", (mid,))


@pytest.mark.parametrize("fields,named", [({"outcome": "not solved"}, "outcome"), ({"note": "x"}, "note")])
def test_update_refusals(maint, emb, fields, named):
    lead = maint.scope(**LEAD)
    mid = lead.add(FIX, type="fix").events[0].id
    _activate(maint, mid)
    before, calls = lead.history(mid), emb.calls
    with pytest.raises(ValidationError) as err:
        lead.update(mid, fields)
    assert named in str(err.value) and emb.calls == calls and lead.history(mid) == before


def test_update_refusals_keyed(maint, emb):
    lead = maint.scope(**LEAD)
    mid = lead.add({"key": "seal", "value": "John Crane T21"}, type="machine_fact").events[0].id
    _activate(maint, mid)
    before, calls = lead.history(mid), emb.calls
    with pytest.raises(ValidationError) as err:
        lead.update(mid, {"key": "bearing"})
    assert "key" in str(err.value) and emb.calls == calls and lead.history(mid) == before
    assert lead.update(mid, {"key": " Seal ", "value": "Flowserve"}).events[0].content == "seal: Flowserve"


def test_update_carries_fields(plant, dsn, prefix):
    mid = seed(plant, "night shift", scope="user", entities=[machine("P-101")], areas=["pumps"], run_id="old-run")
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute(f"UPDATE {prefix}_memory SET evidence = '[{{\"kind\": \"wo\", \"id\": \"WO_1\"}}]', "
                  "observed_at = '2026-01-02T03:04:05Z' WHERE memory_id = %s", (mid,))
    m = plant.scope(workspace_id="plant-a", user_id="tech-42", run_id="ui-7", agent_id="agent-9")
    m.update(mid, "day shift")
    v1, v2 = m.history(mid)
    for col in ("type", "scope", "entities", "areas", "evidence", "observed_at"):
        assert getattr(v2, col) == getattr(v1, col), col
    assert (v2.created_by, v2.run_id, v2.agent_id) == ("user:tech-42", "ui-7", "agent-9")


def test_update_workspace_needs_approver(plant, pool, llm, emb, cfg, prefix, dsn):
    mid = seed(plant, "shared fact")
    ok = plant.scope(**LEAD).update(mid, "shared fact v2").events[0]
    assert (ok.event, ok.status) == ("UPDATE", "active")
    tech = plant.scope(**{**A42, "roles": ["technician"]})
    before, calls = tech.history(mid), emb.calls
    with pytest.raises(Forbidden) as err:
        tech.update(mid, "x")
    assert "'approver'" in str(err.value) and emb.calls == calls and tech.history(mid) == before
    from seed import PLANT
    lead_cfg = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(PLANT),
                                                                "roles": {"approve": "maintenance_lead"}})
    with pytest.raises(Forbidden) as err:
        lead_cfg.scope(**LEAD).update(mid, "x")
    assert "maintenance_lead" in str(err.value)


def test_update_not_found(plant, pm):
    cases = [seed(plant, "tech-17's", scope="user", user_id="tech-17"), seed(plant, "b", workspace_id="plant-b"),
             str(uuid.uuid4()), "not-a-uuid", seed(plant, "cand", status="candidate"),
             seed(plant, "old", status="archived")]
    for mid in cases:
        with pytest.raises(NotFound):
            plant.scope(**LEAD).update(mid, "x")


def test_concurrent_updates(maint):
    lead = maint.scope(**LEAD)
    mid = lead.add({"symptom": "S", "steps": [{"cause": "c", "action": "a"}], "outcome": "solved"},
                   type="fix").events[0].id
    _activate(maint, mid)
    barrier = threading.Barrier(2)
    real = maint.store.versions

    def synced(*a, **k):  # both threads read version 1 before either writes
        out = real(*a, **k)
        if threading.current_thread().name.startswith("upd"):
            try:
                barrier.wait(timeout=5)
            except threading.BrokenBarrierError:
                pass
        return out

    maint.store.versions = synced
    errors = []
    work = [{"symptom": "S2"}, {"steps": [{"cause": "c2", "action": "a2"}]}]
    threads = [threading.Thread(target=lambda f=f: _try(lambda: lead.update(mid, f), errors), name=f"upd{i}")
               for i, f in enumerate(work)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    maint.store.versions = real
    assert errors == []
    hist = lead.history(mid)
    assert [r.version for r in hist] == [1, 2, 3] and [r.status for r in hist].count("active") == 1
    assert hist[-1].payload["symptom"] == "S2" and hist[-1].payload["steps"] == [{"cause": "c2", "action": "a2"}]


def _try(fn, errors):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        errors.append(exc)


# --- S6 -------------------------------------------------------------------------------------------------------


def test_soft_delete_archives(pm, emb):
    mid = pm.add("to archive").events[0].id
    calls = emb.calls
    assert pm.delete(mid) is None
    assert emb.calls == calls
    with pytest.raises(NotFound):
        pm.get(mid)
    hist = pm.history(mid)
    assert [(r.version, r.status) for r in hist] == [(1, "archived")]
    emb.pinned["to archive"] = emb._vec("to archive")
    assert mid not in [h.id for h in pm.search("to archive")] and mid not in [r.id for r in pm.get_all()]


@pytest.mark.parametrize("status", ["active", "archived", "candidate"])
def test_hard_delete(plant, dsn, prefix, status):
    mid = seed(plant, "erase me", status=status)
    seed(plant, "erase me v2", status=status, memory_id=mid, version=2)
    lead = plant.scope(**LEAD)
    lead.delete(mid, hard=True)
    with pytest.raises(NotFound):
        lead.history(mid)
    assert rows_of(dsn, prefix, mid) == []


def test_delete_permissions(plant, pm):
    shared = seed(plant, "shared")
    with pytest.raises(Forbidden):
        pm.delete(shared)
    assert pm.get(shared).status == "active"
    with pytest.raises(NotFound):
        pm.delete(seed(plant, "theirs", scope="user", user_id="tech-17"))
    with pytest.raises(NotFound):
        pm.delete(seed(plant, "old", scope="user", status="archived"))


def test_delete_all_erases_user_rows(plant, dsn, prefix):
    t17 = {"workspace_id": "plant-a", "user_id": "tech-17", "run_id": "ticket-902"}
    m12 = seed(plant, "I mostly work on compressors", scope="user", user_id="tech-17", run_id="ticket-902")
    seed(plant, "old m12", scope="user", user_id="tech-17", status="archived", memory_id=m12, version=2)
    seed(plant, "tech-17 candidate", scope="user", user_id="tech-17", status="candidate")
    keep = [seed(plant, "tech-42's", scope="user"),
            seed(plant, "tech-17 in plant-b", scope="user", user_id="tech-17", workspace_id="plant-b"),
            seed(plant, "M11 fix on P-102", user_id="tech-17", status="candidate", run_id="ticket-902"),
            seed(plant, "active shared by tech-17", user_id="tech-17", run_id="ticket-902")]
    assert plant.scope(**t17).delete_all() == 2
    assert rows_of(dsn, prefix, m12) == []
    for mid in keep:
        assert rows_of(dsn, prefix, mid), mid
    for mid in keep[2:]:
        assert rows_of(dsn, prefix, mid)[0][2:] == ("tech-17", "ticket-902")


def test_delete_all_no_role_and_empty(plant):
    seed(plant, "mine", scope="user", user_id="tech-9")
    m = plant.scope(workspace_id="plant-a", user_id="tech-9", run_id="r", roles=())
    assert m.delete_all() == 1
    assert m.delete_all() == 0


# --- S8 -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("call", [
    lambda mem: mem.search("x", workspace_id="w", user_id="u"),
    lambda mem: mem.get_all(workspace_id="w", user_id="u"),
    lambda mem: mem.update(str(uuid.uuid4()), "x", workspace_id="w", user_id="u"),
    lambda mem: mem.delete(str(uuid.uuid4()), workspace_id="w", user_id="u"),
    lambda mem: mem.delete_all(workspace_id="w", user_id="u"),
])
def test_public_surface(plant, pool, call):
    assert {"Hit", "Forbidden"} <= set(memhub_lite.__all__)
    assert issubclass(Forbidden, MemhubError) and issubclass(Forbidden, PermissionError)
    scoped = plant.scope(**A42)
    for name in ("search", "get_all", "update", "delete", "delete_all"):
        assert callable(getattr(scoped, name))
    before = pool.checkouts
    with pytest.raises(ValidationError) as err:
        call(plant)
    assert "run_id" in str(err.value) and pool.checkouts == before
