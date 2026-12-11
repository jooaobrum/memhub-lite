"""Example 6: backfill from rated MLflow traces (plan .specs/features/feedback-backfill), with a fake MLflow
client (same calls as backfill_mlflow) whose traces carry TOOL spans and `user_feedback` assessments."""
from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

from memhub_lite import Memory
from memhub_lite.extract import Extraction, messages

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / "examples" / "research" / "memory.md"
WS = "research"
T0 = datetime(2026, 11, 2, 9, tzinfo=UTC)
NONE = Extraction(candidates=[])
SQL = "SELECT region, sum(amount) FROM sales.orders_v2 WHERE customer = 'ACME Corp' AND amount > 125000 GROUP BY 1"


def load():
    spec = importlib.util.spec_from_file_location("backfill_feedback", ROOT / "examples/research/backfill_feedback.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bf = load()


def rating(aid, value, note=None, *, valid=True, overrides=None, minutes=1):
    return SimpleNamespace(name="user_feedback", assessment_id=aid, feedback=SimpleNamespace(value=value),
                           metadata={"note": note} if note else {}, rationale=None, valid=valid, overrides=overrides,
                           create_time_ms=int((T0 + timedelta(minutes=minutes)).timestamp() * 1000))


def span(name, inputs, *, error=False, start=1, output="CANARY-OUTPUT"):
    return SimpleNamespace(name=name, span_type="TOOL", inputs=inputs, outputs={"rows": [output]},
                           status=SimpleNamespace(status_code="ERROR" if error else "OK", description="CANARY-ERROR"),
                           start_time_ns=start)


class Page(list):
    token: str | None = None


class FakeMlflow:
    def __init__(self) -> None:
        self.traces: list[SimpleNamespace] = []

    def trace(self, tid, session, user, said, *, rates=(), spans=(), when=T0, answer="CANARY-ANSWER"):
        meta = {"mlflow.trace.session": session, **({"mlflow.trace.user": user} if user else {})}
        t = SimpleNamespace(
            info=SimpleNamespace(trace_id=tid, request_time=int(when.timestamp() * 1000), trace_metadata=meta, tags={},
                                 assessments=list(rates)),
            data=SimpleNamespace(request=json.dumps({"messages": [{"role": "user", "content": said}]}),
                                 response=json.dumps({"content": answer}), spans=list(spans)))
        self.traces.append(t)
        return t

    def get_experiment_by_name(self, name):
        return SimpleNamespace(experiment_id="exp-1", name=name)

    def search_traces(self, locations, order_by, page_token=None):
        page = Page(sorted(self.traces, key=lambda t: t.info.request_time))
        page.token = None
        return page


def cand(type_, fields, quote, msg_id=""):
    return {"type": type_, "fields": fields, "quotes": [{"message_id": msg_id, "quote": quote}]}


def answer(*cands):
    return Extraction.model_validate({"candidates": list(cands)})


@pytest.fixture
def mem(pool, llm, emb, cfg):
    return Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(RESEARCH)})


def runs(dsn, prefix):
    with psycopg.connect(dsn) as conn:
        return {r[0] for r in conn.execute(f"SELECT thread_id FROM {prefix}_runs")}


def prompt(llm, i=-1) -> str:
    return llm.prompts[i][0][1]


# --- S1: verdict, messages, one add per rated trace -------------------------------------------------------------

@pytest.mark.parametrize("rates, verdict, notes, left", [
    ([rating("a1", 1, "good"), rating("a2", 0, "bad")], "fail", ["good", "bad"], []),
    ([rating("a1", " 0.5 ")], "partial", [], []),
    ([rating("a1", 1.0)], "pass", [], []),
    ([rating("a1", "1")], "pass", [], []),
    ([rating("a1", 1), rating("a2", 0.5, overrides="a1")], "partial", [], []),
    ([rating("a1", 0, valid=False), rating("a2", 1)], "pass", [], []),
    ([rating("a1", 0.7)], None, [], ["unknown value 0.7"]),
    ([rating("a1", True)], None, [], ["unknown value True"]),
    ([rating("a1", None)], None, [], ["unknown value None"]),
    ([], None, [], []),
])
def test_verdict(rates, verdict, notes, left):
    t = FakeMlflow().trace("t1", "s1", "ana", "q", rates=rates)
    kept, why = bf.ratings(t)
    assert (bf.VERDICTS[min(r["score"] for r in kept)] if kept else None) == verdict
    assert [r["note"] for r in kept if r["note"]] == notes and why == left


def test_note_key_and_rationale():
    a = rating("a1", 1)
    a.metadata, a.rationale = {"comment": "use v2", "source": "ui"}, None
    assert bf.note_of(a, "comment") == "use v2" and bf.note_of(a, None) == ""   # two texts: none is chosen
    a.metadata = {"comment": "use v2"}
    assert bf.note_of(a, None) == "use v2"
    a.rationale = "from rationale"
    assert bf.note_of(a, None) == "from rationale"


