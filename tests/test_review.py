"""F6 review: the review rule, queue, approve, reject, promote, schema v2 rows (plan .specs/features/review)."""
from __future__ import annotations

import threading
import uuid

import psycopg
import pytest
from seed import machine, seed

from memhub_lite import Forbidden, Memory, NotFound, ValidationError
from memhub_lite.memory import needs_review

TECH = {"workspace_id": "plant-a", "user_id": "tech-42", "run_id": "ticket-881"}
ANNA = {"workspace_id": "plant-a", "user_id": "anna", "run_id": "ticket-900"}
LEAD = {"workspace_id": "plant-a", "user_id": "lead-03", "run_id": "review-1", "roles": ["approver"]}
FIX = {"symptom": "XXX",
       "steps": [{"cause": "DSQPODPO", "action": "IODSQOIDIQ"}, {"cause": "BBBBBB", "action": "9DSIQJDIJ"}],
       "outcome": "solved"}


def rows_of(dsn, prefix, mid):
    with psycopg.connect(dsn) as conn:
        return conn.execute(f"SELECT version, status, reviewed_by, created_by FROM {prefix}_memory "
                            "WHERE memory_id = %s ORDER BY version", (mid,)).fetchall()


# --- S1: one review rule --------------------------------------------------------------------------------------


@pytest.mark.parametrize("type_review,scope,project,expected", [
    (True, "user", "none", True), (False, "workspace", "all", False),
    (None, "workspace", "none", False), (None, "user", "none", False),
    (None, "workspace", "workspace", True), (None, "user", "workspace", False),
    (None, "workspace", "all", True), (None, "user", "all", True),
])
def test_rule_table(type_review, scope, project, expected):
    assert needs_review(type_review, scope, project) is expected


def test_routing_default_workspace(rv):
    m = rv.scope(**TECH)
    cases = [
        (m.add(FIX, type="fix", entities=[machine("P-101")]), "PENDING", "candidate", None),
        (m.add({"key": "seal", "value": "Flowserve"}, type="machine_fact"), "ADD", "active", "auto"),
        (m.add({"key": "shift", "content": "night"}, type="profile"), "ADD", "active", "auto"),
        (m.add("qualified for HV work", type="qualification"), "PENDING", "candidate", None),
        (m.add("seal weeps after dry run", type="known_issue"), "PENDING", "candidate", None),
        (m.add("likes short answers", type="preference"), "ADD", "active", "auto"),
    ]
    for res, event, status, reviewed_by in cases:
        e = res.events[0]
        assert (e.event, e.status) == (event, status)
        assert m.history(e.id)[-1].reviewed_by == reviewed_by


def test_routing_project_none_and_all(make):
    none = make(review="none").scope(**TECH)
    assert none.add("seal weeps", type="known_issue").events[0].status == "active"
    assert none.add(FIX, type="fix").events[0].status == "candidate"  # the type's review wins
    every = make(review="all").scope(**TECH)
    assert every.add("likes short answers", type="preference").events[0].status == "candidate"
    assert every.add({"key": "shift", "content": "day"}, type="profile").events[0].status == "active"


def test_conflict_always_waits(make, dsn, prefix):
    mem = make(review="none")
    mid = seed(mem, "night", type="profile", scope="user", payload={"key": "shift", "content": "night"},
               created_by="user:tech-42")
    e = mem.scope(**TECH).add({"key": "shift", "content": "day"}, type="profile").events[0]
    assert (e.event, e.status, e.id) == ("CONFLICT", "candidate", mid)
    assert [r[:2] for r in rows_of(dsn, prefix, mid)] == [(1, "active"), (2, "candidate")]


def test_update_amends_pending_candidate_instead_of_conflict(rv, dsn, prefix):
    """L17: a person's pending candidate in a keyed slot is amended, never raised as a CONFLICT."""
    mid = seed(rv, "night", type="profile", scope="user", status="candidate",
               payload={"key": "shift", "content": "night"}, created_by="user:tech-42")
    e = rv.scope(**TECH).add({"key": "shift", "content": "day"}, type="profile").events[0]
    assert (e.event, e.status, e.id, e.version) == ("UPDATE", "active", mid, 2)
    assert [r[:2] for r in rows_of(dsn, prefix, mid)] == [(1, "archived"), (2, "active")]


def test_workspace_update_without_review_replaces(rv, dsn, prefix):
    m = rv.scope(**TECH)
    first = m.add({"key": "seal", "value": "Flowserve"}, type="machine_fact", entities=[machine("P-101")]).events[0]
    up = m.add({"key": "seal", "value": "John Crane"}, type="machine_fact", entities=[machine("P-101")]).events[0]
    assert (up.event, up.status, up.id, up.version) == ("UPDATE", "active", first.id, 2)
    assert [r[:3] for r in rows_of(dsn, prefix, first.id)] == [(1, "archived", "auto"), (2, "active", "auto")]


