"""Example 6: the dream, a curator that tidies each plant's memory when it is due (F14).

    python examples/maintenance/dream.py            # every hour from cron: dreams only where due
    python examples/maintenance/dream.py --force    # by hand: dream now
    # needs DATABASE_URL, Azure OpenAI env and PLANTS (comma-separated workspace ids)

`run(mem, workspaces, force=, tools=)` is the part to copy. Call it the way that suits the app: from cron or a
scheduler, from the app after a ticket closes (`mem.dream_due(ws).due`), or by hand. A call that is not due costs one
query. `tools` are the main agent's own read-only LangChain tools (manual search, trace lookup); the dream looks things
up with them only for an item it is already working on. Everything it proposes waits in `queue()` for a lead.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent


def run(mem: Any, workspaces: list[str], *, force: bool = False, tools: list | None = None) -> dict[str, Any]:
    """One dream per workspace (skipped where not due); prints and returns each `DreamReport`."""
    reports = {}
    for ws in workspaces:
        rep = reports[ws] = mem.dream(ws, force=force, tools=tools)
        if rep.skipped:
            print(f"{ws}: skipped: {rep.skipped}")
        else:
            print(f"{ws}: {dict(rep.counts)} proposals={len(rep.proposals)} drops={len(rep.drops)} "
                  f"tool_calls={rep.tool_calls} {' '.join(rep.notes)}".rstrip())
    return reports


def main() -> None:  # pragma: no cover - needs a database and Azure OpenAI
    from langchain_openai import AzureChatOpenAI, AzureOpenAIEmbeddings
    from psycopg_pool import ConnectionPool

    from memhub_lite import Memory

    mem = Memory(db=ConnectionPool(os.environ["DATABASE_URL"]),
                 llm=AzureChatOpenAI(azure_deployment=os.environ["CHAT_DEPLOYMENT"]),
                 embedder=AzureOpenAIEmbeddings(azure_deployment=os.environ["EMBEDDING_DEPLOYMENT"]),
                 config={"memory": str(HERE / "memory.md")})
    run(mem, os.environ["PLANTS"].split(","), force="--force" in sys.argv, tools=[])  # add the agent's tools here


if __name__ == "__main__":
    main()