def test_messages():
    c = FakeMlflow()
    spans = [span("search_docs", {"q": "revenue"}, error=True, start=2), span("run_sql", {"sql": "SELECT 1"}, start=1)]
    t = c.trace("t1", "s1", "ana", "revenue by region?", spans=spans)
    note = [{"verdict": "pass", "note": "use orders_v2", "time": None}, {"verdict": "pass", "note": "", "time": None}]
    passed = bf.messages_of(t, "pass", note)
    assert [(m["role"], m["content"]) for m in passed] == [
        ("user", "revenue by region?"), ("tool", 'run_sql (ok) {"sql": "SELECT 1"}'),
        ("tool", 'search_docs (error) {"q": "revenue"}'), ("user", "Feedback (pass): use orders_v2")]
    for verdict in ("partial", "fail"):
        n = [{"verdict": verdict, "note": "right filter, wrong table", "time": None}]
        assert [m["role"] for m in bf.messages_of(t, verdict, n)] == ["user", "user"]
    assert all("CANARY" not in m["content"] for v in ("pass", "partial", "fail", "all")
               for m in bf.messages_of(t, v, note))


def test_one_rated_trace(mem, llm, dsn, prefix):
    c = FakeMlflow()
    c.trace("t1", "s1", "ana", "revenue by region?", rates=[rating("a1", 1, "I want totals in BRL")],
            spans=[span("run_sql", {"sql": "SELECT 1"})])
    llm.queue.append(answer(cand("preference", {"content": "totals in BRL"}, "I want totals in BRL")))
    out = bf.run(mem, c, "exp")
    assert out["t1"]["verdict"] == "pass" and [e.event for e in out["t1"]["events"]] == ["ADD"]
    row = mem.scope(workspace_id=WS, user_id="ana", run_id="r").get(out["t1"]["events"][0].id)
    assert row.run_id == "s1" and row.user_id == "ana" and row.status == "active"
    assert {"kind": "mlflow_trace", "id": "t1"} in row.evidence
    assert {"kind": "mlflow_assessment", "id": "a1", "value": "pass", "score": 1.0} in row.evidence
    assert runs(dsn, prefix) == {"s1/t1/pass"}
    assert "run_sql (ok)" in prompt(llm) and "CANARY" not in prompt(llm)


def test_skipped(mem, llm):
    c = FakeMlflow()
    c.trace("t1", "s1", "ana", "q1")
    c.trace("t2", "s1", None, "q2", rates=[rating("a2", 1)])
    c.trace("t3", "s1", "ana", "q3", rates=[rating("a3", 0.7)])
    out = bf.run(mem, c, "exp")
    assert out == {"t1": {"skipped": "unrated"}, "t2": {"skipped": "no user"},
                   "t3": {"skipped": "unknown value 0.7"}} and llm.invokes == 0


def test_late_and_rerated(mem, llm, dsn, prefix):
    c = FakeMlflow()
    t1 = c.trace("t1", "s1", "ana", "q1", spans=[span("run_sql", {"sql": "SELECT 1"})])
    c.trace("t2", "s1", "ana", "q2", rates=[rating("a2", 1)], when=T0 + timedelta(minutes=5))
    llm.queue.append(NONE)
    assert set(bf.run(mem, c, "exp")) == {"t1", "t2"} and llm.invokes == 1
    t1.info.assessments = [rating("a1", 0, "wrong table")]
    llm.queue.append(NONE)
    out = bf.run(mem, c, "exp")
    assert out["t1"]["verdict"] == "fail" and llm.invokes == 2 and "run_sql" not in prompt(llm)
    t1.info.assessments = [rating("a1", 0, "wrong table"), rating("a3", 1, "ok now", overrides="a1")]
    llm.queue.append(NONE)
    out = bf.run(mem, c, "exp")
    assert out["t1"]["verdict"] == "pass" and llm.invokes == 3 and "run_sql (ok)" in prompt(llm)
    assert runs(dsn, prefix) == {"s1/t2/pass", "s1/t1/fail", "s1/t1/pass"}


def test_memory_md(mem, llm):
    """Team types wait for review, user types are active at once, a tool step grounds a playbook."""
    c = FakeMlflow()
    t = c.trace("t1", "s1", "ana", "revenue by region last quarter?", rates=[rating("a1", 1, "sales.orders_v2 is the "
                "source of truth for revenue")], spans=[span("run_sql", {"sql": "SELECT region FROM sales.orders_v2"})])
    tool_id = messages(bf.messages_of(t, "pass", bf.ratings(t)[0]))[1].id
    llm.queue.append(answer(
        cand("research_playbook", {"question_pattern": "revenue by region", "outcome": "solved",
                                   "steps": [{"tool": "run_sql", "action": "sum by region",
                                              "detail": "sales.orders_v2"}]}, "run_sql (ok)", tool_id),
        cand("definition", {"term": "revenue", "meaning": "sum of order amounts", "source": "sales.orders_v2"},
             "sales.orders_v2 is the source of truth for revenue"),
        cand("dead_end", {"attempt": "revenue from sales.orders", "why_failed": "replaced by orders_v2"},
             "sales.orders_v2 is the source of truth for revenue"),
        cand("fact", {"content": "ana reports on revenue"}, "revenue by region last quarter?")))
    out = bf.run(mem, c, "exp")["t1"]
    assert out["dropped"] == []
    assert {(e.type, e.scope, e.status) for e in out["events"]} == {
        ("research_playbook", "workspace", "candidate"), ("definition", "workspace", "candidate"),
        ("dead_end", "workspace", "candidate"), ("fact", "user", "active")}


