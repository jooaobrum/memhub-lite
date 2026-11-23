"""F4 machine-scoped memory on the real Postgres: entities, reconcile writes, keyed slots, widen (checks C1-C19)."""
from __future__ import annotations

import copy

import psycopg
import pytest
from conftest import MAINTENANCE_F2 as MAINTENANCE
from seed import A42, machine, seed

from memhub_lite import Memory, ValidationError
from memhub_lite.reconcile import Verdict

FIX = {"symptom": "XXX",
       "steps": [{"cause": "DSQPODPO", "action": "IODSQOIDIQ"}, {"cause": "BBBBBB", "action": "9DSIQJDIJ"}],
       "outcome": "solved"}
IMPORT = {"workspace_id": "plant-a", "user_id": "import-bot", "run_id": "import-11-14"}


def wo(*ids):
    return [{"kind": "work_order", "id": i} for i in ids]


@pytest.fixture
def maint(pool, llm, emb, cfg):
    return Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(MAINTENANCE)})


def count(dsn, prefix):
    with psycopg.connect(dsn) as c:
        return c.execute(f"SELECT count(DISTINCT memory_id) FROM {prefix}_memory").fetchone()[0]


# --- S1 -------------------------------------------------------------------------------------------------------


def test_entities_evidence_stored(pm):
    ents = [machine("P-101"), {"type": "part", "id": "6205", "role": "cause"}]
    mid = pm.add("bearing 6205 worn", entities=ents, evidence=wo("WO_9")).events[0].id
    got = pm.get(mid)
    assert got.entities == ents and got.evidence == wo("WO_9")


@pytest.mark.parametrize("entities,named", [
    ([{"type": "line", "id": "L2"}], "'line'"), ([{"type": "machine"}], "entities.0"),
    ([{"type": "machine", "id": ""}], "entities.0"), ("P-101", "entities"),
    ([{"type": "machine", "id": "P-1", "site": "x"}], "entities.0"),
])
def test_entity_rule_refused(pm, pool, emb, entities, named):
    before, calls = pool.checkouts, emb.calls
    with pytest.raises(ValidationError) as err:
        pm.add("x y", entities=entities)
    assert named in str(err.value) and "machine, model, part" in str(err.value)
    assert pool.checkouts == before and emb.calls == calls


@pytest.mark.parametrize("evidence", ["WO_1", [{"kind": "wo"}], [{"kind": "", "id": "1"}], ["WO_1"]])
def test_evidence_rule_refused(pm, pool, emb, evidence):
    before, calls = pool.checkouts, emb.calls
    with pytest.raises(ValidationError) as err:
        pm.add("x y", evidence=evidence)
    assert "evidence" in str(err.value) and pool.checkouts == before and emb.calls == calls


# --- S2 -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("second_run", ["ticket-881", "ticket-999"])
def test_different_machines_stay_apart(plant, dsn, prefix, second_run):
    a = plant.scope(**A42).add("coupling misaligned 0.3 mm", entities=[machine("P-101")]).events[0]
    b = plant.scope(**{**A42, "run_id": second_run}).add("coupling misaligned 0.3 mm",
                                                         entities=[machine("P-102")]).events[0]
    assert (a.event, b.event) == ("ADD", "ADD") and a.id != b.id and count(dsn, prefix) == 2


def test_tag_entities_do_not_separate(pm):
    a = pm.add("seal leak", entities=[machine("P-101"), {"type": "part", "id": "6205"}]).events[0]
    b = pm.add("seal leak", entities=[machine("P-101"), {"type": "part", "id": "6206"}]).events[0]
    assert b.event == "MERGE" and b.id == a.id


def test_no_subject_compared_with_no_subject(pm):
    a = pm.add("seal leak", entities=[machine("P-101")]).events[0]
    b = pm.add("seal leak").events[0]
    c = pm.add("seal leak").events[0]
    assert b.event == "ADD" and b.id != a.id and (c.event, c.id) == ("MERGE", b.id)


def test_fix_on_two_machines_found_from_either(maint, emb):
    m = maint.scope(**IMPORT)
    mid = m.add(FIX, type="fix", entities=[machine("ABC123"), machine("ABC124")], evidence=wo("WO_123", "WO_124"))
    mid = mid.events[0].id
    with psycopg.connect(maint.store.db.dsn, autocommit=True) as c:  # approved by hand (F6)
        c.execute(f"UPDATE {maint.settings.table_prefix}_memory SET status = 'active' WHERE memory_id = %s", (mid,))
    emb.pinned["XXX"] = emb._vec("XXX -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ")  # the fix's own vector
    for one in ("ABC123", "ABC124"):
        assert [h.id for h in m.search("XXX", filters={"entities": machine(one)})] == [mid]
    assert m.search("XXX", filters={"entities": machine("ABC125")}) == []


# --- S3 -------------------------------------------------------------------------------------------------------


