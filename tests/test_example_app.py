"""F5 S8: example 2 (`examples/maintenance/app.py`) runs with fake models on the test database (check C17)."""
from __future__ import annotations

import importlib.util

from conftest import MAINTENANCE

from memhub_lite import Memory
from memhub_lite.extract import Extraction, messages

APP = MAINTENANCE.parent / "app.py"


def load_app():
    spec = importlib.util.spec_from_file_location("maintenance_app", APP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_example_app_runs(pool, llm, emb, cfg):
    app = load_app()
    ids = [m.id for m in messages(app.CHAT)]
    llm.queue.append(Extraction.model_validate({"candidates": [
        {"type": "machine_fact", "fields": {"key": "seal", "value": "Flowserve"},
         "quotes": [{"message_id": ids[4], "quote": "with a Flowserve seal"}]},
        {"type": "profile", "fields": {"key": "shift", "content": "night shift"},
         "quotes": [{"message_id": ids[0], "quote": "I'm on night shift"}]},
    ]}))
    # fake vectors carry no meaning: the question is pinned to the profile's vector, as a real embedder would place it
    emb.pinned["P-101 vibrates again, what fixed it last time?"] = emb._vec("night shift")
    mem = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(MAINTENANCE)})
    out = app.run(mem)
    assert [e.event for e in out["imported"].events] == ["PENDING"]
    # machine_fact is saved at once (#13 memory.md: `review: false`); the profile is the user's own
    assert [e.event for e in out["learned"].events] == ["ADD", "ADD"] and out["learned"].dropped == []
    assert [(h.content, h.tier) for h in out["hits"]] == [("night shift", "subject")]