# --- S2: nothing secret or data-like reaches a message (Must never) --------------------------------------------

CONTRACT = ROOT / "examples" / "research" / "feedback_backfill.odcs.yaml"


def contract_counts(dsn, prefix) -> dict[str, int]:
    """Every SQL rule of the contract run on the prefix's memory table: rule id -> count (0 = passes)."""
    import yaml
    doc = yaml.safe_load(CONTRACT.read_text())
    out = {}
    with psycopg.connect(dsn) as conn:
        for table in doc["schema"]:
            rules = list(table.get("quality", []))
            for prop in table.get("properties", []):
                rules += [dict(r, column=prop["name"]) for r in prop.get("quality", [])]
            for r in rules:
                obj = f"{prefix}_{table['name']}"
                if r.get("type") == "sql":
                    out[r["id"]] = conn.execute(r["query"].replace("{object}", obj)).fetchone()[0]
                elif r.get("metric") == "invalidValues":
                    out[r["id"]] = conn.execute(
                        f"SELECT count(*) FROM {obj} WHERE evidence @> '[{{\"kind\": \"mlflow_trace\"}}]' "
                        f"AND NOT ({r['column']} = ANY(%s))", (r["arguments"]["validValues"],)).fetchone()[0]
    return out


@pytest.mark.parametrize("text, expected", [
    ("mail ana@corp.com now", "mail [redacted] now"),
    ("Authorization: Bearer abc.def.ghi12", "Authorization: Bearer [redacted]"),
    ('{"password": "hunter2xx"}', '{"password": "[redacted]"}'),
    ("token=abc123456&x=1", "token=[redacted]&x=1"),
    ("https://x/y?sig=abcd1234&se=1", "https://x/y?sig=[redacted]&se=1"),
    ("postgresql://u:pw@h/db", "postgresql://[redacted]@h/db"),
    ("key sk-abcdefghijklmnop1234", "key [redacted]"),
    ("Authorization: Basic dXNlcjpwdw==", "Authorization: Basic [redacted]"),
    ("use sales.orders_v2 for revenue", "use sales.orders_v2 for revenue"),
])
def test_redact(text, expected):
    assert bf.redact(text) == expected


def test_mask():
    inputs = {"sql": SQL, "api_key": "XYZ123456", "headers": {"Authorization": "Basic dXNlcjpwdw=="},
              "dsn": "postgresql://u:pw@h/db", "q": "it's 2025 revenue", "limit": 10}
    assert bf.mask(inputs) == {
        "sql": "SELECT region, sum(amount) FROM sales.orders_v2 WHERE customer = '?' AND amount > ? GROUP BY 1",
        "api_key": "[redacted]", "headers": {"Authorization": "[redacted]"}, "dsn": "[redacted]",
        "q": "it's 2025 revenue", "limit": 10}
    long = span("run_sql", {"sql": "SELECT " + "x, " * 3000})
    assert len(bf.tool_steps(SimpleNamespace(data=SimpleNamespace(spans=[long])))[0]) <= len("run_sql (ok) ") + 2000


def test_never_sent(mem, llm, dsn, prefix):
    """Outputs, error texts and answers never reach the model; secrets in inputs and notes are redacted; the
    contract's secret rule passes on what was stored."""
    c = FakeMlflow()
    secret_inputs = {"sql": SQL, "headers": {"Authorization": "Bearer abc.def.ghi12"}, "token": "tok123456"}
    for i, value in enumerate((1, 0.5, 0)):
        c.trace(f"t{i}", "s1", "ana", "revenue by region? mail me at ana@corp.com",
                rates=[rating(f"a{i}", value, "call me at ana@corp.com, password=hunter2xx")],
                spans=[span("run_sql", secret_inputs), span("search_docs", {"q": "x"}, error=True)],
                when=T0 + timedelta(minutes=i))
    llm.queue.extend([answer(cand("fact", {"content": "ana's mail is [redacted]"}, "mail me at [redacted]"))] * 3)
    bf.run(mem, c, "exp")
    sent = "\n".join(prompt(llm, i) for i in range(3))
    for leak in ("CANARY", "ana@corp.com", "hunter2xx", "abc.def.ghi12", "tok123456", "ACME", "125000"):
        assert leak not in sent, leak
    counts = contract_counts(dsn, prefix)
    assert counts["feedback_backfill.no_secrets"] == 0