def test_duplicate_merges_evidence_only(maint, dsn, prefix):
    m = maint.scope(**IMPORT)
    first = m.add(FIX, type="fix", entities=[machine("ABC123"), machine("ABC124")],
                  evidence=wo("WO_123", "WO_124")).events[0]
    assert (first.event, first.status) == ("PENDING", "candidate")
    again = m.add(copy.deepcopy(FIX), type="fix", entities=[machine("ABC123")], evidence=wo("WO_130")).events[0]
    assert (again.event, again.status, again.version, again.id) == ("MERGE", "candidate", 2, first.id)
    v1, v2 = m.history(first.id)
    assert [e["id"] for e in v2.evidence] == ["WO_123", "WO_124", "WO_130"]
    assert [e["id"] for e in v2.entities] == ["ABC123", "ABC124"]
    assert (v2.content, v2.payload, v2.status) == (v1.content, v1.payload, "candidate") and v1.status == "archived"
    m.add(copy.deepcopy(FIX), type="fix", entities=[machine("ABC123")], evidence=wo("WO_130"))
    assert [e["id"] for e in m.history(first.id)[-1].evidence] == ["WO_123", "WO_124", "WO_130"]


def test_duplicate_by_similarity_keeps_content(plant, emb):
    emb.pinned["pump P-101 seal leaks"] = emb.axis()
    emb.pinned["P-101 pump: the seal leaks"] = emb.at(0.95)
    m = plant.scope(**A42)
    a = m.add("pump P-101 seal leaks", entities=[machine("P-101")]).events[0]
    b = m.add("P-101 pump: the seal leaks", entities=[machine("P-101")]).events[0]
    assert (b.event, b.id, b.content) == ("MERGE", a.id, "pump P-101 seal leaks")
    assert m.get(a.id).content == "pump P-101 seal leaks"


def test_same_run_superset_adds_subjects(maint):
    m = maint.scope(**IMPORT)
    a = m.add(FIX, type="fix", entities=[machine("ABC123")], evidence=wo("WO_1")).events[0]
    b = m.add(copy.deepcopy(FIX), type="fix", entities=[machine("ABC123"), machine("ABC124")],
              evidence=wo("WO_2")).events[0]
    assert (b.event, b.id) == ("MERGE", a.id)
    assert [e["id"] for e in m.history(a.id)[-1].entities] == ["ABC123", "ABC124"]


def test_different_run_overlap_not_compared(maint):
    a = maint.scope(**IMPORT).add(FIX, type="fix", entities=[machine("ABC123"), machine("ABC124")]).events[0]
    b = maint.scope(**{**IMPORT, "run_id": "import-12-01"}).add(copy.deepcopy(FIX), type="fix",
                                                                 entities=[machine("ABC123")]).events[0]
    assert (b.event, b.status) == ("PENDING", "candidate") and b.id != a.id


@pytest.mark.parametrize("verdict,event", [("same", "MERGE"), ("updates", "UPDATE"), ("unrelated", "ADD")])
def test_judge_band(plant, emb, llm, verdict, event):
    emb.pinned["night shift on pumps"] = emb.axis()
    emb.pinned["works nights on the pump line"] = emb.at(0.85)
    m = plant.scope(**A42)
    a = m.add("night shift on pumps").events[0]
    llm.queue.append(Verdict(verdict=verdict))
    calls = llm.calls
    b = m.add("works nights on the pump line").events[0]
    assert b.event == event and llm.queue == [] and llm.calls > calls
    assert (b.id == a.id) is (event != "ADD")


def test_judge_not_called_below_band(plant, emb, llm):
    emb.pinned["night shift on pumps"] = emb.axis()
    emb.pinned["likes coffee"] = emb.at(0.79)
    m = plant.scope(**A42)
    m.add("night shift on pumps")
    calls = llm.calls
    assert m.add("likes coffee").events[0].event == "ADD" and llm.calls == calls


def test_update_routing(plant, emb, llm):
    emb.pinned["night shift on pumps"] = emb.axis()
    emb.pinned["day shift on pumps now"] = emb.at(0.85)
    m = plant.scope(**A42)
    mine = m.add("night shift on pumps").events[0]
    llm.queue.append(Verdict(verdict="updates"))
    up = m.add("day shift on pumps now").events[0]
    assert (up.event, up.status, up.version) == ("UPDATE", "active", 2)
    assert [r.status for r in m.history(mine.id)] == ["archived", "active"]
    # workspace scope: the change waits as a candidate above the active version
    shared = seed(plant, "line 2 runs three shifts", sim=1.0, run_id="ticket-881")
    emb.pinned["line 2 runs three shifts"] = emb.axis()
    emb.pinned["line 2 now runs two shifts"] = emb.at(0.85)
    llm.queue.append(Verdict(verdict="updates"))
    ws = m.add("line 2 now runs two shifts", scope="workspace").events[0]
    assert (ws.event, ws.status, ws.id) == ("UPDATE", "candidate", shared)
    assert [r.status for r in m.history(shared)] == ["active", "candidate"]
    assert m.get(shared).content == "line 2 runs three shifts"


# --- S4 -------------------------------------------------------------------------------------------------------


