"""Phase 2: the memory index in a middleware. A real `create_deep_agent` with `MemhubBackend` on `/memories/` and
`MemoryIndexMiddleware`; the agent's model is scripted and records the system prompt of every call, so we see what the
agent was given and that it picks pages from the index, reads them, and writes back."""
from __future__ import annotations

import importlib.util
import re
import uuid
from typing import Any

import pytest
from conftest import ROOT
from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, StateBackend
from index_middleware import END, START, MemoryIndexMiddleware
from kit import LEAD_ROLE, MODEL, M
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


def backend_module():
    spec = importlib.util.spec_from_file_location("fab_backend", ROOT / "examples/maintenance/deepagents_backend.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Agent(BaseChatModel):
    steps: list[Any]
    seen: list[str] = []  # noqa: RUF012 - a pydantic field, copied per instance

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        self.seen.append(next((m.content for m in messages if isinstance(m, SystemMessage)), ""))
        step = self.steps.pop(0)
        return ChatResult(generations=[ChatGeneration(message=step(messages) if callable(step) else step)])


def call(name: str, **args: Any) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c-{uuid.uuid4().hex[:8]}"}])


def index_of(system: str) -> str:
    return system[system.index(START):system.index(END) + len(END)]


def last_tool(messages) -> str:
    return next(m.content for m in reversed(messages) if isinstance(m, ToolMessage))


@pytest.fixture
def fab(make):
    mem = make()
    ana = mem.scope(workspace_id="fabA-WA", user_id="ana", run_id="seed")
    lia = mem.scope(workspace_id="fabA-WA", user_id="lia", run_id="seed", roles=[LEAD_ROLE])
    ana.add({"key": "model", "value": "CR-32"}, type="machine_fact", entities=[M("P-101"), MODEL("CR-32")])
    ana.add({"key": "seal", "value": "Flowserve SK-20"}, type="machine_fact", entities=[M("P-101")])
    lia.propose("fault_code", {"code": "E47", "meaning": "contactor K1 failed"}, approve=True)
    ana.add({"content": "check the guard bolts first"}, type="note", entities=[M("P-101")])
    mem.scope(workspace_id="fabB-WB", user_id="diego", run_id="seed").add(
        {"key": "model", "value": "NK-80"}, type="machine_fact", entities=[M("P-101")])
    return mem


def run(mem, says: str, *steps, user="ana", ws="fabA-WA", search_top_k=0, mw=None):
    mw = mw or MemoryIndexMiddleware(mem, workspace_from=lambda c: c["ws"], user_from=lambda c: c["user"],
                                     search_top_k=search_top_k)
    model = Agent(steps=[*steps, AIMessage(content="done")], seen=[])
    backend = backend_module().MemhubBackend(mem, workspace_from=lambda c: c["ws"], user_from=lambda c: c["user"])
    agent = create_deep_agent(model=model, middleware=[mw],
                              backend=CompositeBackend(default=StateBackend(), routes={"/memories/": backend}))
    out = agent.invoke({"messages": [HumanMessage(says)]}, {"configurable": {"thread_id": uuid.uuid4().hex}},
                       context={"ws": ws, "user": user})
    return model.seen, [m.content for m in out["messages"] if isinstance(m, ToolMessage)], mw


def test_x01_index_on_every_model_call(fab, record):
    """X01: every model call of a turn carries the index: team pages with counts, the caller's personal pages."""
    seen, _, mw = run(fab, "hello", call("ls", path="/memories/"))
    assert len(seen) == 2 and all(START in s for s in seen) and mw.renders == 2
    idx = index_of(seen[0])
    assert "Team memory /memories/team/fabA-WA/:" in idx
    assert re.search(r"- machine/P-101\.md: 2 memories, last \d{4}-\d\d-\d\d", idx)
    assert "- model/CR-32.md: 1 memory" in idx and "- general.md: 1 memory" in idx
    assert "Your memory /memories/user/ana/:" in idx and re.search(r"machine/P-101\.md: 1 memory", idx.split(
        "Your memory")[1])
    record(index=idx)


def test_x02_index_isolates_workspaces_and_users(fab):
    """X02: fabB's index never lists fabA pages (same machine id P-101, other model); bruno sees no personal page of
    ana's."""
    seen_b, _, _ = run(fab, "hi", user="diego", ws="fabB-WB")
    idx = index_of(seen_b[0])
    assert "- machine/P-101.md: 1 memory" in idx and "CR-32" not in idx and "- general.md" not in idx
    seen_bruno, _, _ = run(fab, "hi", user="bruno")
    assert index_of(seen_bruno[0]).split("Your memory /memories/user/bruno/:")[1].startswith("\n(no pages yet)")


def test_x03_agent_reads_the_page_the_index_names(fab):
    """X03: the agent picks the page from the index, reads it, and answers from it (CR-32 for fabA, NK-80 for fabB)."""
    def pick(messages):
        system = next(m.content for m in messages if isinstance(m, SystemMessage))
        page = re.search(r"- (machine/P-101\.md):", index_of(system))[1]
        return call("read_file", file_path=f"/memories/team/fabA-WA/{page}")
    _, tools, _ = run(fab, "what model is P-101?", pick)
    assert "model: CR-32" in tools[0] and "seal: Flowserve SK-20" in tools[0] and "NK-80" not in tools[0]
    _, tools_b, _ = run(fab, "what model is P-101?", call("read_file", file_path="/memories/team/fabB-WB/machine/"
                                                                                "P-101.md"), user="diego",
                        ws="fabB-WB")
    assert "model: NK-80" in tools_b[0] and "CR-32" not in tools_b[0]


def test_x04_write_back_refreshes_the_index_in_the_same_turn(fab):
    """X04: the user says a new fact; the agent writes a new page; the next model call of the same turn already lists
    it (the index is rendered per call, never cached)."""
    seen, tools, _ = run(fab, "C-201 seal is Flowserve SK-22 since today.",
                         call("write_file", file_path="/memories/team/fabA-WA/machine/C-201.md",
                              content="seal: Flowserve SK-22\n"))
    assert re.search(r"saved #[0-9a-f]{8}: seal: Flowserve SK-22", tools[0])
    assert "machine/C-201.md" not in index_of(seen[0]) and "- machine/C-201.md: 1 memory" in index_of(seen[1])


def test_x05_agent_line_without_user_words_is_a_flag(fab):
    """X05: a line the user never said (the agent's own guess) is kept as a flag for review, not as memory."""
    _, tools, _ = run(fab, "what lubricant does C-201 use?",
                      call("write_file", file_path="/memories/team/fabA-WA/machine/C-201.md",
                           content="lubricant: ISO VG 46\n"))
    assert tools[0].count("flag") >= 1 and "saved" not in tools[0]
    lia = fab.scope(workspace_id="fabA-WA", user_id="lia", run_id="r", roles=[LEAD_ROLE])
    assert any(r.status == "flag" and "ISO VG 46" in r.content for r in lia.queue())


def plain(tool_content: str) -> str:
    """A read_file result without deepagents' line-number gutter: the page as it is written back."""
    return "\n".join(re.sub(r"^\s*\d+(?:\.\d+)?\t", "", ln) for ln in tool_content.splitlines()
                     if not re.match(r"^@@ .* @@$", ln)) + "\n"


def test_x06_pending_team_line_enters_index_after_approval(fab):
    """X06: a blind whole-page write over an existing page is refused (stale stamp); after reading it, the appended
    team line waits for review and is not counted in the index until the lead approves it."""
    line = "careful: lock out the motor before opening any pump"
    general = "/memories/team/fabA-WA/general.md"
    seen, tools, _ = run(fab, line, call("write_file", file_path=general, content=line + "\n"),
                         call("read_file", file_path=general),
                         lambda msgs: call("write_file", file_path=general, content=plain(last_tool(msgs)) + line + "\n"),
                         call("ls", path="/"))
    assert "page changed since you read it" in tools[0]
    assert "pending review" in tools[2]
    assert "- general.md: 1 memory" in index_of(seen[-1])
    lia = fab.scope(workspace_id="fabA-WA", user_id="lia", run_id="r", roles=[LEAD_ROLE])
    [pending] = [r for r in lia.queue() if r.type == "safety"]
    lia.approve(pending.id)
    seen2, _, _ = run(fab, "hi")
    assert "- general.md: 2 memories" in index_of(seen2[0])


def test_x07_search_hits_in_the_index(fab):
    """X07: with search_top_k the index also carries the top memories for the last user message (recall with no tool
    call)."""
    seen, _, _ = run(fab, "what does fault E47 mean?", search_top_k=3)
    idx = index_of(seen[0])
    assert "Relevant memories:" in idx and "- [fault_code] E47: contactor K1 failed" in idx


def test_x08_memory_outage_does_not_break_the_agent(fab):
    """X08: with the database pool closed the index says memory is unavailable and the agent still answers."""
    fab.store.db.close()
    seen, _, _ = run(fab, "hello")
    assert "memory unavailable" in index_of(seen[0])
