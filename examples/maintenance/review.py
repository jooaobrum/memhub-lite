"""The lead's review loop (PRD "Public API": queue, approve, reject).

    python examples/maintenance/review.py     # needs DATABASE_URL and Azure OpenAI env; see main()

`run(mem)` is the part to copy: two fixes wait for review; the lead reads the queue, approves the first with an
edited step (one transaction: checked, re-embedded, the proposed text kept in history) and rejects the second.
Approve and reject need the approver role (`roles.approve` in memhub.yaml, default "approver").
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent

FIXES = [
    {"symptom": "XXX",
     "steps": [{"cause": "DSQPODPO", "action": "IODSQOIDIQ"}, {"cause": "BBBBBB", "action": "9DSIQJDIJ"}],
     "failure_mode": "vibration/noise", "outcome": "solved"},
    {"symptom": "noise at start-up", "steps": [{"cause": "guess: bearing", "action": "check lubrication"}],
     "failure_mode": "vibration/noise", "outcome": "solved"},
]


def run(mem: Any) -> dict[str, Any]:
    """Review calls on any `Memory` built over this folder's memory.md, where every fix waits for a lead."""
    importer = mem.scope(workspace_id="plant-a", user_id="import-bot", run_id="import-11-14")
    for fix in FIXES:
        importer.add(fix, type="fix", entities=[{"type": "machine", "id": "ABC123"}])

    lead = mem.scope(workspace_id="plant-a", user_id="lead-03", run_id="review-11-15", roles=["approver"])
    waiting = lead.queue()                                       # oldest first
    first, second = waiting[0], waiting[1]
    steps = [*first.payload["steps"][:-1], {**first.payload["steps"][-1], "action": "9DSIQJDIJ, torque 45 Nm"}]
    approved = lead.approve(first.id, fields={"steps": steps})  # edit and approve in one go
    rejected = lead.reject(second.id)                            # stays findable: a repeat can be refused
    return {"queue": waiting, "approved": approved, "rejected": rejected, "history": lead.history(first.id)}


def main() -> None:  # pragma: no cover - needs a database and Azure OpenAI
    from langchain_openai import AzureChatOpenAI, AzureOpenAIEmbeddings
    from psycopg_pool import ConnectionPool

    from memhub_lite import Memory

    pool = ConnectionPool(os.environ["DATABASE_URL"])
    mem = Memory(db=pool, llm=AzureChatOpenAI(azure_deployment=os.environ["CHAT_DEPLOYMENT"]),
                 embedder=AzureOpenAIEmbeddings(azure_deployment=os.environ["EMBEDDING_DEPLOYMENT"]),
                 config={"memory": str(HERE / "memory.md")})
    out = run(mem)
    print("approved:", out["approved"].content)
    print("rejected:", out["rejected"].content)


if __name__ == "__main__":
    main()
