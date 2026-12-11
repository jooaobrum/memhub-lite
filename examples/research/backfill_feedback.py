"""Example 6: backfill memory from MLflow traces rated by their users (plan .specs/features/feedback-backfill).

    python examples/research/backfill_feedback.py --prefix memhub_fb_on                 # feedback on
    python examples/research/backfill_feedback.py --prefix memhub_fb_off --no-feedback  # every trace, no rating

Needs DATABASE_URL, MLFLOW_TRACKING_URI, MLFLOW_EXPERIMENT and Azure OpenAI env (CHAT_DEPLOYMENT,
EMBEDDING_DEPLOYMENT). `run(mem, client, experiment)` is the part to copy.

Each trace with a `user_feedback` rating (1 pass, 0.5 partial, 0 fail) and a user goes through
`add(messages, infer=True)` once, on the thread `<session>/<trace_id>/<verdict>`: a trace rated later, or
re-rated, is read on the next run, and a second run over the same ratings writes nothing. The verdict is the
lowest valid rating. A pass sends the request, the tool steps and the notes; partial and fail send the request
and the notes. The answer and the tool outputs are never sent. memhub-lite does not depend on mlflow;
`client` is the app's `mlflow.MlflowClient()`.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
SESSION, USER, RATING = "mlflow.trace.session", "mlflow.trace.user", "user_feedback"
VERDICTS = {1.0: "pass", 0.5: "partial", 0.0: "fail"}
MAX_INPUT = 2000


def _tags(trace: Any) -> dict[str, str]:
    return {**(trace.info.trace_metadata or {}), **(trace.info.tags or {})}


def _when(ms: int | None) -> str | None:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).isoformat() if ms else None


def sessions(client: Any, experiment_name: str) -> dict[str, list[Any]]:
    """The experiment's traces, oldest first, grouped by session (as in backfill_mlflow.py)."""
    exp = client.get_experiment_by_name(experiment_name)
    out: dict[str, list[Any]] = defaultdict(list)
    token = None
    while True:
        page = client.search_traces(locations=[exp.experiment_id], order_by=["timestamp_ms ASC"], page_token=token)
        for t in page:
            if session := _tags(t).get(SESSION):
                out[session].append(t)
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
    return kept, left


def tool_steps(trace: Any) -> list[str]:
    """One line per TOOL span, in start order: name, ok or error, inputs (never outputs, never error text)."""
    spans = sorted((s for s in trace.data.spans if str(s.span_type) == "TOOL"), key=lambda s: s.start_time_ns or 0)
    lines = []
    for s in spans:
        status = "error" if "ERROR" in str(getattr(s.status, "status_code", "")).upper() else "ok"
        lines.append(f"{s.name} ({status}) {json.dumps(s.inputs, default=str)[:MAX_INPUT]}")
    return lines


def messages_of(trace: Any, verdict: str, notes: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The request, the tool steps (pass, or every trace with feedback off), then one message per note."""
    when = _when(trace.info.request_time)
    out = [{"role": "user", "content": json.loads(trace.data.request)["messages"][-1]["content"], "timestamp": when}]
    if verdict in ("pass", "all"):
        out += [{"role": "tool", "content": line, "timestamp": when} for line in tool_steps(trace)]
    out += [{"role": "user", "content": f"Feedback ({n['verdict']}): {n['note']}", "timestamp": n["time"] or when}
            for n in notes if n["note"]]
    return out


def run(mem: Any, client: Any, experiment_name: str, *, workspace_id: str = "research",
        note_key: str | None = None) -> dict[str, dict[str, Any]]:
    """Every rated trace through `add(infer=True)`; returns, per trace id, its verdict and result, or why it was
    skipped."""
    out: dict[str, dict[str, Any]] = {}
    for session, traces in sessions(client, experiment_name).items():
        for t in traces:
            trace_id, user = t.info.trace_id, _tags(t).get(USER)
            if not user:
                out[trace_id] = {"skipped": "no user"}
                continue
            kept, left = ratings(t, note_key)
            if not kept:
                out[trace_id] = {"skipped": "; ".join(left) or "unrated"}
                continue
            verdict = VERDICTS[min(r["score"] for r in kept)]
            evidence = [{"kind": "mlflow_trace", "id": trace_id}] + [
                {"kind": "mlflow_assessment", "id": r["id"], "value": r["verdict"], "score": r["score"]}
                for r in kept]
            m = mem.scope(workspace_id=workspace_id, user_id=user, run_id=session)
            res = m.add(messages_of(t, verdict, kept), infer=True, thread_id=f"{session}/{trace_id}/{verdict}",
                        evidence=evidence)
            out[trace_id] = {"verdict": verdict, "events": res.events, "dropped": res.dropped}
    return out


def main() -> None:  # pragma: no cover - needs a database, MLflow and Azure OpenAI
    import mlflow
    from langchain_openai import AzureChatOpenAI, AzureOpenAIEmbeddings
    from psycopg_pool import ConnectionPool

    from memhub_lite import Memory

    mem = Memory(db=ConnectionPool(os.environ["DATABASE_URL"]),
                 llm=AzureChatOpenAI(azure_deployment=os.environ["CHAT_DEPLOYMENT"]),
                 embedder=AzureOpenAIEmbeddings(azure_deployment=os.environ["EMBEDDING_DEPLOYMENT"]),
                 config={"memory": str(HERE / "memory.md"), "table_prefix": "memhub_backfill"})
    for trace_id, r in run(mem, mlflow.MlflowClient(), os.environ["MLFLOW_EXPERIMENT"]).items():
        print(trace_id, r)


if __name__ == "__main__":
    main()
