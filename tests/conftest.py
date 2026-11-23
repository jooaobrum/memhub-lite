from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fakes import DuckPool, FakeChatModel, FakeEmbeddings
from pg import drop_prefix, new_prefix, postgres_dsn
from seed import make, plant, pm, rv  # noqa: F401 - fixtures for the F3-F7 tests

DIMS = 16
FACT_MD = Path(__file__).parent / "fixtures" / "fact.md"
MAINTENANCE = Path(__file__).resolve().parents[1] / "examples" / "maintenance" / "memory.md"
# the maintenance memory.md as F2-F8 shipped it (fix, machine_fact, profile, areas): the type tests keep using it after
# #13 rewrote the example (sections, known_issue, fault_code, no areas)
MAINTENANCE_F2 = Path(__file__).parent / "fixtures" / "maintenance_f2.md"


@pytest.fixture(autouse=True)
def project_file(monkeypatch):
    """Every `Memory` needs a memory.md (F2): by default a project that declares only `fact: "{content}"`."""
    monkeypatch.setenv("MEMHUB_MEMORY", str(FACT_MD))


@pytest.fixture(scope="session")
def dsn():
    url, stop = postgres_dsn(os.environ)
    yield url
    stop()


@pytest.fixture
def prefix(dsn):
    p = new_prefix()
    yield p
    drop_prefix(dsn, p)


@pytest.fixture
def pool(dsn):
    p = DuckPool(dsn)
    yield p
    p.close()


@pytest.fixture
def emb():
    return FakeEmbeddings(dims=DIMS)


@pytest.fixture
def llm():
    return FakeChatModel()


@pytest.fixture
def cfg(prefix):
    return {"table_prefix": prefix, "embedding_dim": DIMS}


@pytest.fixture
def mem(pool, llm, emb, cfg):
    from memhub_lite import Memory

    return Memory(db=pool, llm=llm, embedder=emb, config=cfg)


@pytest.fixture
def m(mem):
    return mem.scope(workspace_id="plant-a", user_id="tech-42", run_id="ticket-881", agent_id="agent-1")
