"""F6 S8: `examples/maintenance/review.py` runs with fake models on the test database (AC 24)."""
from __future__ import annotations

import importlib.util

from conftest import MAINTENANCE

from memhub_lite import Memory

REVIEW = MAINTENANCE.parent / "review.py"


def test_example_review_runs(pool, llm, emb, cfg):
    spec = importlib.util.spec_from_file_location("maintenance_review", REVIEW)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    mem = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(MAINTENANCE)})
    out = module.run(mem)
    assert [r.status for r in out["queue"]] == ["candidate", "candidate"]
    assert (out["approved"].status, out["approved"].version) == ("active", 2)
    assert out["approved"].content.endswith("torque 45 Nm")
    assert out["rejected"].status == "rejected"
    assert [(h.version, h.status) for h in out["history"]] == [(1, "archived"), (2, "active")]
    assert llm.invokes == 0
