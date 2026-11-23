"""Example 5: backfill memory from past agent sessions in MLflow (PRD "Integration examples").

    python examples/maintenance/backfill_mlflow.py   # needs DATABASE_URL, MLFLOW_TRACKING_URI and Azure OpenAI env

`run(mem, client, experiment_name)` is the part to copy. It reads the experiment's traces oldest first, groups them
by session, and sends each session through `add(messages, infer=True)` with `thread_id` = the session. Each message
carries its trace time, so memories keep the date they happened on (L19), and evidence points back to the traces.
A thread is extracted once (L18): running the backfill again writes nothing. memhub-lite does not depend on mlflow;
`client` is the app's `mlflow.MlflowClient()`.

Where the text sits: adapt `_user_text` / `_answer_text` to where your agent writes the user message and the
answer. The `machine_id` tag is an example; use whatever tag your traces carry. Try it on a copy first:
`Memory(..., config={"table_prefix": "memhub_backfill"})`, check `dropped` and `queue()`, then run on the real prefix.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
SESSION, USER = "mlflow.trace.session", "mlflow.trace.user"


def _user_text(trace: Any) -> str:
    return json.loads(trace.data.request)["messages"][-1]["content"]


def _answer_text(trace: Any) -> str:
    return json.loads(trace.data.response)["content"]


def _tags(trace: Any) -> dict[str, str]:
    return {**(trace.info.trace_metadata or {}), **(trace.info.tags or {})}


def sessions(client: Any, experiment_name: str) -> dict[str, list[Any]]:
    """The experiment's traces, oldest first, grouped by session (sessions in the order they started)."""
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


def messages_of(traces: list[Any]) -> list[dict[str, str]]:
    """One user message and one answer per trace, each stamped with the trace's request time."""
    out = []
    for t in traces:
        when = datetime.fromtimestamp(t.info.request_time / 1000, tz=UTC).isoformat()
        out += [{"role": "user", "content": _user_text(t), "timestamp": when},
                {"role": "assistant", "content": _answer_text(t), "timestamp": when}]
    return out


def run(mem: Any, client: Any, experiment_name: str, *, workspace_id: str = "plant-a") -> dict[str, Any]:
    """Every session of the experiment through `add(infer=True)`, oldest first; returns each session's result."""
    results = {}
    for session, traces in sessions(client, experiment_name).items():
        tags = _tags(traces[0])
        m = mem.scope(workspace_id=workspace_id, user_id=tags.get(USER, "unknown"), run_id=session)
        results[session] = m.add(
            messages_of(traces), infer=True, thread_id=session,
            entities=[{"type": "machine", "id": tags["machine_id"]}] if "machine_id" in tags else None,
            evidence=[{"kind": "mlflow_trace", "id": t.info.trace_id} for t in traces])
    return results


def main() -> None:  # pragma: no cover - needs a database, MLflow and Azure OpenAI
    import mlflow
    from langchain_openai import AzureChatOpenAI, AzureOpenAIEmbeddings
    from psycopg_pool import ConnectionPool

    from memhub_lite import Memory

    mem = Memory(db=ConnectionPool(os.environ["DATABASE_URL"]),
                 llm=AzureChatOpenAI(azure_deployment=os.environ["CHAT_DEPLOYMENT"]),
                 embedder=AzureOpenAIEmbeddings(azure_deployment=os.environ["EMBEDDING_DEPLOYMENT"]),
                 config={"memory": str(HERE / "memory.md"), "table_prefix": "memhub_backfill"})
    for session, res in run(mem, mlflow.MlflowClient(), os.environ["MLFLOW_EXPERIMENT"]).items():
        print(session, [e.event for e in res.events], [d.reason for d in res.dropped])


if __name__ == "__main__":
    main()
