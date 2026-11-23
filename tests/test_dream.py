"""F14 dream, unit level: `ttl:`, `dream:` settings, `report`, the trigger, inputs, the store upgrade, the backfill
`expired` drop and flag links on review (plan .specs/features/dream, S1, S2, S10). The stages end to end are in
tests/e2e/test_dream.py."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from dreamkit import DREAM_MD, MODEL, M, answer, count, flags, legacy, memory, rows, state, team, travel, who

from memhub_lite import ConfigError, Memory, NotFound, ValidationError
from memhub_lite.config import resolve
from memhub_lite.extract import Extraction, messages

# --- S10: ttl and settings -------------------------------------------------------------------------------------


def project(tmp_path, ttl_line: str):
    md = tmp_path / "memory.md"
    md.write_text(f"---\ntypes:\n  fact: \"{{content}}\"\n  note:\n    scopes: [user]\n    {ttl_line}\n---\n")
    return md


@pytest.mark.parametrize("ttl,days", [("12h", 0.5), ("7d", 7), ("2w", 14), ("1d", 1)])
def test_ttl_accepted(tmp_path, pool, llm, emb, cfg, ttl, days):
    mem = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(project(tmp_path, f"ttl: {ttl}"))})
    assert mem.project.types["note"].ttl == timedelta(days=days)
    assert mem.project.types["fact"].ttl is None


@pytest.mark.parametrize("ttl", ["0d", "30", "1y", "soon", "5m", "7 d", "-1d", "7D", "1.5d"])
def test_ttl_refused(tmp_path, pool, llm, emb, cfg, ttl):
    with pytest.raises(ConfigError) as err:
        Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(project(tmp_path, f"ttl: '{ttl}'"))})
    assert "note.ttl" in str(err.value)
    assert pool.checkouts == 0


def test_dream_settings_defaults_and_layers(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = resolve({}, environ={}).dream
    assert (d.every, d.min_new, d.quiet, d.max_pending, d.promote_k, d.suggest_min, d.tool_calls, d.tool_budget,
            d.lease) == ("24h", 20, "15m", 30, 3, 5, 3, 50, "1h")
    (tmp_path / "memhub.yaml").write_text("dream:\n  every: 12h\n  promote_k: 4\n")
    got = resolve({"dream": {"quiet": "30m"}}, environ={"MEMHUB_DREAM__TOOL_BUDGET": "9"}).dream
    assert (got.every, got.promote_k, got.quiet, got.tool_budget, got.min_new) == ("12h", 4, "30m", 9, 20)  # L-002


@pytest.mark.parametrize("bad", [{"every": "1 day"}, {"quiet": "0m"}, {"lease": "90s"}, {"promote_k": 1},
                                 {"min_new": -1}, {"tool_calls": "3"}, {"tool_budget": -5}, {"turbo": True}])
def test_dream_settings_refused(tmp_path, monkeypatch, bad):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigError) as err:
        resolve({"dream": bad}, environ={})
    assert "dream" in str(err.value) and "code" in str(err.value)


# --- S2: report ------------------------------------------------------------------------------------------------


@pytest.fixture
def env(pool, emb, cfg):
    mem, llm = memory(pool, emb, cfg)
    return mem, llm


def test_report_wrong(env, emb):
    mem, llm = env
    seal = team(mem, "machine_fact", {"key": "seal", "value": "John Crane"}, [M("P-101")])
    before = rows(mem, "memory_id = %s", (seal,))
    rec = who(mem, "anna").report("the seal is a Flowserve now", memory_id=seal, suggestion="Flowserve SK-22",
                                  subjects=[{"type": "part", "id": "sk-22"}])
    assert (rec.status, rec.type, rec.scope, rec.user_id, rec.created_by) == (
        "flag", "machine_fact", "workspace", "anna", "anna")
    assert rec.payload == {"content": "the seal is a Flowserve now", "_report": "wrong", "_suggestion": "Flowserve SK-22"}
    assert rec.evidence == [{"kind": "memory", "id": seal}, {"kind": "run", "id": "run-anna"}]
    assert rec.entities == [M("P-101"), {"type": "part", "id": "sk-22"}]  # a tag id stays as given (L-013)
    assert rows(mem, "memory_id = %s", (seal,)) == before  # the target is not changed
    assert llm.calls == 0


def test_report_missing(env):
    mem, llm = env
    rec = who(mem, "anna").report("no procedure for E52", subjects=[MODEL("cr 32")])
    assert (rec.type, rec.scope, rec.payload["_report"], rec.entities) == ("fact", "workspace", "missing",
                                                                           [MODEL("CR-32")])
    assert "_suggestion" not in rec.payload
    mine = who(mem, "anna").report("my locker code changed", scope="user")
    assert (mine.type, mine.scope) == ("fact", "user")
    assert who(mem, "lea", lead=True).queue()[0].id == rec.id  # a team report waits for the lead
    assert llm.calls == 0


def test_report_refused(env, pool):
    mem, _ = env
    anna = who(mem, "anna")
    other = legacy(mem, "note", {"content": "ben's own note"}, [], scope="user", user="ben")
    with pytest.raises(NotFound):
        anna.report("wrong", memory_id=other)  # another user's note
    with pytest.raises(NotFound):
        anna.report("wrong", memory_id="not-an-id")
    n = count(mem)
    for bad in [{"text": "  "}, {"text": None}, {"text": "x", "suggestion": ""}, {"text": "x", "scope": "team"},
                {"text": "x", "subjects": [{"type": "plant", "id": "a"}]},
                {"text": "x", "subjects": [{"type": "machine"}]}]:
        with pytest.raises(ValidationError):
            anna.report(**bad)
    assert count(mem) == n
    with pytest.raises(ValidationError):
        mem.report("x", workspace_id="plant-a", user_id="anna")  # no run_id


# --- S1: trigger and inputs --------------------------------------------------------------------------------------


def test_due_reasons(env):
    mem, _ = env
    assert mem.dream_due("plant-a").model_dump() == {"due": False, "reason": "material: 0 new rows"}
    for i in range(20):
        legacy(mem, "fact", {"content": f"fact {i}"}, [])
    assert mem.dream_due("plant-a").reason.startswith("quiet: last write 0m ago")
    travel(mem, 0.5)
    assert mem.dream_due("plant-a").model_dump() == {"due": True, "reason": "due: 20 new rows"}
    mem.dream("plant-a")
    assert mem.dream_due("plant-a").reason == "time: next in 23h"
    travel(mem, 25)
    assert mem.dream_due("plant-a").reason == "material: 0 new rows"


def test_due_on_a_report_or_an_expired_row(env):
    mem, llm = env
    mem.dream("plant-a", force=True)
    travel(mem, 25)
    who(mem, "anna").report("no procedure for E52", subjects=[MODEL("CR-32")])
    travel(mem, 1)
    assert mem.dream_due("plant-a").reason == "due: 1 open reports"
    llm.on("missing knowledge", answer("none", reason="nothing in the sources"))
    mem.dream("plant-a")
    travel(mem, 25)
    assert mem.dream_due("plant-a").reason == "material: 0 new rows"  # a triaged report no longer counts
    legacy(mem, "note", {"content": "bring the wrench back"}, [], scope="user", user="ben", reviewed_by="auto")
    travel(mem, 24 * 8)
    assert mem.dream_due("plant-a").reason == "due: 1 expired"


def test_min_new_zero_still_needs_one_row(pool, emb, cfg):
    mem, _ = memory(pool, emb, cfg, dream={"min_new": 0})
    assert not mem.dream_due("plant-a").due


def test_dream_inputs(env, pool):
    mem, _ = env
    before = pool.checkouts
    for args, kw in [((None,), {}), (("  ",), {}), ((42,), {}), (("plant-a",), {"force": "yes"}),
                     (("plant-a",), {"tools": "docs"}), (("plant-a",), {"tools": [object()]})]:
        with pytest.raises(ValidationError):
            mem.dream(*args, **kw)
    with pytest.raises(ValidationError):
        mem.dream_due("")
    assert pool.checkouts == before


def test_not_due_writes_nothing(env):
    mem, _ = env
    legacy(mem, "fact", {"content": "one fact"}, [])
    n = count(mem)
    rep = mem.dream("plant-a")
    assert (rep.skipped, rep.counts) == ("quiet: last write 0m ago", {})
    assert count(mem) == n and state(mem) is None


def test_force_skips_checks_but_not_the_lease(env):
    mem, _ = env
    assert mem.dream("plant-a", force=True).skipped is None
    assert mem.dream("plant-a", force=True).skipped is None  # time check skipped
    with mem.store.tx() as cur:
        cur.execute(mem.store._sql("UPDATE {dream} SET running_until = now() + interval '10 minutes'"))
    assert mem.dream("plant-a", force=True).skipped == "running"
    travel(mem, 1)  # the lease expired: taken over
    assert mem.dream("plant-a", force=True).skipped is None
    assert state(mem)["running_until"] is None


def test_store_upgrades_from_version_3(env, dsn, prefix, pool, emb, cfg):
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(f"DROP TABLE {prefix}_dream")
        conn.execute(f"UPDATE {prefix}_meta SET value = '3' WHERE key = 'schema_version'")
    mem, _ = memory(pool, emb, cfg)
    assert mem.dream("plant-a", force=True).skipped is None
    assert state(mem)["last_dream_at"] is not None


# --- backfill: a memory already past its ttl is not written -----------------------------------------------------


def test_extraction_drops_an_expired_memory(env):
    mem, llm = env
    old = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    new = datetime.now(UTC).isoformat()
    chat = [{"role": "user", "content": "P-101 is down for the shift", "timestamp": old},
            {"role": "assistant", "content": "ok", "timestamp": old},
            {"role": "user", "content": "the spare key is in locker 4", "timestamp": new}]
    ids = [m.id for m in messages(chat)]
    llm.on("Maintenance assistant", Extraction.model_validate({"candidates": [
        {"type": "note", "fields": {"content": "P-101 is down for the shift"},
         "quotes": [{"message_id": ids[0], "quote": "P-101 is down for the shift"}]},
        {"type": "note", "fields": {"content": "the spare key is in locker 4"},
         "quotes": [{"message_id": ids[2], "quote": "the spare key is in locker 4"}]}]}))
    res = who(mem, "anna").add(chat, infer=True)
    assert [e.content for e in res.events] == ["the spare key is in locker 4"]
    assert [(d.content, d.reason) for d in res.dropped] == [("P-101 is down for the shift",
                                                             "expired: older than 7 days, 0:00:00")]


# --- review closes or notes the report a fix answers ------------------------------------------------------------


def triaged(mem, llm, seal):
    who(mem, "anna").report("seal is wrong", memory_id=seal)
    llm.on("wrong knowledge", answer("fix", fields={"value": "Flowserve"}, quotes=["seal is wrong"]))
    assert mem.dream("plant-a", force=True).counts["fixes"] == 1


def test_approve_closes_the_report(env):
    mem, llm = env
    seal = team(mem, "machine_fact", {"key": "seal", "value": "John Crane"}, [M("P-101")])
    triaged(mem, llm, seal)
    who(mem, "lea", lead=True).approve(seal, {"value": "Flowserve SK-22"})  # edited on approve: still closes it
    assert [f["status"] for f in flags(mem, "report")] == ["archived"]
    assert who(mem, "lea", lead=True).queue() == []


def test_reject_keeps_the_report_with_a_note(env):
    mem, llm = env
    seal = team(mem, "machine_fact", {"key": "seal", "value": "John Crane"}, [M("P-101")])
    triaged(mem, llm, seal)
    who(mem, "lea", lead=True).reject(seal)
    open_ = [f for f in flags(mem, "report") if f["status"] == "flag"]
    assert [f["payload"]["_triage"] for f in open_] == ["fix rejected"]
    calls = llm.calls
    mem.dream("plant-a", force=True)
    assert llm.calls == calls  # a noted report is not triaged again
    assert DREAM_MD.exists()