def test_rejected_version_does_not_hide_the_active_one(rv, emb, dsn, prefix):
    mid = seed(rv, "line 2 runs three shifts", type="known_issue")
    seed(rv, "line 2 runs two shifts", type="known_issue", status="rejected", memory_id=mid, version=2)
    e = rv.scope(**TECH).add("line 2 runs three shifts", type="known_issue").events[0]
    assert (e.event, e.id, e.version, e.status) == ("MERGE", mid, 3, "active")


# --- S2: queue ------------------------------------------------------------------------------------------------


def _pending_world(rv):
    tech, anna = rv.scope(**TECH), rv.scope(**ANNA)
    fix = tech.add(FIX, type="fix", entities=[machine("P-101")]).events[0].id
    flag = seed(rv, "P-101 hums at night", status="flag")
    qual = anna.add("qualified for HV work", type="qualification").events[0].id
    slot = seed(rv, "pumps line 2", type="profile", scope="user", payload={"key": "expertise", "content": "pumps line 2"},
                created_by="user:tech-42")
    tech.add({"key": "expertise", "content": "pumps"}, type="profile")  # CONFLICT: a person set the slot
    tech.add({"key": "seal", "value": "Flowserve"}, type="machine_fact")  # active: never queued
    return {"fix": fix, "flag": flag, "qual": qual, "slot": slot}


def test_queue_per_caller(rv):
    ids = _pending_world(rv)
    assert [(r.id, r.status) for r in rv.scope(**TECH).queue()] == [(ids["slot"], "candidate")]
    assert [r.id for r in rv.scope(**LEAD).queue()] == [ids["fix"], ids["flag"], ids["qual"]]
    assert rv.scope(**ANNA).queue() == []


# --- S3: approve ----------------------------------------------------------------------------------------------


def test_approve_in_place(rv, emb, dsn, prefix):
    mid = rv.scope(**TECH).add(FIX, type="fix").events[0].id
    calls = emb.calls
    rec = rv.scope(**LEAD).approve(mid)
    assert (rec.id, rec.version, rec.status, rec.reviewed_by) == (mid, 1, "active", "lead-03")
    assert emb.calls == calls
    assert rv.scope(**TECH).get(mid).version == 1


def test_approve_supersedes_active(rv, dsn, prefix):
    mid = seed(rv, "seal weeps", type="known_issue")
    seed(rv, "seal weeps after dry run", type="known_issue", status="candidate", memory_id=mid, version=2)
    rec = rv.scope(**LEAD).approve(mid)
    assert (rec.version, rec.status) == (2, "active")
    assert [r[:2] for r in rows_of(dsn, prefix, mid)] == [(1, "archived"), (2, "active")]


def test_approve_with_fields(rv, emb, dsn, prefix):
    mid = rv.scope(**TECH).add(FIX, type="fix").events[0].id
    calls = emb.calls
    steps = [FIX["steps"][0], {"cause": "BBBBBB", "action": "9DSIQJDIJ, torque 45 Nm"}]
    rec = rv.scope(**LEAD).approve(mid, fields={"steps": steps})
    assert (rec.version, rec.status, rec.created_by, rec.reviewed_by) == (2, "active", "reviewer:lead-03", "lead-03")
    assert rec.content.endswith("torque 45 Nm")
    assert emb.calls == calls + 1
    hist = rv.scope(**TECH).history(mid)
    assert [(h.version, h.status) for h in hist] == [(1, "archived"), (2, "active")]
    assert hist[0].content.endswith("9DSIQJDIJ")


def test_approve_fields_checked_like_any_write(rv):
    mid = rv.scope(**TECH).add(FIX, type="fix").events[0].id
    with pytest.raises(ValidationError, match="outcome"):
        rv.scope(**LEAD).approve(mid, fields={"outcome": "not tested"})
    assert [(h.version, h.status) for h in rv.scope(**TECH).history(mid)] == [(1, "candidate")]


def test_approve_refuses_key_change(rv, dsn, prefix):
    mid = seed(rv, "seal: Flowserve", type="machine_fact", status="candidate",
               payload={"key": "seal", "value": "Flowserve"})
    with pytest.raises(ValidationError, match="key"):
        rv.scope(**LEAD).approve(mid, fields={"key": "bearing"})
    assert [r[:2] for r in rows_of(dsn, prefix, mid)] == [(1, "candidate")]


