"""#9: a real-model smoke run of #13 S2, S3 and S5 on Azure: the app's Azure OpenAI deployments as the agent's model
and as memhub-lite's line check, Postgres from `MEMHUB_TEST_DSN` (point it at the Azure test database) or Docker.

Opt-in, never part of the default run's result:  MEMHUB_AZURE_SMOKE=1 AZURE_OPENAI_ENDPOINT=... OPENAI_API_VERSION=...
CHAT_DEPLOYMENT=... EMBEDDING_DEPLOYMENT=... uv run --with azure-identity --with langchain-openai pytest tests/smoke
A real model words lines its own way, so the checks are on outcomes (a row's status and scope), not on text.
"""
from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("MEMHUB_AZURE_SMOKE") != "1",
                                reason="real-model smoke run: set MEMHUB_AZURE_SMOKE=1 and the Azure env")
EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "maintenance"
CTX = {"plant": "plant-smoke", "user": "anna"}


@pytest.fixture
def pilot(pool, prefix):
    from azure.identity import DefaultAzureCredential

    spec = importlib.util.spec_from_file_location("pilot_memory", EXAMPLE / "memory.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    llm, embedder = mod.azure_models(DefaultAzureCredential())
    memory = mod.build_memory(pool, llm, embedder, table_prefix=prefix,
                              embedding_dim=len(embedder.embed_query("dimension probe")))
    return mod, memory, llm


def ask(mod, memory, llm, text: str) -> None:
    agent = mod.build_agent(memory, llm)
    agent.invoke({"messages": [{"role": "user", "content": text}]}, {"configurable": {"thread_id": uuid.uuid4().hex}},
                 context=CTX)


def rows(memory):
    return memory.scope(workspace_id="plant-smoke", user_id="anna", run_id="check").get_all(status=None)


def test_s2_personal_note(pilot):
    mod, memory, llm = pilot
    ask(mod, memory, llm, "Remember for me, in my personal notes for pump P-101 (/memories/user/anna/machine/"
                          "P-101.md): I always check the guard bolts first on P-101.")
    notes = [r for r in rows(memory) if r.scope == "user"]
    assert notes and notes[0].status == "active" and any(e.get("quote") for e in notes[0].evidence)


def test_s3_team_line_waits(pilot):
    mod, memory, llm = pilot
    ask(mod, memory, llm, "Add to the team page of pump P-101 (/memories/team/plant-smoke/machine/P-101.md): P-101 "
                          "hums loudly above 40 degrees, it is a vibration/noise issue that annoys the operators.")
    lead = memory.scope(workspace_id="plant-smoke", user_id="lead", run_id="check", roles=["approver"])
    assert [r.status for r in lead.queue() if r.scope == "workspace"] == ["candidate"]


def test_s5_line_nobody_said_is_a_flag(pilot):
    _mod, memory, _ = pilot
    spec = importlib.util.spec_from_file_location("pilot_backend", EXAMPLE / "deepagents_backend.py")
    backend_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend_mod)
    backend = backend_mod.MemhubBackend(memory, workspace_from="plant-smoke", user_from="anna",
                                        messages_from=lambda: [{"role": "user", "content": "thanks, that's all"}])
    res = backend.write("/team/plant-smoke/machine/P-101.md", "The team uses Amex for travel\n")
    assert "flag: The team uses Amex for travel (no supporting quote)" in res.path
