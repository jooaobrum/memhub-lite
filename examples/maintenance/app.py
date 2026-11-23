"""Example 2: call memhub-lite yourself (PRD "Integration examples").

    python examples/maintenance/app.py        # needs DATABASE_URL and Azure OpenAI env; see main()

`run(mem)` is the part to copy: import a fix confirmed in work orders (no model call), learn from a closed support
chat (`infer=True`), then look up what is known about P-101 before the next answer.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent

WORK_ORDER_FIX = {
    "symptom": "XXX",
    "steps": [{"cause": "DSQPODPO", "action": "IODSQOIDIQ"}, {"cause": "BBBBBB", "action": "9DSIQJDIJ"}],
    "failure_mode": "vibration/noise",
    "outcome": "solved",
}

CHAT = [
    {"role": "user", "content": "P-101 is vibrating at 7.2 mm/s again. I'm on night shift, I cover the pumps on line 2."},
    {"role": "assistant", "content": "Could be bearing wear or misalignment. Check lubrication too."},
    {"role": "user", "content": "Bearings are fine. Laser alignment shows a 0.3 mm offset on the coupling."},
    {"role": "assistant", "content": "Realign under 0.05 mm and re-torque the base bolts."},
    {"role": "user", "content": "Done: realigned to 0.04 mm, base bolts at 80 Nm. Vibration down to 2.1 mm/s, solved. "
                                "P-101 is a Grundfos CR-32 with a Flowserve seal."},
    {"role": "assistant", "content": "Great, logged."},
]

P101 = {"type": "machine", "id": "P-101"}


def run(mem: Any) -> dict[str, Any]:
    """The direct calls of example 2, on any `Memory` built over this folder's memory.md."""
    importer = mem.scope(workspace_id="plant-a", user_id="import-bot", run_id="import-11-14")
    imported = importer.add(WORK_ORDER_FIX, type="fix",
                            entities=[{"type": "machine", "id": "ABC123"}, {"type": "machine", "id": "ABC124"}],
                            evidence=[{"kind": "work_order", "id": "WO_123"}, {"kind": "work_order", "id": "WO_124"}])

    tech = mem.scope(workspace_id="plant-a", user_id="tech-42", run_id="ticket-881")
    learned = tech.add(CHAT, infer=True, entities=[P101])

    hits = tech.search("P-101 vibrates again, what fixed it last time?", widen=True, top_k=5,
                       filters={"entities": [P101]})
    return {"imported": imported, "learned": learned, "hits": hits}


def main() -> None:  # pragma: no cover - needs a database and Azure OpenAI
    from langchain_openai import AzureChatOpenAI, AzureOpenAIEmbeddings
    from psycopg_pool import ConnectionPool

    from memhub_lite import Memory

    pool = ConnectionPool(os.environ["DATABASE_URL"])
    mem = Memory(db=pool, llm=AzureChatOpenAI(azure_deployment=os.environ["CHAT_DEPLOYMENT"]),
                 embedder=AzureOpenAIEmbeddings(azure_deployment=os.environ["EMBEDDING_DEPLOYMENT"]),
                 config={"memory": str(HERE / "memory.md")})
    out = run(mem)
    print([e.event for e in out["imported"].events], [e.event for e in out["learned"].events])
    for d in out["learned"].dropped:
        print("dropped:", d.reason)
    for h in out["hits"]:
        print(h.tier, h.matched_by, h.content)


if __name__ == "__main__":
    main()
