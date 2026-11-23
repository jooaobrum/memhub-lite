"""E2E suite fixtures. Run: `uv run pytest .specs/e2e-tests -p no:cacheprovider` (Postgres from `$MEMHUB_TEST_DSN` or
Docker, as the unit tests). The live layer (`test_07_openai_live.py`) reads `OPENAI_API_KEY` from the env or `.env`."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "tests")]

from fakes import DuckPool
from kit import DIMS, LEAD_ROLE, ConceptEmbeddings, KeywordOnlyEmbeddings, RuleLLM
from pg import drop_prefix, new_prefix, postgres_dsn

FAB_MD = HERE / "fab.md"
RESULTS: list[dict] = []


def _dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))


_dotenv()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """No stray memhub.yaml or MEMHUB_* setting leaks into a test: each runs in its own working directory."""
    for k in list(os.environ):
        if k.startswith("MEMHUB_") and k != "MEMHUB_TEST_DSN":
            monkeypatch.delenv(k)
    monkeypatch.chdir(tmp_path)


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
def make(pool, prefix):
    """`make(embedder=..., llm=..., **config)` -> Memory on this test's prefix with fab.md."""
    from memhub_lite import Memory

    def build(embedder=None, llm=None, dims=DIMS, **config):
        cfg = {"table_prefix": prefix, "embedding_dim": dims, "memory": str(FAB_MD),
               "roles": {"approve": LEAD_ROLE}, **config}
        return Memory(db=pool, llm=llm or RuleLLM(), embedder=embedder or ConceptEmbeddings(dims), config=cfg)
    return build


@pytest.fixture(params=["keywords", "embeddings"])
def mode(request):
    """The search phases: keywords only (an embedder with no semantic signal), then concept embeddings."""
    return request.param


@pytest.fixture
def embedder_for():
    return lambda mode: KeywordOnlyEmbeddings() if mode == "keywords" else ConceptEmbeddings()


@pytest.fixture
def record(request):
    """`record(**facts)`: kept with the test's outcome in `.specs/e2e-tests/results.json` for REPORT.md."""
    facts: dict = {}
    request.node._facts = facts
    return facts.update


def pytest_runtest_logreport(report):
    if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
        xfail = getattr(report, "wasxfail", None)
        RESULTS.append({"id": report.nodeid.split("e2e-tests/")[-1], "outcome": report.outcome,
                        "seconds": round(report.duration, 2),
                        "xfail": xfail, "error": str(report.longrepr).splitlines()[-1][:300] if report.failed else None})


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    out = yield
    rep = out.get_result()
    if rep.when == "call":
        doc = (item.function.__doc__ or "").strip().splitlines()
        RESULTS_DOC[item.nodeid.split("e2e-tests/")[-1]] = {"doc": doc[0] if doc else "",
                                                           "facts": getattr(item, "_facts", {})}


RESULTS_DOC: dict[str, dict] = {}


def pytest_sessionfinish(session):
    if not RESULTS:
        return
    for r in RESULTS:
        r.update(RESULTS_DOC.get(r["id"], {}))
    path = HERE / "results" / f"{os.environ.get('E2E_RESULTS', 'results')}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(RESULTS, indent=1, default=str))
