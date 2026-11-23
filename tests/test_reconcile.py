"""F4 reconcile decisions with plain rows, no database (checks C4-C6, C8-C11, C13-C15 at the rule level)."""
from __future__ import annotations

import pytest
from fakes import FakeChatModel

from memhub_lite.reconcile import New, Verdict, decide, merge_evidence

ISO = ["machine", "model"]
DUP, BAND = 0.92, (0.80, 0.92)


def m(i):
    return {"type": "machine", "id": i}


def row(content="fix A", sim=0.5, entities=(), run="r1", key=None, created_by="tech-42", mid="M1", status="active"):
    return {"memory_id": mid, "content": content, "similarity": sim, "entities": list(entities), "run_id": run,
            "payload": {"key": key} if key else {"content": content}, "created_by": created_by, "status": status}


def new(content="fix A", entities=(), run="r1", keyed=False, key=None):
    return New("fix", content, {"key": key} if key else {"content": content}, list(entities), run, keyed=keyed)


def go(n, peers, judge=None):
    return decide(n, peers, isolated=ISO, duplicate=DUP, judge_band=BAND, judge=judge)


def test_rule_different_machines_never_compared():
    d = go(new(entities=[m("P-102")]), [row(entities=[m("P-101")], sim=1.0)])
    assert d.action == "add"
    d = go(new(entities=[m("P-102")], run="r2"), [row(entities=[m("P-101")], sim=1.0)])
    assert d.action == "add"


def test_rule_tag_entities_do_not_separate():
    tag = {"type": "part", "id": "6205"}
    d = go(new(entities=[m("P-101"), tag]), [row(entities=[m("P-101")])])
    assert d.action == "merge" and d.entities == [m("P-101"), tag]


def test_rule_no_subject_only_with_no_subject():
    assert go(new(), [row(entities=[m("P-101")], sim=1.0)]).action == "add"
    assert go(new(), [row(sim=1.0)]).action == "merge"


@pytest.mark.parametrize("peer_set,new_set,run,action,kept", [
    (["ABC123", "ABC124"], ["ABC123"], "r1", "merge", ["ABC123", "ABC124"]),  # subset, same run: set kept
    (["ABC123"], ["ABC123", "ABC124"], "r1", "merge", ["ABC123", "ABC124"]),  # superset, same run: machine added
    (["ABC123", "ABC124"], ["ABC123"], "r2", "add", ["ABC123"]),  # overlap across runs: not compared
    (["ABC123"], ["ABC123"], "r2", "merge", ["ABC123"]),  # same set across runs: compared
])
def test_rule_overlap_only_in_one_run(peer_set, new_set, run, action, kept):
    d = go(new(content="other words", entities=[m(i) for i in new_set], run=run),
           [row(sim=0.97, entities=[m(i) for i in peer_set])])
    assert d.action == action and [e["id"] for e in d.entities] == kept


def test_rule_same_text_and_duplicate_threshold():
    assert go(new("FIX  a"), [row("fix A", sim=0.1)]).action == "merge"  # same text, whitespace and case ignored
    assert go(new("other"), [row(sim=0.92)]).action == "merge"  # at the threshold: >=
    assert go(new("other"), [row(sim=0.79)]).action == "add"


@pytest.mark.parametrize("verdict,action", [("same", "merge"), ("updates", "update"), ("unrelated", "add")])
def test_rule_judge_inside_band(verdict, action):
    judge = FakeChatModel([Verdict(verdict=verdict)])
    d = go(new("other"), [row(sim=0.85)], judge)
    assert d.action == action and d.judged and judge.queue == []


def test_rule_judge_unreadable_is_add():
    assert go(new("other"), [row(sim=0.85)], FakeChatModel([{"verdict": "maybe"}])).action == "add"
    assert go(new("other"), [row(sim=0.85)], FakeChatModel([])).action == "add"


def test_rule_judge_band_edges():
    judge = FakeChatModel([Verdict(verdict="same")])
    assert go(new("other"), [row(sim=0.80)], judge).action == "merge"  # low edge inside the band
    judge = FakeChatModel([Verdict(verdict="same")])
    assert go(new("other"), [row(sim=0.7999)], judge).action == "add" and judge.calls == 0


def test_rule_keyed_slot():
    peers = [row("seal: A", key="seal", entities=[m("P-101")], sim=0.1)]
    assert go(new("seal: A", [m("P-101")], keyed=True, key="seal"), peers).action == "merge"
    assert go(new("seal: B", [m("P-101")], keyed=True, key="seal"), peers).action == "update"
    assert go(new("seal: B", [m("P-102")], keyed=True, key="seal"), peers).action == "add"  # another machine
    assert go(new("bearing: B", [m("P-101")], keyed=True, key="bearing"), peers).action == "add"  # another key
    person = [{**peers[0], "created_by": "user:tech-42"}]
    assert go(new("seal: B", [m("P-101")], keyed=True, key="seal"), person).action == "conflict"
    assert go(new("seal: A", [m("P-101")], keyed=True, key="seal"), person).action == "merge"
    reviewer = [{**peers[0], "created_by": "reviewer:lead-03"}]
    assert go(new("seal: B", [m("P-101")], keyed=True, key="seal"), reviewer).action == "conflict"
    pending = [{**person[0], "status": "candidate"}]  # F6 L17: a person's pending candidate is amended
    assert go(new("seal: B", [m("P-101")], keyed=True, key="seal"), pending).action == "update"


def test_rule_keyed_slot_needs_no_judge():
    judge = FakeChatModel([])
    peers = [row("seal: A", key="seal", sim=0.85)]
    assert go(new("seal: B", keyed=True, key="seal"), peers, judge).action == "update" and judge.calls == 0


def test_rule_evidence_once():
    old = [{"kind": "work_order", "id": "WO_123"}]
    assert merge_evidence(old, [{"kind": "work_order", "id": "WO_123"}, {"kind": "work_order", "id": "WO_130"},
                                {"kind": "work_order", "id": "WO_130"}]) == [
        {"kind": "work_order", "id": "WO_123"}, {"kind": "work_order", "id": "WO_130"}]
