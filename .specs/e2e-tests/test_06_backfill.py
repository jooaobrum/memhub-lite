"""Phase 6: backfill memory from past agent sessions, through the shipped `examples/maintenance/backfill_mlflow.run`
with a fake `MlflowClient` (same calls: get_experiment_by_name, paged search_traces). Simple and objective: what is
written, with which date and evidence, and that a second run writes nothing."""
from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from conftest import ROOT
from kit import LEAD_ROLE, M, RuleLLM, rows

WS = "fabA-WA"
NOW = datetime.now(UTC).replace(microsecond=0)


def backfill():
    spec = importlib.util.spec_from_file_location("backfill", ROOT / "examples/maintenance/backfill_mlflow.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Page(list):
    token: str | None = None


class FakeMlflow:
    """Traces of one experiment, served oldest first in pages of `page_size`."""

    def __init__(self, page_size: int = 2) -> None:
        self.traces: list[SimpleNamespace] = []
        self.page_size, self.searches = page_size, 0

    def trace(self, session: str, user: str | None, said: str, answer: str, when: datetime,
              machine: str | None = None) -> None:
        meta = {"mlflow.trace.session": session, **({"mlflow.trace.user": user} if user else {})}
        self.traces.append(SimpleNamespace(
            info=SimpleNamespace(trace_id=f"tr-{len(self.traces) + 1}", request_time=int(when.timestamp() * 1000),
                                 trace_metadata=meta, tags={"machine_id": machine} if machine else {}),
            data=SimpleNamespace(request=json.dumps({"messages": [{"role": "user", "content": said}]}),
                                 response=json.dumps({"content": answer}))))

    def get_experiment_by_name(self, name: str) -> SimpleNamespace:
        return SimpleNamespace(experiment_id="exp-1", name=name)

    def search_traces(self, locations, order_by, page_token=None):
        self.searches += 1
        assert locations == ["exp-1"] and order_by == ["timestamp_ms ASC"]
        ordered = sorted(self.traces, key=lambda t: t.info.request_time)
        start = int(page_token or 0)
        page = Page(ordered[start:start + self.page_size])
        page.token = str(start + self.page_size) if start + self.page_size < len(ordered) else None
        return page


def history_client() -> FakeMlflow:
    c = FakeMlflow()
    d = NOW - timedelta(days=40)
    c.trace("s-ana-1", "ana", "For the record, P-101 model is CR-32.", "Noted.", d, machine="P-101")
    c.trace("s-ana-1", "ana", "Please remind me to check the guard bolts.", "Will do.", d + timedelta(minutes=5),
            machine="P-101")
    c.trace("s-bruno-1", "bruno", "By the way fault E47 means contactor K1 failed.", "Thanks.", d + timedelta(days=2))
    c.trace("s-bruno-1", "bruno", "Also C-201 seal is Flowserve SK-20.", "Ok.", d + timedelta(days=2, minutes=3))
    c.trace("s-anon", None, "I work the night shift on this site.", "Ok.", NOW - timedelta(days=1))
    return c


@pytest.fixture
def mem(make):
    return make()


def count(mem) -> int:
    return len(rows(mem))


def test_b01_backfill_sessions(mem, record):
    """B01: every session goes through add(infer=True) under its user and thread; memories keep the trace date
    (observed_at) and point back to the traces; tags become entities."""
    client = history_client()
    out = backfill().run(mem, client, "fab-agent", workspace_id=WS)
    assert list(out) == ["s-ana-1", "s-bruno-1", "s-anon"]
    summary = {s: ([e.event for e in r.events], [d.reason.split(":")[0] for d in r.dropped]) for s, r in out.items()}
    assert summary["s-ana-1"] == (["ADD"], ["expired"])          # the 40-day-old note is past its 7d ttl
    assert summary["s-bruno-1"] == (["PENDING", "ADD"], [])
    assert summary["s-anon"] == (["ADD"], [])
    lia = mem.scope(workspace_id=WS, user_id="lia", run_id="r", roles=[LEAD_ROLE])
    model = next(r for r in lia.get_all(types=["machine_fact"]) if r.payload["key"] == "model")
    assert model.observed_at.date() == (NOW - timedelta(days=40)).date()
    assert model.run_id == "s-ana-1" and model.user_id == "ana" and M("P-101") in model.entities
    assert {e["id"] for e in model.evidence if e["kind"] == "mlflow_trace"} == {"tr-1", "tr-2"}
    anon = mem.scope(workspace_id=WS, user_id="unknown", run_id="r").get_all(types=["profile"])
    assert anon[0].content == "night shift"
    record(sessions=summary, searches=client.searches)


def test_b02_second_run_writes_nothing(mem):
    """B02: running the backfill again writes no row and calls no model."""
    client, bf = history_client(), backfill()
    bf.run(mem, client, "fab-agent", workspace_id=WS)
    n, calls = count(mem), dict(mem.llm.calls)
    again = bf.run(mem, client, "fab-agent", workspace_id=WS)
    assert all(r.events == [] and r.dropped == [] for r in again.values())
    assert count(mem) == n and mem.llm.calls == calls


def test_b03_a_grown_session_reads_only_new_traces(mem):
    """B03: a session with a new trace since the last run: only the new messages are extracted."""
    client, bf = history_client(), backfill()
    bf.run(mem, client, "fab-agent", workspace_id=WS)
    client.trace("s-bruno-1", "bruno", "careful: lock out the motor before opening any pump.", "Right.",
                 NOW - timedelta(hours=2))
    calls = mem.llm.calls["Extraction"]
    out = bf.run(mem, client, "fab-agent", workspace_id=WS)
    assert [(e.type, e.event) for e in out["s-bruno-1"].events] == [("safety", "PENDING")]
    assert out["s-ana-1"].events == [] and mem.llm.calls["Extraction"] == calls + 1


def test_b04_dry_run_on_a_copy_prefix(make, prefix, record):
    """B04: the documented dry run: backfill into a copy prefix, read dropped and queue(), then the real prefix."""
    from pg import drop_prefix
    copy = make(table_prefix=prefix + "_copy")
    try:
        out = backfill().run(copy, history_client(), "fab-agent", workspace_id=WS)
        lead = copy.scope(workspace_id=WS, user_id="lia", run_id="r", roles=[LEAD_ROLE])
        assert [r.type for r in lead.queue()] == ["fault_code"]
        real = make()
        assert real.scope(workspace_id=WS, user_id="lia", run_id="r").get_all(status=None) == []
        backfill().run(real, history_client(), "fab-agent", workspace_id=WS)
        assert len(rows(real)) == len(rows(copy))
        record(dropped=[d.reason for r in out.values() for d in r.dropped])
    finally:
        drop_prefix(copy.store.db.dsn, prefix + "_copy")


def test_b05_backfilled_memory_serves_live_users(mem):
    """B05: after the backfill a live technician finds the old knowledge and the page shows its original date."""
    backfill().run(mem, history_client(), "fab-agent", workspace_id=WS)
    carla = mem.scope(workspace_id=WS, user_id="carla", run_id="live")
    assert carla.search("P-101 model")[0].content == "model: CR-32"
    page = carla.render("machine/P-101.md").text
    line = next(ln for ln in page.splitlines() if "P-101 model is CR-32" in ln)
    assert line.endswith(f"({(NOW - timedelta(days=40)).date().isoformat()}) @ana") and "[said]" in line  # owner (F4)


def test_b06_failed_model_mid_backfill(make):
    """B06: a model that cannot answer for one session drops it as bad_output; the other sessions are kept."""
    llm = RuleLLM()
    mem = make(llm=llm)
    llm.fail = 2  # the first session's one slice fails twice
    out = backfill().run(mem, history_client(), "fab-agent", workspace_id=WS)
    assert out["s-ana-1"].dropped[0].reason.startswith("bad_output") and out["s-bruno-1"].events


def test_b07_older_session_after_a_newer_one(mem):
    """B07: sessions arrive out of order (newer first): the newer seal value stays in force."""
    c = FakeMlflow()
    c.trace("s-new", "carla", "Also C-201 seal is Flowserve SK-22.", "Ok.", NOW - timedelta(days=1))
    backfill().run(mem, c, "fab-agent", workspace_id=WS)
    old = FakeMlflow()
    old.trace("s-old", "ana", "Also C-201 seal is Flowserve SK-20.", "Ok.", NOW - timedelta(days=60))
    backfill().run(mem, old, "fab-agent", workspace_id=WS)
    lia = mem.scope(workspace_id=WS, user_id="lia", run_id="r", roles=[LEAD_ROLE])
    seal = next(r for r in lia.get_all(types=["machine_fact"]) if r.payload["key"] == "seal")
    assert seal.content == "seal: Flowserve SK-22"
