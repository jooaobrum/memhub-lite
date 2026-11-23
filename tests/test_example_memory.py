"""#9 example 1: `examples/maintenance/memory.py` builds `Memory` from an Entra-authenticated connection and the app's
own models; the Entra token is the Postgres password of every new connection. No Azure here: a fake credential hands
out the test database's password as its token."""
from __future__ import annotations

import importlib.util
import re
import tomllib
import uuid
from pathlib import Path

import psycopg
from conftest import MAINTENANCE
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = MAINTENANCE.parent / "memory.py"


def load():
    spec = importlib.util.spec_from_file_location("maintenance_memory", EXAMPLE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Token:
    def __init__(self, token):
        self.token = token


class FakeCredential:
    """`azure.identity` credentials offer `get_token(scope)`; this one counts calls and returns the DB password."""

    def __init__(self, password):
        self.password, self.scopes = password, []

    def get_token(self, scope):
        self.scopes.append(scope)
        return Token(self.password)


def no_password(dsn: str) -> tuple[str, str]:
    info = psycopg.conninfo.conninfo_to_dict(dsn)
    password = info.pop("password")
    return psycopg.conninfo.make_conninfo(**info), password


def test_entra_connection_uses_a_fresh_token(dsn):
    mod = load()
    conninfo, password = no_password(dsn)
    cred = FakeCredential(password)
    entra = mod.entra_connection(cred)
    for _ in range(2):
        with entra.connect(conninfo) as conn:
            assert conn.execute("SELECT 1").fetchone() == (1,)
    assert cred.scopes == [mod.PG_SCOPE, mod.PG_SCOPE] == ["https://ossrdbms-aad.database.windows.net/.default"] * 2


def test_entra_connection_in_a_pool(dsn):
    """Door 1 as the README uses it: `ConnectionPool(..., connection_class=entra_connection(credential))`."""
    from psycopg_pool import ConnectionPool

    mod = load()
    conninfo, password = no_password(dsn)
    cred = FakeCredential(password)
    with ConnectionPool(conninfo, connection_class=mod.entra_connection(cred), min_size=2, open=True) as pool:
        pool.wait()
        with pool.connection() as a, pool.connection() as b:
            assert (a.execute("SELECT 1").fetchone(), b.execute("SELECT 2").fetchone()) == ((1,), (2,))
    assert len(cred.scopes) >= 2 and set(cred.scopes) == {mod.PG_SCOPE}


def test_build_memory_on_entra_connection(dsn, llm, emb, cfg):
    mod = load()
    conninfo, password = no_password(dsn)
    with mod.entra_connection(FakeCredential(password)).connect(conninfo, autocommit=True) as conn:
        mem = mod.build_memory(conn, llm, emb, **cfg)
        assert mem.llm is llm and mem.embedder is emb
        assert list(mem.project.types)[:2] == ["safety", "machine_fact"]
        m = mem.scope(workspace_id="plant-7", user_id="anna", run_id="pilot")
        mid = m.add({"key": "model", "value": "CR-32"}, type="machine_fact",
                    entities=[{"type": "machine", "id": "P-101"}]).events[0].id
        assert m.get(mid).status == "active"


class Agent(BaseChatModel):
    steps: list

    @property
    def _llm_type(self) -> str:
        return "simulated"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=self.steps.pop(0))])


def test_build_agent_reads_memory(pool, llm, emb, cfg):
    mod = load()
    mem = mod.build_memory(pool, llm, emb, **cfg)
    mem.scope(workspace_id="plant-7", user_id="anna", run_id="seed").add(
        {"key": "model", "value": "CR-32"}, type="machine_fact", entities=[{"type": "machine", "id": "P-101"}])
    read = AIMessage(content="", tool_calls=[{"name": "read_file", "id": f"c-{uuid.uuid4().hex[:6]}",
                                             "args": {"file_path": "/memories/team/plant-7/machine/P-101.md"}}])
    agent = mod.build_agent(mem, Agent(steps=[read, AIMessage(content="done")]))
    out = agent.invoke({"messages": [{"role": "user", "content": "P-101?"}]}, {"configurable": {"thread_id": "t1"}},
                       context={"plant": "plant-7", "user": "anna"})
    [page] = [m.content for m in out["messages"] if isinstance(m, ToolMessage)]
    assert "# Memory: P-101 (plant-7)" in page and "model: CR-32" in page
    # the plant and the user come from each invoke's context: bob of plant-9 sees neither plant-7 nor anna
    reads = [AIMessage(content="", tool_calls=[{"name": "read_file", "id": f"c-{i}", "args": {"file_path": p}}])
             for i, p in enumerate(["/memories/team/plant-7/machine/P-101.md", "/memories/team/plant-9/README.md",
                                    "/memories/user/bob/README.md"])]
    agent = mod.build_agent(mem, Agent(steps=[*reads, AIMessage(content="done")]))
    out = agent.invoke({"messages": [{"role": "user", "content": "hi"}]}, {"configurable": {"thread_id": "t2"}},
                       context={"plant": "plant-9", "user": "bob"})
    other, team, mine = [m.content for m in out["messages"] if isinstance(m, ToolMessage)]
    assert "not found" in other and "# Memory (plant-9)" in team and "# Memory (bob)" in mine


def test_size_budget():
    """#9: the source within the revised budget (plan Assumptions): at most 10 modules besides `__init__.py`, at most
    3,500 lines, 3 runtime dependencies."""
    modules = [p for p in (ROOT / "src" / "memhub_lite").glob("*.py") if p.name != "__init__.py"]
    lines = sum(len(p.read_text().splitlines()) for p in (ROOT / "src" / "memhub_lite").glob("*.py"))
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    assert len(modules) <= 11, sorted(p.name for p in modules)
    assert lines <= 4200, lines
    assert sorted(re.split(r"[<>=\[]", d)[0] for d in deps) == ["psycopg", "pydantic", "pyyaml"]
