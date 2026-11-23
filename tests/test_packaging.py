"""Install from the repo and what the package imports (checks C1, C2)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPORTS = ["Memory", "WriteResult", "Event", "Dropped", "Record", "Hit", "MemhubError", "ValidationError", "ConfigError", "Forbidden",
           "SchemaError", "NotFound"]


def test_clean_install_exports_and_three_dependencies(tmp_path):
    venv = tmp_path / "venv"
    subprocess.run(["uv", "venv", "-q", str(venv)], check=True)
    py = venv / "bin" / "python"
    subprocess.run(["uv", "pip", "install", "-q", "--no-cache", "--python", str(py), str(ROOT)], check=True)
    script = textwrap.dedent(f"""
        import json, re
        from importlib.metadata import requires
        import memhub_lite
        names = {EXPORTS!r}
        missing = [n for n in names if not hasattr(memhub_lite, n)]
        exec("from memhub_lite import " + ", ".join(names))
        reqs = sorted(re.split(r"[<>=!~ \\[;]", r)[0].lower() for r in requires("memhub-lite") if "extra ==" not in r)
        print(json.dumps({{"missing": missing, "requires": reqs}}))
    """)
    out = subprocess.run([str(py), "-c", script], check=True, capture_output=True, text=True, cwd=tmp_path)
    got = json.loads(out.stdout)
    assert got == {"missing": [], "requires": ["psycopg", "pydantic", "pyyaml"]}


def test_no_forbidden_modules_after_calls(dsn, prefix):
    script = textwrap.dedent("""
        import json, os, sys
        from contextlib import contextmanager
        import psycopg
        from memhub_lite import Memory

        class Pool:
            def __init__(self, dsn):
                self.conn = psycopg.connect(dsn, autocommit=True)
            @contextmanager
            def connection(self):
                yield self.conn

        class Llm:
            def with_structured_output(self, schema, **kw):
                return self

        class Emb:
            def embed_query(self, text):
                return [0.25] * 16

        mem = Memory(db=Pool(os.environ["DSN"]), llm=Llm(), embedder=Emb(),
                     config={"table_prefix": os.environ["PREFIX"], "embedding_dim": 16})
        m = mem.scope(workspace_id="w", user_id="u", run_id="r")
        mid = m.add("hello").events[0].id
        m.get(mid)
        m.history(mid)
        bad = ["psycopg_pool", "pgvector", "langchain_core", "langchain"]
        print(json.dumps(sorted(n for n in bad if n in sys.modules)))
    """)
    env = {**os.environ, "DSN": dsn, "PREFIX": prefix}
    out = subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True, env=env,
                         cwd=ROOT / "tests")
    assert json.loads(out.stdout) == []


def test_stopwords_in_wheel(tmp_path):
    """C43 (F3): the stopword lists ship as package data."""
    import zipfile

    subprocess.run(["uv", "build", "-q", "--wheel", "--out-dir", str(tmp_path), str(ROOT)], check=True)
    wheel = next(tmp_path.glob("*.whl"))
    names = set(zipfile.ZipFile(wheel).namelist())
    assert {f"memhub_lite/stopwords/{lang}.txt" for lang in ("en", "fr", "it")} <= names
    assert "memhub_lite/stopwords/pt.txt" not in names


def test_deepagents_extra():
    """#13: deepagents is an extra (and a dev dependency), never a runtime dependency."""
    import tomllib

    py = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())
    assert py["project"]["optional-dependencies"]["deepagents"] == ["deepagents>=0.7.41,<0.8"]
    assert "deepagents>=0.7.41,<0.8" in py["tool"]["uv"]["dev-dependencies"]
    assert not any("deepagents" in d for d in py["project"]["dependencies"])
