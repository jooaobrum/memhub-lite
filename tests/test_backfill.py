"""F8: a thread is extracted once (watermark), and example 5 backfills MLflow sessions (plan .specs/features/mlflow-backfill)."""
from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import psycopg
import pytest
from conftest import MAINTENANCE, MAINTENANCE_F2

from memhub_lite import Memory, ValidationError
from memhub_lite.extract import Extraction, messages, unseen

IDS = {"workspace_id": "plant-a", "user_id": "tech-42", "run_id": "ticket-881"}
CHAT = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"turn {i}: P-101 coupling offset {i}"}
        for i in range(6)]
NONE = Extraction(candidates=[])


@pytest.fixture
def maint(pool, llm, emb, cfg):
    return Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(MAINTENANCE_F2)})


def count_rows(dsn, prefix, table="memory"):
    with psycopg.connect(dsn) as conn:
        return conn.execute(f"SELECT count(*) FROM {prefix}_{table}").fetchone()[0]


def runs_row(dsn, prefix, thread):
    with psycopg.connect(dsn) as conn:
        return conn.execute(f"SELECT last_message_id, message_count, run_id, started_at, counts FROM {prefix}_runs "
                            "WHERE thread_id = %s", (thread,)).fetchone()


def prompt_of(llm, i=-1) -> str:
    return llm.prompts[i][0][1]


def fact(msg_id, quote, key="location", value="line 2"):
    return {"type": "machine_fact", "fields": {"key": key, "value": value},
            "quotes": [{"message_id": msg_id, "quote": quote}]}


# --- S1: a thread is extracted once ---------------------------------------------------------------------------


def test_same_messages_twice(maint, llm, emb, dsn, prefix):
    ids = [m.id for m in messages(CHAT)]
    llm.queue.append(Extraction.model_validate({"candidates": [fact(ids[0], "P-101 coupling offset 0")]}))
    m = maint.scope(**IDS)
    first = m.add(CHAT, infer=True)
    assert [e.event for e in first.events] == ["PENDING"]
    invokes, calls, rows = llm.invokes, emb.calls, count_rows(dsn, prefix)
    again = m.add(CHAT, infer=True)
    assert (again.events, again.dropped) == ([], [])
    assert (llm.invokes, emb.calls, count_rows(dsn, prefix)) == (invokes, calls, rows)


def test_thread_grows(maint, llm):
    m = maint.scope(**IDS)
    llm.queue.extend([NONE, NONE])
    m.add(CHAT, infer=True)
    more = CHAT + [{"role": "user", "content": "turn 6: realigned, solved"}, {"role": "assistant", "content": "ok"}]
    m.add(more, infer=True)
    ids = [x.id for x in messages(more)]
    text = prompt_of(llm)
    assert all(f"[{i}]" in text for i in ids[6:]) and not any(f"[{i}]" in text for i in ids[:6])


@pytest.mark.parametrize("contents,last,count,new", [
    (["a", "b", "c"], None, 0, ["a", "b", "c"]),           # no watermark
    (["a", "b", "c"], "b", 2, ["c"]),                       # at its stored position
    (["b", "c", "d"], "b", 2, ["c", "d"]),                  # the thread was cut at the front: last occurrence
    (["x", "y"], "b", 2, ["x", "y"]),                       # rewritten: every message
    (["ok", "ok", "ok"], "ok", 2, ["ok"]),                  # repeated message: the position wins
    (["a", "b"], "b", 2, []),                               # nothing new
])
def test_unseen_branches(contents, last, count, new):
    msgs = messages([{"role": "user", "content": c} for c in contents])
    last_id = None if last is None else messages([{"role": "user", "content": last}])[0].id
    assert [m.content for m in unseen(msgs, last_id, count)] == new


def test_repeated_message_thread(maint, llm):
    m = maint.scope(**IDS)
    llm.queue.extend([NONE, NONE])
    m.add([{"role": "user", "content": "ok"}] * 2, infer=True)
    m.add([{"role": "user", "content": "ok"}] * 3, infer=True)
    assert llm.invokes == 2 and prompt_of(llm).count("] user: ok") == 1


def test_threads_kept_apart(maint, llm):
    llm.queue.extend([NONE] * 4)
    maint.scope(**IDS).add(CHAT, infer=True)                          # thread = run_id ticket-881
    maint.scope(**{**IDS, "run_id": "ticket-882"}).add(CHAT, infer=True)
    maint.scope(**IDS).add(CHAT, infer=True, thread_id="side-thread")  # same run, another thread
    maint.scope(**{**IDS, "workspace_id": "plant-b"}).add(CHAT, infer=True)
    assert llm.invokes == 4
    maint.scope(**IDS).add(CHAT, infer=True, thread_id="ticket-881")  # the default thread, named
    assert llm.invokes == 4


@pytest.mark.parametrize("thread,infer", [("", True), ("  ", True), (7, True), ("t-1", False)])
def test_thread_id_rules(maint, llm, pool, thread, infer):
    before = pool.checkouts
    with pytest.raises(ValidationError, match="thread_id"):
        maint.scope(**IDS).add(CHAT if infer else "text", infer=infer, thread_id=thread)
    assert pool.checkouts == before and llm.invokes == 0


# --- S2: watermark bookkeeping --------------------------------------------------------------------------------