def test_keyed_slots_per_machine(maint):
    m = maint.scope(**IMPORT)
    a = m.add({"key": "seal", "value": "John Crane T21"}, type="machine_fact", entities=[machine("P-101")]).events[0]
    b = m.add({"key": "seal", "value": "John Crane T21"}, type="machine_fact", entities=[machine("P-102")]).events[0]
    assert (a.event, b.event) == ("PENDING", "PENDING") and a.id != b.id


def test_keyed_slot_merge_and_update(maint, llm):
    m = maint.scope(**{**A42, "run_id": "ticket-881"})
    a = m.add({"key": "shift", "content": "night shift"}, type="profile").events[0]
    same = m.add({"key": "shift", "content": "night shift"}, type="profile").events[0]
    calls = llm.calls
    day = maint.scope(**{**A42, "run_id": "ticket-910"}).add({"key": "shift", "content": "day shift"},
                                                             type="profile").events[0]
    assert (a.event, same.event, same.id) == ("ADD", "MERGE", a.id)
    assert (day.event, day.status, day.id, day.version) == ("UPDATE", "active", a.id, 3)
    assert [r.status for r in m.history(a.id)] == ["archived", "archived", "active"] and llm.calls == calls


def test_person_slot_conflict(maint):
    m = maint.scope(**A42)
    m9 = m.add({"key": "expertise", "content": "pumps, line 2"}, type="profile").events[0].id
    m.update(m9, {"content": "pumps line 2, laser alignment certified"})
    ev = maint.scope(**{**A42, "run_id": "ticket-910"}).add({"key": "expertise", "content": "pumps"},
                                                            type="profile").events[0]
    assert (ev.event, ev.status, ev.id, ev.version) == ("CONFLICT", "candidate", m9, 3)
    assert m.get(m9).content == "pumps line 2, laser alignment certified" and m.get(m9).version == 2
    assert [r.status for r in m.history(m9)] == ["archived", "active", "candidate"]


def test_update_marks_person(pm):
    mid = pm.add("x y z").events[0].id
    pm.update(mid, "x y z w")
    assert [r.created_by for r in pm.history(mid)] == ["tech-42", "user:tech-42"]


# --- S5 -------------------------------------------------------------------------------------------------------


MODEL = {"type": "model", "id": "grundfos-cr-32"}


def test_widen_tiers(plant, emb):
    emb.pinned["what fixed it"] = emb.axis()
    fix = seed(plant, "coupling realigned", sim=0.5, entities=[machine("P-101")])
    model_fact = seed(plant, "model: Grundfos CR-32", sim=0.4, entities=[machine("P-101"), MODEL])
    model_only = seed(plant, "CR-32 seals wear at 8000 h", sim=0.95, entities=[MODEL])
    general = seed(plant, "check alignment after motor swaps", sim=0.99)
    other = seed(plant, "P-102 bearing", sim=0.99, entities=[machine("P-102")])
    hits = plant.scope(**A42).search("what fixed it", widen=True, top_k=10,
                                     filters={"entities": [machine("P-101")]})
    assert [(h.id, h.tier) for h in hits] == [(fix, "subject"), (model_fact, "subject"), (model_only, "broader"),
                                              (general, "general")]
    assert other not in [h.id for h in hits]


def test_widen_cut_at_top_k(plant, emb):
    emb.pinned["q"] = emb.axis()
    seed(plant, "on P-101", sim=0.5, entities=[machine("P-101")])
    seed(plant, "general", sim=0.99)
    assert [h.tier for h in plant.scope(**A42).search("q", widen=True, top_k=1,
                                                      filters={"entities": machine("P-101")})] == ["subject"]


@pytest.mark.parametrize("filters", [None, {"types": ["fact"]}, {"AND": [{"entities": machine("P-101")}]},
                                     {"entities": machine("P-101"), "OR": [{"types": ["fact"]}]}])
def test_widen_rules(pm, pool, emb, filters):
    before, calls = pool.checkouts, emb.calls
    with pytest.raises(ValidationError) as err:
        pm.search("q", widen=True, filters=filters)
    assert "widen" in str(err.value) and pool.checkouts == before and emb.calls == calls


def test_no_widen_tier_none(plant, emb):
    emb.pinned["q"] = emb.axis()
    seed(plant, "on P-101", sim=0.5, entities=[machine("P-101")])
    hits = plant.scope(**A42).search("q", filters={"entities": machine("P-101")})
    assert hits and all(h.tier is None for h in hits)


def test_update_over_pending_candidate(plant, emb, llm):
    """AD-018: an UPDATE of a candidate nobody approved replaces it: v2 candidate, v1 archived."""
    emb.pinned["line 2 runs three shifts"] = emb.axis()
    emb.pinned["line 2 now runs two shifts"] = emb.at(0.85)
    m = plant.scope(**A42)
    first = m.add("line 2 runs three shifts", scope="workspace").events[0]
    assert first.status == "candidate"
    llm.queue.append(Verdict(verdict="updates"))
    up = m.add("line 2 now runs two shifts", scope="workspace").events[0]
    assert (up.event, up.status, up.id, up.version) == ("UPDATE", "candidate", first.id, 2)
    assert [r.status for r in m.history(first.id)] == ["archived", "candidate"]