def test_approve_archive_proposal(rv, dsn, prefix):
    mid = seed(rv, "seal weeps", type="known_issue")
    seed(rv, "seal weeps", type="known_issue", status="candidate", memory_id=mid, version=2,
         payload={"content": "seal weeps", "_action": "archive"})
    with pytest.raises(ValidationError, match="takes no fields"):
        rv.scope(**LEAD).approve(mid, fields={"content": "x"})
    rec = rv.scope(**LEAD).approve(mid)
    assert (rec.version, rec.status) == (2, "archived")
    assert [r[:2] for r in rows_of(dsn, prefix, mid)] == [(1, "archived"), (2, "archived")]
    with pytest.raises(NotFound):
        rv.scope(**TECH).get(mid)


def test_approve_flag_and_nothing_pending(rv):
    flag = seed(rv, "P-101 hums at night", status="flag")
    with pytest.raises(ValidationError, match="a flag is not a memory: reject it to dismiss it"):
        rv.scope(**LEAD).approve(flag)
    active = seed(rv, "already in force", type="known_issue")
    with pytest.raises(NotFound):
        rv.scope(**LEAD).approve(active)
    with pytest.raises(NotFound):
        rv.scope(**LEAD).approve(str(uuid.uuid4()))


def test_who_may_approve(rv, dsn, prefix):
    ids = _pending_world(rv)
    with pytest.raises(Forbidden, match="'approver'"):
        rv.scope(**TECH).approve(ids["fix"])
    with pytest.raises(Forbidden, match="'approver'"):
        rv.scope(**ANNA).approve(ids["qual"])
    with pytest.raises(NotFound):
        rv.scope(**LEAD).approve(ids["slot"])  # another user's own profile: not the lead's to see
    rec = rv.scope(**TECH).approve(ids["slot"])
    assert (rec.status, rec.content, rec.reviewed_by) == ("active", "pumps", "tech-42")
    assert [r[:2] for r in rows_of(dsn, prefix, ids["slot"])] == [(1, "archived"), (2, "active")]
    assert rv.scope(**LEAD).approve(ids["qual"]).status == "active"


def test_approve_race_leaves_one_active(rv, pool, dsn, prefix):
    mid = rv.scope(**TECH).add(FIX, type="fix").events[0].id
    barrier, out = threading.Barrier(2), []

    def go():
        barrier.wait()
        try:
            out.append(rv.scope(**LEAD).approve(mid).status)
        except NotFound:
            out.append("NotFound")

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(out) == ["NotFound", "active"]
    assert [r[1] for r in rows_of(dsn, prefix, mid)] == ["active"]


# --- S4: reject -----------------------------------------------------------------------------------------------


def test_reject_candidate(rv, emb):
    m = rv.scope(**TECH)
    emb.pinned["P-101 vibrates"] = emb._vec("vibration: 2.1 mm/s")
    mid = rv.scope(**TECH).add("vibration: 2.1 mm/s", type="known_issue").events[0].id
    rec = rv.scope(**LEAD).reject(mid)
    assert (rec.status, rec.reviewed_by) == ("rejected", "lead-03")
    with pytest.raises(NotFound):
        m.get(mid)
    assert m.history(mid)[-1].status == "rejected"
    assert all(h.id != mid for h in m.search("P-101 vibrates"))


def test_reject_keeps_active_below(rv, dsn, prefix):
    mid = seed(rv, "seal weeps", type="known_issue")
    seed(rv, "seal leaks", type="known_issue", status="candidate", memory_id=mid, version=2)
    rv.scope(**LEAD).reject(mid)
    assert [r[:2] for r in rows_of(dsn, prefix, mid)] == [(1, "active"), (2, "rejected")]
    assert rv.scope(**TECH).get(mid).content == "seal weeps"


def test_reject_flag_dismisses(rv, emb):
    flag = seed(rv, "P-101 hums at night", status="flag")
    assert [r.id for r in rv.scope(**LEAD).get_all(status="flag")] == [flag]
    assert rv.scope(**LEAD).reject(flag).status == "archived"
    assert rv.store.rejected("plant-a", "fact", "workspace", None, emb._vec("P-101 hums at night")) == []


def test_rejected_rows_stay_findable(rv, emb):
    mid = rv.scope(**TECH).add("seal weeps", type="known_issue").events[0].id
    rv.scope(**TECH).add("bearing hot", type="known_issue")
    rv.scope(**LEAD).reject(mid)
    rows = rv.store.rejected("plant-a", "known_issue", "workspace", None, emb._vec("seal weeps"))
    assert [(str(r["memory_id"]), round(r["similarity"], 6)) for r in rows] == [(mid, 1.0)]


