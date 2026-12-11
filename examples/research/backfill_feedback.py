"""Example 6: backfill memory from MLflow traces rated by their users (plan .specs/features/feedback-backfill).

    python examples/research/backfill_feedback.py --prefix memhub_fb_on                 # feedback on
    python examples/research/backfill_feedback.py --prefix memhub_fb_off --no-feedback  # every trace, no rating

Needs DATABASE_URL, MLFLOW_TRACKING_URI, MLFLOW_EXPERIMENT and Azure OpenAI env (CHAT_DEPLOYMENT,
EMBEDDING_DEPLOYMENT). `run(mem, client, experiment)` is the part to copy.

Each trace with a `user_feedback` rating (1 pass, 0.5 partial, 0 fail) and a user goes through
`add(messages, infer=True)` once, on the thread `<session>/<trace_id>/<verdict>`: a trace rated later, or
re-rated, is read on the next run, and a second run over the same ratings writes nothing. The verdict is the
lowest valid rating. A pass sends the request, the tool steps and the notes; partial and fail send the request
and the notes. The answer and the tool outputs are never sent; secrets and SQL literals are masked. A trace
whose extraction failed is read again on the next run. `feedback=False` (`--no-feedback`) sends every trace
with a user like a pass, without notes: backfill both ways into two prefixes to see what the ratings add.
memhub-lite does not depend on mlflow;
`client` is the app's `mlflow.MlflowClient()`.
"""
from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
SESSION, USER, RATING = "mlflow.trace.session", "mlflow.trace.user", "user_feedback"
VERDICTS = {1.0: "pass", 0.5: "partial", 0.0: "fail"}
MAX_INPUT = 2000
I = re.IGNORECASE

# Never in memory (plan "Must never"): secret-named input keys, SQL literals, and secrets written in text
SECRET_KEY = re.compile(r"key|token|secret|passw|authorization|cookie|credential|dsn|connection", I)
SQL = re.compile(r"\b(select|insert|update|delete|with)\b", I)
SQL_STRING = re.compile(r"'(?:[^']|'')*'")
SQL_NUMBER = re.compile(r"(?<![\w.])\d{3,}(?:\.\d+)?\b")
SECRETS = [  # (pattern, replacement), in this order: a user:password@ URL before the email pattern
    (re.compile(r"([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@", I), r"\1[redacted]@"),
    (re.compile(r"[\w.%+-]+@[\w-]+\.[\w.-]*[a-z]{2,}", I), "[redacted]"),
    (re.compile(r"\b(bearer|basic)\s+[\w.~+/=-]{8,}", I), r"\1 [redacted]"),
    (re.compile(r"\b(api[_-]?key|token|secret|password|passwd|credential|cookie|authorization|sig|signature)"
                r"(\"?\s*[=:]\s*\"?)(?!(?:bearer|basic)\b)[\w.~+/=-]{6,}", I), r"\1\2[redacted]"),
    (re.compile(r"\bsk-[a-z0-9]{16,}", I), "[redacted]"),
]


def _tags(trace: Any) -> dict[str, str]:
    return {**(trace.info.trace_metadata or {}), **(trace.info.tags or {})}


def _when(ms: int | None) -> str | None:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).isoformat() if ms else None


def sessions(client: Any, experiment_name: str) -> dict[str, list[Any]]:
    """The experiment's traces, oldest first, grouped by session (as in backfill_mlflow.py); traces with no
    session tag are kept under "" so they can be reported."""
    exp = client.get_experiment_by_name(experiment_name)
    out: dict[str, list[Any]] = defaultdict(list)
    token = None
    while True:
        page = client.search_traces(locations=[exp.experiment_id], order_by=["timestamp_ms ASC"], page_token=token)
        for t in page:
            out[_tags(t).get(SESSION) or ""].append(t)
        token = page.token
        if not token:
            return dict(out)