def test_runs_row(maint, llm, dsn, prefix):
    ids = [m.id for m in messages(CHAT)]
    llm.queue.extend([Extraction.model_validate({"candidates": [fact(ids[0], "P-101 coupling offset 0")]}), NONE])
    maint.scope(**IDS).add(CHAT, infer=True, thread_id="t-1")
    last, count, run, started, counts = runs_row(dsn, prefix, "t-1")
    assert (last, count, run, counts) == (ids[-1], 6, "ticket-881", {"messages": 6, "events": 1, "dropped": 0})
    more = CHAT + [{"role": "user", "content": "turn 6"}]
    maint.scope(**{**IDS, "run_id": "ticket-990"}).add(more, infer=True, thread_id="t-1")
    last2, count2, run2, started2, counts2 = runs_row(dsn, prefix, "t-1")
    assert (last2, count2, run2, started2) == (messages(more)[-1].id, 7, "ticket-990", started)
    assert counts2 == {"messages": 7, "events": 1, "dropped": 0}


def test_bad_output_moves_watermark(maint, llm):
    llm.queue.extend([RuntimeError("x"), {"bad": 1}])
    res = maint.scope(**IDS).add(CHAT, infer=True)
    assert [d.reason for d in res.dropped] == [
        "bad_output: the model's answer could not be read twice; nothing was kept from messages 0-5"]
    assert maint.scope(**IDS).add(CHAT, infer=True).dropped == [] and llm.invokes == 2


def test_failed_write_keeps_watermark(maint, llm, monkeypatch, dsn, prefix):
    ids = [m.id for m in messages(CHAT)]
    answer = Extraction.model_validate({"candidates": [fact(ids[0], "P-101 coupling offset 0")]})
    llm.queue.extend([answer, answer])
    real = maint.store.write
    monkeypatch.setattr(maint.store, "write", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    with pytest.raises(RuntimeError, match="db down"):
        maint.scope(**IDS).add(CHAT, infer=True)
    assert runs_row(dsn, prefix, "ticket-881") is None
    monkeypatch.setattr(maint.store, "write", real)
    assert [e.event for e in maint.scope(**IDS).add(CHAT, infer=True).events] == ["PENDING"]


# --- S4: example 5 over a fake MLflow client ------------------------------------------------------------------


def load_backfill():
    spec = importlib.util.spec_from_file_location("backfill_mlflow", MAINTENANCE.parent / "backfill_mlflow.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Page(list):
    def __init__(self, items, token):
        super().__init__(items)
        self.token = token


class FakeMlflow:
    """`get_experiment_by_name` and paged `search_traces` as MLflow's client offers them, oldest first."""

    def __init__(self, traces, page_size=25):
        self.traces = sorted(traces, key=lambda t: t.info.request_time)
        self.page_size = page_size

    def get_experiment_by_name(self, name):
        return SimpleNamespace(experiment_id="exp-1", name=name)

    def search_traces(self, locations, order_by, page_token=None):
        assert locations == ["exp-1"] and order_by == ["timestamp_ms ASC"]
        start = int(page_token or 0)
        end = start + self.page_size
        return Page(self.traces[start:end], str(end) if end < len(self.traces) else None)


def trace(trace_id, session, user, machine_id, ms, question, answer):
    info = SimpleNamespace(trace_id=trace_id, request_time=ms, tags={"machine_id": machine_id},
                           trace_metadata={"mlflow.trace.session": session, "mlflow.trace.user": user})
    data = SimpleNamespace(request=json.dumps({"messages": [{"role": "user", "content": question}]}),
                           response=json.dumps({"content": answer}))
    return SimpleNamespace(info=info, data=data)


def experiment():
    """20 sessions of 2-4 traces, interleaved in time; the last trace of each names the machine's location."""
    traces, base = [], 1_760_000_000_000  # 2025-10-09
    for s in range(20):
        n = 2 + s % 3
        for k in range(n):
            ms = base + (k * 20 + s) * 3_600_000
            q = f"P-{s:03d} sits on line {s}" if k == n - 1 else f"session {s} question {k}"
            traces.append(trace(f"tr-{s}-{k}", f"sess-{s}", f"tech-{s % 4}", f"P-{s:03d}", ms, q, "noted"))
    return traces


def test_backfill_twenty_sessions(pool, llm, emb, cfg, dsn, prefix):
    bf, client = load_backfill(), FakeMlflow(experiment())
    mem = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(MAINTENANCE)})
    grouped = bf.sessions(client, "maintenance-agent")
    assert len(grouped) == 20 and list(grouped)[:3] == ["sess-0", "sess-1", "sess-2"]
    for session, traces in grouped.items():
        msgs = messages(bf.messages_of(traces))
        s = int(session.split("-")[1])
        llm.queue.append(Extraction.model_validate({"candidates": [
            fact(msgs[-2].id, f"sits on line {s}", value=f"line {s}")]}))
    out = bf.run(mem, client, "maintenance-agent")
    # machine_fact is saved at once in the example's memory.md (#13: `review: false`)
    assert llm.queue == [] and all([e.event for e in r.events] == ["ADD"] for r in out.values())
    lead = mem.scope(workspace_id="plant-a", user_id="lead-03", run_id="check", roles=["approver"])
    by_machine = {r.entities[0]["id"]: r for r in lead.get_all(status="active")}
    assert len(by_machine) == 20
    for session, traces in grouped.items():
        rec = by_machine[traces[0].info.tags["machine_id"]]
        assert rec.observed_at == datetime.fromtimestamp(traces[-1].info.request_time / 1000, tz=UTC)
        assert {e["id"] for e in rec.evidence if e["kind"] == "mlflow_trace"} == {t.info.trace_id for t in traces}
        assert rec.run_id == session
    rows, invokes = count_rows(dsn, prefix), llm.invokes
    again = bf.run(mem, client, "maintenance-agent")
    assert all(r.events == [] and r.dropped == [] for r in again.values())
    assert (count_rows(dsn, prefix), llm.invokes) == (rows, invokes)
    assert count_rows(dsn, prefix, "runs") == 20
