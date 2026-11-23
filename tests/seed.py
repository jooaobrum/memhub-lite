"""Rows written straight through `Store.insert`, so a test sets status, scope, entities, areas, observed_at and the
exact embedding (similarity to `emb.axis()`) without going through reconcile."""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from memhub_lite import Memory

PLANT = Path(__file__).parent / "fixtures" / "plant.md"
REVIEW_MD = Path(__file__).parent / "fixtures" / "review.md"  # one type per review rule (F6, F7)
A42 = {"workspace_id": "plant-a", "user_id": "tech-42", "run_id": "ticket-881"}
QUERY_SIM = 1.0


def seed(mem: Memory, content: str, *, sim: float | None = None, type: str = "fact", scope: str = "workspace",
         status: str = "active", workspace_id: str = "plant-a", user_id: str = "tech-42", run_id: str = "seed",
         entities: list | None = None, areas: list | None = None, observed_at=None, payload: dict | None = None,
         memory_id: str | None = None, version: int = 1, created_by: str | None = None) -> str:
    emb = mem.embedder
    vec = emb.at(sim) if sim is not None else emb._vec(content)
    return mem.store.insert(memory_id=memory_id or str(uuid.uuid4()), version=version, type=type, scope=scope,
                            workspace_id=workspace_id, user_id=user_id, status=status, content=content,
                            payload=payload or {"content": content}, embedding=vec, run_id=run_id, agent_id=None,
                            created_by=created_by or user_id, entities=entities or [], areas=areas or [],
                            evidence=[], observed_at=observed_at)


def machine(mid: str) -> dict:
    return {"type": "machine", "id": mid}


@pytest.fixture
def make(pool, llm, emb, cfg):
    """A `Memory` over review.md, with config overrides (e.g. `review="none"`)."""
    def build(**config):
        return Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(REVIEW_MD), **config})
    return build


@pytest.fixture
def rv(make):
    return make()


@pytest.fixture
def plant(pool, llm, emb, cfg):
    return Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(PLANT)})


@pytest.fixture
def pm(plant):
    return plant.scope(**A42)