def score(value: Any) -> float | None:
    """1, 0.5 or 0, as a number or a text; anything else (a bool, 0.7, "great") is None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    return float(value) if isinstance(value, int | float) and float(value) in VERDICTS else None


def note_of(assessment: Any, note_key: str | None) -> str:
    """The rating's note: `metadata[note_key]`, else its rationale, else the only text in its metadata."""
    meta = assessment.metadata or {}
    if note_key:
        return str(meta.get(note_key) or "").strip()
    texts = [v for v in meta.values() if isinstance(v, str) and v.strip()]
    return (getattr(assessment, "rationale", None) or (texts[0] if len(texts) == 1 else "")).strip()


def ratings(trace: Any, note_key: str | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """The trace's valid `user_feedback` ratings and the reasons the others were left out. Valid: not marked
    invalid, not overridden by another rating, value 1 / 0.5 / 0."""
    found = [a for a in (getattr(trace.info, "assessments", None) or []) if a.name == RATING]
    overridden = {a.overrides for a in found if getattr(a, "overrides", None)}
    kept, left = [], []
    for a in found:
        value = getattr(getattr(a, "feedback", None), "value", getattr(a, "value", None))
        s = score(value)
        if getattr(a, "valid", True) is False or a.assessment_id in overridden:
            continue
        if s is None:
            left.append(f"unknown value {value!r}")
            continue
        kept.append({"id": a.assessment_id, "score": s, "verdict": VERDICTS[s], "note": note_of(a, note_key),
                     "time": _when(getattr(a, "create_time_ms", None))})
    return sorted(kept, key=lambda r: r["time"] or ""), left  # oldest first: a later note is a new message


def redact(text: str) -> str:
    """Every secret form of SECRETS replaced by `[redacted]`."""
    for pattern, repl in SECRETS:
        text = pattern.sub(repl, text)
    return text


def mask(value: Any) -> Any:
    """Tool inputs without secrets or data: a secret-named key's value is `[redacted]`; in SQL text every string
    literal becomes '?' and every number of 3+ digits `?`."""
    if isinstance(value, dict):
        return {k: "[redacted]" if SECRET_KEY.search(str(k)) else mask(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [mask(v) for v in value]
    if isinstance(value, str) and SQL.search(value):
        return SQL_NUMBER.sub("?", SQL_STRING.sub("'?'", value))
    return value


def tool_steps(trace: Any) -> list[str]:
    """One line per TOOL span, in start order: name, ok or error, inputs (never outputs, never error text)."""
    spans = sorted((s for s in trace.data.spans if str(s.span_type) == "TOOL"), key=lambda s: s.start_time_ns or 0)
    lines = []
    for s in spans:
        status = "error" if "ERROR" in str(getattr(s.status, "status_code", "")).upper() else "ok"
        lines.append(f"{s.name} ({status}) {redact(json.dumps(mask(s.inputs), default=str))[:MAX_INPUT]}")
    return lines


def messages_of(trace: Any, verdict: str, notes: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The request, the tool steps (pass, or every trace with feedback off), then one message per note."""
    when = _when(trace.info.request_time)
    out = [{"role": "user", "content": json.loads(trace.data.request)["messages"][-1]["content"], "timestamp": when}]
    if verdict in ("pass", "all"):
        out += [{"role": "tool", "content": line, "timestamp": when} for line in tool_steps(trace)]
    out += [{"role": "user", "content": f"Feedback ({n['verdict']}): {n['note']}", "timestamp": n["time"] or when}
            for n in notes if n["note"]]
    return [dict(m, content=redact(m["content"])) for m in out]


def forget(mem: Any, workspace_id: str, thread_id: str) -> None:
    """Delete a thread's watermark, so memhub reads that trace again on the next run (a failed extraction)."""
    from psycopg import sql
    with mem.store.tx() as cur:
        cur.execute(sql.SQL("DELETE FROM {} WHERE workspace_id = %s AND thread_id = %s").format(mem.store.runs),
                    (workspace_id, thread_id))


def run(mem: Any, client: Any, experiment_name: str, *, workspace_id: str = "research", feedback: bool = True,
        note_key: str | None = None) -> dict[str, dict[str, Any]]:
    """Every rated trace (every trace with a user when `feedback=False`) through `add(infer=True)`; returns, per
    trace id, its verdict and result, why it was skipped, or why it failed (it is read again on the next run)."""
    out: dict[str, dict[str, Any]] = {}
    for session, traces in sessions(client, experiment_name).items():
        for t in traces:
            trace_id, user = t.info.trace_id, _tags(t).get(USER)
            if not session or not user:
                out[trace_id] = {"skipped": "no session" if not session else "no user"}
                continue
            kept: list[dict[str, Any]] = []
            verdict = "all"
            if feedback:
                kept, left = ratings(t, note_key)
                if not kept:
                    out[trace_id] = {"skipped": "; ".join(left) or "unrated"}
                    continue
                verdict = VERDICTS[min(r["score"] for r in kept)]
            evidence = [{"kind": "mlflow_trace", "id": trace_id}] + [
                {"kind": "mlflow_assessment", "id": r["id"], "value": r["verdict"], "score": r["score"]}
                for r in kept]
            thread = f"{session}/{trace_id}/{verdict}"
            m = mem.scope(workspace_id=workspace_id, user_id=user, run_id=session)
            try:
                res = m.add(messages_of(t, verdict, kept), infer=True, thread_id=thread, evidence=evidence)
            except Exception as exc:  # noqa: BLE001 - one trace's failure must not stop the backfill
                forget(mem, workspace_id, thread)
                out[trace_id] = {"verdict": verdict, "failed": f"{type(exc).__name__}: {exc}"}
                continue
            bad = [d.reason for d in res.dropped if d.reason.startswith("bad_output")]
            if bad:
                forget(mem, workspace_id, thread)
                out[trace_id] = {"verdict": verdict, "failed": bad[0], "events": res.events}
                continue
            out[trace_id] = {"verdict": verdict, "events": res.events, "dropped": res.dropped}
    return out


def summary(results: dict[str, dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Counts to compare two runs: traces by outcome and verdict, memories by type and event, drops by reason."""
    out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in results.values():
        outcome = "skipped" if "skipped" in r else "failed" if "failed" in r else r["verdict"]
        out["traces"][outcome] += 1
        for e in r.get("events", []) if "failed" not in r else []:
            out["memories"][f"{e.type} {e.event}"] += 1
        for d in r.get("dropped", []):
            out["dropped"][d.reason.split(":")[0]] += 1
    return {k: dict(sorted(v.items())) for k, v in out.items()}


def main() -> None:  # pragma: no cover - needs a database, MLflow and Azure OpenAI
    import argparse

    import mlflow
    from langchain_openai import AzureChatOpenAI, AzureOpenAIEmbeddings
    from psycopg_pool import ConnectionPool

    from memhub_lite import Memory

    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("--prefix", default="memhub_backfill", help="table_prefix: try a copy before the real one")
    args.add_argument("--no-feedback", action="store_true", help="every trace with a user, ratings ignored")
    args.add_argument("--note-key", help="the assessment metadata key that holds the note")
    args.add_argument("--workspace", default="research")
    a = args.parse_args()
    mem = Memory(db=ConnectionPool(os.environ["DATABASE_URL"]),
                 llm=AzureChatOpenAI(azure_deployment=os.environ["CHAT_DEPLOYMENT"]),
                 embedder=AzureOpenAIEmbeddings(azure_deployment=os.environ["EMBEDDING_DEPLOYMENT"]),
                 config={"memory": str(HERE / "memory.md"), "table_prefix": a.prefix})
    results = run(mem, mlflow.MlflowClient(), os.environ["MLFLOW_EXPERIMENT"], workspace_id=a.workspace,
                  feedback=not a.no_feedback, note_key=a.note_key)
    for trace_id, r in results.items():
        print(trace_id, {k: v for k, v in r.items() if k != "events"})
    print(json.dumps(summary(results), indent=2))


if __name__ == "__main__":
    main()
