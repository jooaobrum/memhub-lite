"""F7 `propose`: waits, approve=, rejected repeats refused, correcting your own candidate (plan .specs/features/agent-integration)."""
from __future__ import annotations

import json

import pytest
from seed import machine
from test_review import ANNA, FIX, LEAD, TECH

from memhub_lite import Forbidden, NotFound, ValidationError

P101, P102 = [machine("P-101")], [machine("P-102")]
VIB = {"key": "bearing", "value": "vibration 2.1 mm/s"}


# --- S1: a proposal waits -------------------------------------------------------------------------------------


def test_proposal_waits_whatever_the_rule(rv):
    m = rv.scope(**TECH)
    assert m.add({"key": "seal", "value": "Flowserve"}, type="machine_fact", entities=P101).events[0].status == "active"
    e = m.propose("machine_fact", {"key": "model", "value": "CR-32"}, entities=P101).events[0]
    assert (e.event, e.status) == ("PENDING", "candidate")
    assert m.history(e.id)[-1].reviewed_by is None


def test_proposal_still_reconciles(rv):
    m = rv.scope(**TECH)
    first = m.add({"key": "seal", "value": "Flowserve"}, type="machine_fact", entities=P101).events[0]
    same = m.propose("machine_fact", {"key": "seal", "value": "Flowserve"}, entities=P101).events[0]
    assert (same.event, same.id, same.status) == ("MERGE", first.id, "active")


def test_approve_true(rv):
    e = rv.scope(**LEAD).propose("fix", FIX, entities=P101, approve=True).events[0]
    assert (e.event, e.status) == ("ADD", "active")
    assert rv.scope(**LEAD).get(e.id).reviewed_by == "lead-03"
    pref = rv.scope(**ANNA).propose("preference", "likes short answers", approve=True).events[0]
    assert pref.status == "active"  # the owner may approve a user type that does not require review


def test_approve_true_needs_the_role(rv, pool, emb):
    before, calls = pool.checkouts, emb.calls
    with pytest.raises(Forbidden, match="'approver'"):
        rv.scope(**TECH).propose("fix", FIX, approve=True)
    with pytest.raises(Forbidden, match="'approver'"):
        rv.scope(**ANNA).propose("qualification", "HV work", approve=True)
    assert (pool.checkouts, emb.calls) == (before, calls)


def test_fields_checked_first(rv, pool, emb):
    before, calls = pool.checkouts, emb.calls
    with pytest.raises(ValidationError, match="outcome"):
        rv.scope(**TECH).propose("fix", {**FIX, "outcome": "not tested"})
    with pytest.raises(ValidationError, match="unknown type"):
        rv.scope(**TECH).propose("nope", {"content": "x"})
    assert (pool.checkouts, emb.calls) == (before, calls)


# --- S2: rejected proposals are refused -----------------------------------------------------------------------


def test_rejected_repeat_refused(rv, emb, llm):
    m = rv.scope(**TECH)
    mid = m.propose("machine_fact", VIB, entities=P101).events[0].id
    rv.scope(**LEAD).reject(mid)
    calls = emb.calls
    res = m.propose("machine_fact", VIB, entities=P101)
    assert res.events == []
    assert [d.reason for d in res.dropped] == [f"rejected: a reviewer rejected this before (#{mid})"]
    assert json.loads(res.dropped[0].content) == VIB
    assert emb.calls == calls + 1 and llm.invokes == 0
    assert m.propose("machine_fact", VIB, entities=P102).events[0].event == "PENDING"  # other subjects


def test_rejected_close_by_similarity(rv, emb):
    emb.pinned["seal weeps after a dry run"] = emb.axis()
    emb.pinned["seal weeps after dry running"] = emb.at(0.95)
    emb.pinned["seal weeps sometimes"] = emb.at(0.5)
    m = rv.scope(**TECH)
    mid = m.propose("known_issue", "seal weeps after a dry run").events[0].id
    rv.scope(**LEAD).reject(mid)
    assert m.propose("known_issue", "seal weeps after dry running").dropped[0].reason.startswith("rejected: ")
    assert m.propose("known_issue", "seal weeps sometimes").events[0].event == "PENDING"


def test_user_requested_overrides(rv):
    m = rv.scope(**TECH)
    mid = m.propose("machine_fact", VIB, entities=P101).events[0].id
    rv.scope(**LEAD).reject(mid)
    e = m.propose("machine_fact", VIB, entities=P101, user_requested=True).events[0]
    assert (e.event, e.status) == ("PENDING", "candidate") and e.id != mid


def test_dismissed_flag_never_refuses(rv):
    from seed import seed
    flag = seed(rv, "seal weeps", type="known_issue", status="flag")
    rv.scope(**LEAD).reject(flag)
    assert rv.scope(**TECH).propose("known_issue", "seal weeps").events[0].event == "PENDING"


# --- S3: correct your own pending candidate -------------------------------------------------------------------


def test_correct_own_candidate(rv):
    m = rv.scope(**TECH)
    mid = m.propose("known_issue", "seal weeps").events[0].id
    e = m.propose("known_issue", "seal weeps after a dry run", memory_id=mid).events[0]
    assert (e.event, e.id, e.version, e.status) == ("UPDATE", mid, 2, "candidate")
    assert [(h.version, h.status) for h in m.history(mid)] == [(1, "archived"), (2, "candidate")]
    assert [r.content for r in rv.scope(**LEAD).queue()] == ["seal weeps after a dry run"]


def test_correct_refused(rv):
    tech = rv.scope(**TECH)
    other = rv.scope(**{**TECH, "user_id": "tech-17"}).propose("known_issue", "theirs").events[0].id
    with pytest.raises(NotFound):
        tech.propose("known_issue", "mine now", memory_id=other)
    active = tech.add({"key": "seal", "value": "Flowserve"}, type="machine_fact").events[0].id
    with pytest.raises(ValidationError, match="only a pending candidate can be corrected"):
        tech.propose("machine_fact", {"key": "seal", "value": "John Crane"}, memory_id=active)