# --- S5: promote ----------------------------------------------------------------------------------------------


def test_promote_note(rv):
    m = rv.scope(**TECH)
    mid = m.add("P-101 base bolts need 80 Nm", type="note", entities=[machine("P-101")]).events[0].id
    e = m.promote(mid).events[0]
    assert (e.event, e.status, e.scope) == ("PENDING", "candidate", "workspace") and e.id != mid
    team = rv.scope(**LEAD).history(e.id)[-1]
    assert team.entities == [machine("P-101")] and {"kind": "memory", "id": mid} in team.evidence
    assert [(h.status, h.scope) for h in m.history(mid)] == [("active", "user")]
    again = m.promote(mid).events[0]
    assert (again.event, again.id) == ("MERGE", e.id)


def test_promote_refused(rv):
    m = rv.scope(**TECH)
    profile = m.add({"key": "shift", "content": "night"}, type="profile").events[0].id
    with pytest.raises(ValidationError, match="workspace"):
        m.promote(profile)
    anna_note = rv.scope(**ANNA).add("mine", type="note").events[0].id
    with pytest.raises(NotFound):
        m.promote(anna_note)
    team = m.add("team note", type="note", scope="workspace").events[0].id
    with pytest.raises(NotFound):
        m.promote(team)


# --- S6: update and the rule ----------------------------------------------------------------------------------


def test_update_routes_by_rule(rv, dsn, prefix):
    anna = rv.scope(**ANNA)
    qual = anna.add("qualified for HV work", type="qualification").events[0].id
    rv.scope(**LEAD).approve(qual)
    e = anna.update(qual, "qualified for HV and ATEX work").events[0]
    assert (e.event, e.status, e.version) == ("UPDATE", "candidate", 2)
    assert anna.get(qual).version == 1
    pref = anna.add("likes short answers", type="preference").events[0].id
    assert anna.history(pref)[-1].reviewed_by == "auto"
    assert anna.update(pref, "likes bullet points").events[0].status == "active"
    assert anna.get(pref).reviewed_by == "auto"
    issue = seed(rv, "seal weeps", type="known_issue")
    rv.scope(**LEAD).update(issue, "seal weeps after dry run")
    assert rv.scope(**LEAD).get(issue).reviewed_by == "lead-03"


# --- S8: Simulation scenario 3, steps 1-2 and 6-8 -------------------------------------------------------------


def test_scenario_3(pool, llm, emb, cfg, dsn, prefix):
    from conftest import MAINTENANCE_F2 as MAINTENANCE
    mem = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(MAINTENANCE)})
    tech, lead = mem.scope(**TECH), mem.scope(**LEAD)
    p101 = [machine("P-101")]
    m5 = tech.add({**FIX, "symptom": "vibration 7.2 mm/s"}, type="fix", entities=p101).events[0].id
    m6 = tech.add({"key": "model", "value": "Grundfos CR-32"}, type="machine_fact", entities=p101).events[0].id
    m7 = tech.add({"key": "seal", "value": "Flowserve"}, type="machine_fact", entities=p101).events[0].id
    m8 = tech.add({"key": "shift", "content": "night shift"}, type="profile").events[0].id
    m9 = tech.add({"key": "expertise", "content": "pumps, line 2"}, type="profile").events[0].id
    m10 = seed(mem, "vibration: 2.1 mm/s", type="machine_fact", status="candidate", entities=p101,
               payload={"key": "vibration", "value": "2.1 mm/s"})
    for mid in (m5, m6, m7):  # step 1
        assert lead.approve(mid).status == "active"
    assert lead.reject(m10).status == "rejected"  # step 2
    six = tech.update(m9, {"content": "pumps line 2, laser alignment certified"}).events[0]  # step 6
    assert (six.event, six.version, six.status) == ("UPDATE", 2, "active")
    assert tech.get(m9).created_by == "user:tech-42"
    seven = tech.add({"key": "shift", "content": "day shift"}, type="profile").events[0]  # step 7
    assert (seven.event, seven.id, seven.version, seven.status) == ("UPDATE", m8, 2, "active")
    assert [r[1] for r in rows_of(dsn, prefix, m8)] == ["archived", "active"]
    eight = tech.add({"key": "expertise", "content": "pumps"}, type="profile").events[0]  # step 8
    assert (eight.event, eight.id, eight.status) == ("CONFLICT", m9, "candidate")
    assert tech.get(m9).version == 2
    assert [(r.id, r.version) for r in tech.queue()] == [(m9, 3)]
    assert lead.queue() == []
