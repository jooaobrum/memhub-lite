"""#13 end to end: a deepagents agent keeps its memory as files under `/memories/`; memhub-lite stores it in Postgres
and decides what becomes memory (checks C6-C25 of `.specs/features/deepagents-backend`).

Every scenario runs a real `create_deep_agent` with `CompositeBackend(default=StateBackend(), routes={"/memories/":
MemhubBackend(...)})`: the agent's own tools, the backend, `Memory` on the test Postgres (own `table_prefix`), and
`Memory.queue/approve/reject` as the reviewer. Two models are simulated: the agent's model picks its tool calls from
what it just read (as a model would), and the line check (`Memory.llm`) is scripted; its queue is asserted empty after
every turn. Seed: P-101 and P-102 (model CR-32), a shared fix on both, one CR-32 known issue, one P-101 known issue,
a plant-wide safety line and Anna's profile.
"""
from __future__ import annotations

import importlib.util
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, StateBackend
from fakes import FakeChatModel
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from memhub_lite import Memory, NotFound, ValidationError

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "maintenance"
CTX = {"plant": "plant-7", "user": "anna"}
ANNA = {"workspace_id": "plant-7", "user_id": "anna", "run_id": "e2e"}
LEAD = {"workspace_id": "plant-7", "user_id": "lead-03", "run_id": "review", "roles": ["approver"]}
TODAY = datetime.now(UTC).date().isoformat()
TEAM, ME = "/memories/team/plant-7", "/memories/user/anna"
P101, P102 = f"{TEAM}/machine/P-101.md", f"{TEAM}/machine/P-102.md"
FIX = {"symptom": "trips on E47 at start", "fault_code": "E47",
       "steps": [{"cause": "worn contactor K1", "action": "replace K1"}], "failure_mode": "won't start/trips",
       "outcome": "solved"}


# --- the simulated agent ----------------------------------------------------------------------------------------


class Agent(BaseChatModel):
    """The agent's model: each step sees the conversation so far and returns the next message, as a model would."""

    steps: list[Any]

    @property
    def _llm_type(self) -> str:
        return "simulated"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        step = self.steps.pop(0)
        return ChatResult(generations=[ChatGeneration(message=step(messages) if callable(step) else step)])


def call(name: str, **args: Any) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call-{uuid.uuid4().hex[:8]}"}])


def last_tool(messages: list) -> str:
    return next(m.content for m in reversed(messages) if isinstance(m, ToolMessage))


def plain(tool_content: str) -> str:
    """A `read_file` result without deepagents' `@@ lines @@` window and line-number gutter: the page as written back."""
    return "\n".join(re.sub(r"^\s*\d+(?:\.\d+)?\t", "", ln) for ln in tool_content.splitlines()
                     if not re.match(r"^@@ .* @@$", ln)) + "\n"


def line_id(page: str, text: str) -> str:
    return re.search(rf"#([0-9a-f]{{8,}}) \[\w+\] [^\n]*{re.escape(text)}", page).group(1)


def page_line(tool_content: str, text: str) -> str:
    return next(ln for ln in plain(tool_content).splitlines() if text in ln and ln.startswith("#"))


def append(path: str, line: str):
    """Read the page (the previous step), then write it back whole with one line added."""
    return lambda messages: call("write_file", file_path=path, content=plain(last_tool(messages)) + line + "\n")


def replace_line(path: str, text: str, new):
    """Read the page (the previous step), then `edit_file` the line holding `text` into `new(that line)`."""
    def step(messages):
        old = page_line(last_tool(messages), text)
        return call("edit_file", file_path=path, old_string=old, new_string=new(old))
    return step


def drop_line(path: str, text: str):
    """`edit_file` removing the whole line holding `text` (its newline too)."""
    return replace_line_with_newline(path, text, "")


def replace_line_with_newline(path: str, text: str, new: str):
    def step(messages):
        old = page_line(last_tool(messages), text)
        return call("edit_file", file_path=path, old_string=old + "\n", new_string=new)
    return step


def said(type_: str, quote: str, **fields) -> dict:
    """The scripted line check: one memory of `type_` quoting the user."""
    return {"memory": {"type": type_, "fields": fields or {"content": quote}, "quote": quote}}


NOTHING = {"memory": None}


# --- the ledger -------------------------------------------------------------------------------------------------


def load_backend_module():
    spec = importlib.util.spec_from_file_location("e2e_deepagents_backend", EXAMPLE / "deepagents_backend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def env(pool, emb, cfg, tmp_path):
    """The example memory.md plus `qualification` (user, `review: true`) for S12."""
    text = (EXAMPLE / "memory.md").read_text()
    md = tmp_path / "memory.md"
    md.write_text(text.replace("  note:\n", "  qualification:\n    scopes: [user]\n    review: true\n  note:\n", 1))
    memory = Memory(db=pool, llm=FakeChatModel(), embedder=emb, config={**cfg, "memory": str(md)})
    backend = load_backend_module().MemhubBackend(memory, workspace_from=lambda ctx: ctx["plant"],
                                                  user_from=lambda ctx: ctx["user"])
    e = SimpleNamespace(memory=memory, backend=backend, lead=memory.scope(**LEAD), anna=memory.scope(**ANNA))
    e.model_p101 = seed(memory, "machine_fact", {"key": "model", "value": "CR-32"}, [M("P-101")])
    e.model_p102 = seed(memory, "machine_fact", {"key": "model", "value": "CR-32"}, [M("P-102")])
    e.fix = seed(memory, "fix", FIX, [M("P-101"), M("P-102")])
    e.cr32 = seed(memory, "known_issue", {"behavior": "impeller wears early", "impact": "low flow after a year",
                                          "failure_mode": "low output"}, [{"type": "model", "id": "CR-32"}])
    e.seal = seed(memory, "known_issue", {"behavior": "seal weeps after restart", "impact": "small leak",
                                          "failure_mode": "leak"}, [M("P-101")])
    e.lockout = seed(memory, "safety", {"content": "lock out the motor before opening any pump"}, [])
    e.profile = seed(memory, "profile", {"key": "shift", "content": "night shift"}, [], scope="user")
    return e


def M(id_: str) -> dict:
    return {"type": "machine", "id": id_}


def seed(memory: Memory, type_: str, fields: dict, entities: list, *, scope: str = "workspace",
         status: str = "active", user: str = "anna") -> str:
    checked = memory.check_fields(type_, fields)
    mid = str(uuid.uuid4())
    memory.store.insert(memory_id=mid, version=1, type=type_, scope=scope, workspace_id="plant-7", user_id=user,
                        status=status, content=checked["content"], payload=checked["payload"],
                        embedding=memory.embedder.embed_query(checked["content"]), run_id="seed", agent_id=None,
                        created_by="seed", reviewed_by="lead-03" if status != "active" else None, entities=entities,
                        areas=[], evidence=[], observed_at=datetime(2026, 10, 1, 12, tzinfo=UTC))
    return mid


def run(e, user_says: str, *steps: Any, checks: list | None = None, ctx: dict | None = None) -> list[str]:
    """One agent turn on a fresh thread: the user's message, then the steps; returns every tool result."""
    e.memory.llm.queue[:] = list(checks or [])
    agent = create_deep_agent(model=Agent(steps=[*steps, AIMessage(content="done")]),
                              backend=CompositeBackend(default=StateBackend(), routes={"/memories/": e.backend}))
    out = agent.invoke({"messages": [HumanMessage(user_says)]}, {"configurable": {"thread_id": uuid.uuid4().hex}},
                       context=ctx or CTX)
    assert not e.memory.llm.queue, "a scripted line check was not used"
    return [m.content for m in out["messages"] if isinstance(m, ToolMessage)]


def memory_part(page: str) -> str:
    """The memory lines of a page: everything before the pending section."""
    return page.split("## Pending review", 1)[0]


def short(mid: str) -> str:
    return uuid.UUID(mid).hex[:8]


def versions(e, mid: str) -> list[tuple[int, str]]:
    return [(r.version, r.status) for r in e.lead.history(mid)]


# --- S1 reading ---------------------------------------------------------------------------------------------------


def test_s1_reading(env):
    root, team, user_dir, readme, page, model, other_user, other_plant = run(
        env, "what do you know about P-101?",
        call("ls", path="/memories/"), call("ls", path=f"{TEAM}/"), call("ls", path="/memories/user/"),
        call("read_file", file_path=f"{TEAM}/README.md"), call("read_file", file_path=P101),
        call("read_file", file_path=f"{TEAM}/model/CR-32.md"),
        call("ls", path="/memories/user/bob/"), call("read_file", file_path="/memories/team/plant-9/machine/P-101.md"))
    assert "/memories/team/" in root and "/memories/user/" in root
    for entry in (f"{TEAM}/README.md", f"{TEAM}/general.md", f"{TEAM}/machine/", f"{TEAM}/model/"):
        assert entry in team
    assert "/memories/user/anna/" in user_dir and "bob" not in user_dir
    for listed in ("- machine/P-101.md: 3 memories, last 2026-10-01", "- machine/P-102.md: 2 memories, last 2026-10-01",
                   "- model/CR-32.md: 1 memory, last 2026-10-01", "- general.md: 1 memory, last 2026-10-01"):
        assert listed in readme
    page = plain(page)
    assert page.startswith("# Memory: P-101 (plant-7)\n")
    assert "model: CR-32 → model/CR-32.md" in page
    sections = re.findall(r"^## (.+)$", page, re.MULTILINE)
    assert sections == ["How to read this", "Machine fact", "Known issue", "Fix", "From model CR-32 (shared by 2 units)"]
    assert "units: P-101, P-102" in model
    assert "not found" in other_user and "not found" in other_plant


# --- S2-S5 new lines -------------------------------------------------------------------------------------------


def test_s2_personal_line(env):
    path = f"{ME}/machine/P-101.md"
    tools = run(env, "on P-101 I always check the guard bolts first",
                call("write_file", file_path=path, content="Check the guard bolts first\n"),
                call("read_file", file_path=path),
                checks=[said("note", "on P-101 I always check the guard bolts first")])
    [note] = [r for r in env.anna.get_all(types=["note"])]
    assert f"saved #{short(note.id)}: on P-101 I always check the guard bolts first" in tools[0]
    assert f'#{short(note.id)} [said] "on P-101 I always check the guard bolts first"' in tools[1]
    assert note.scope == "user" and note.entities == [M("P-101")]
    assert note.agent_id == "deepagents" and re.fullmatch(r"[0-9a-f]{32}", note.run_id)  # run_id = the thread id
    team, bobs = run(env, "and the team page?", call("read_file", file_path=P101),
                     call("read_file", file_path="/memories/user/bob/machine/P-101.md"),
                     ctx={"plant": "plant-7", "user": "bob"})
    assert "guard bolts" not in team and "not found" in bobs


def test_s3_team_line_waits(env):
    quote = "P-101 hums loudly above 40 degrees"
    tools = run(env, quote, call("read_file", file_path=P101),
                append(P101, "Hums above 40 degrees"), call("read_file", file_path=P101),
                checks=[said("known_issue", quote, behavior="hums loudly above 40 degrees", impact="noise",
                             failure_mode="vibration/noise")])
    content = "hums loudly above 40 degrees - noise (vibration/noise)"
    assert f"pending review: {content}" in tools[1]
    assert f"- [pending] {content}. Proposed {TODAY}." in plain(tools[2])
    assert "hums loudly" not in memory_part(plain(tools[2]))
    [queued] = env.lead.queue()
    assert (queued.content, queued.status) == (content, "candidate")
    env.lead.approve(queued.id)
    [page] = run(env, "P-101?", call("read_file", file_path=P101))
    assert re.search(rf"#{short(queued.id)} \[reviewed\] {re.escape(content)}", page)
    assert "## Pending review" not in page and env.lead.queue() == []


def test_s4_no_review_saved_at_once(env):
    tools = run(env, "P-101 has a Flowserve seal", call("read_file", file_path=P101),
                append(P101, "seal: Flowserve"),
                checks=[said("machine_fact", "P-101 has a Flowserve seal", key="seal", value="Flowserve")])
    assert re.search(r"saved #[0-9a-f]{8}: seal: Flowserve", tools[1])
    assert env.lead.queue() == []


def test_s5_flag(env):
    tools = run(env, "thanks, that's all", call("read_file", file_path=P101),
                append(P101, "Team uses Amex for travel"), call("read_file", file_path=P101), checks=[NOTHING])
    assert "flag: Team uses Amex for travel (no supporting quote)" in tools[1]
    assert "Amex" not in memory_part(plain(tools[2]))
    assert all("Amex" not in h.content for h in env.anna.search("Amex travel"))
    [flag] = env.lead.queue()
    assert (flag.content, flag.status) == ("Team uses Amex for travel", "flag")
    with pytest.raises(ValidationError, match="a flag is not a memory: reject it to dismiss it"):
        env.lead.approve(flag.id)
    env.lead.reject(flag.id)
    assert env.lead.queue() == []


# --- S6, S7, S13 edits and removals -----------------------------------------------------------------------------


def test_s6_edits_keep_the_id(env):
    note = env.anna.add({"content": "check the guard bolts"}, type="note", entities=[M("P-101")]).events[0].id
    path = f"{ME}/machine/P-101.md"
    tools = run(env, "on P-101 I check the guard bolts and the coupling",
                call("read_file", file_path=path),
                replace_line(path, "check the guard bolts", lambda old: old.replace("bolts", "bolts and the coupling")),
                call("read_file", file_path=path),
                checks=[said("note", "on P-101 I check the guard bolts and the coupling")])
    assert f"saved #{short(note)}: on P-101 I check the guard bolts and the coupling" in tools[1]
    assert line_id(plain(tools[2]), "guard bolts and the coupling") == short(note)

    quote = "the seal weeps after every restart, a small leak"
    tools = run(env, quote, call("read_file", file_path=P101),
                replace_line(P101, "seal weeps after restart", lambda old: old.replace("after restart",
                                                                                        "after every restart")),
                checks=[said("known_issue", quote, behavior="seal weeps after every restart", impact="small leak",
                             failure_mode="leak")])
    assert "pending review: seal weeps after every restart - small leak (leak)" in tools[1]
    assert versions(env, env.seal) == [(1, "active"), (2, "candidate")]
    env.lead.approve(env.seal)
    [page] = run(env, "P-101?", call("read_file", file_path=P101))
    assert line_id(plain(page), "seal weeps after every restart") == short(env.seal)
    assert versions(env, env.seal) == [(1, "archived"), (2, "active")]


def test_s7_removals(env):
    note = env.anna.add({"content": "check the guard bolts"}, type="note", entities=[M("P-101")]).events[0].id
    path = f"{ME}/machine/P-101.md"
    tools = run(env, "forget the guard bolts note", call("read_file", file_path=path),
                drop_line(path, "check the guard bolts"))
    assert f"archived #{short(note)}" in tools[1]
    tools = run(env, "the seal no longer weeps", call("read_file", file_path=P101),
                drop_line(P101, "seal weeps after restart"), call("read_file", file_path=P101))
    assert f"pending review: archive #{short(env.seal)}" in tools[1]
    assert "seal weeps after restart" in memory_part(plain(tools[2]))  # served until a person approves
    env.lead.approve(env.seal)
    [page] = run(env, "P-101?", call("read_file", file_path=P101))
    assert "seal weeps" not in page
    assert versions(env, env.seal) == [(1, "archived"), (2, "archived")]


def test_s13_edit_file_change_and_remove_in_one_turn(env):
    a = env.anna.add({"content": "check the guard bolts"}, type="note", entities=[M("P-101")]).events[0].id
    b = env.anna.add({"content": "bring the long torque wrench"}, type="note", entities=[M("P-101")]).events[0].id
    path = f"{ME}/machine/P-101.md"
    tools = run(env, "I check the guard bolts twice now",
                call("read_file", file_path=path),
                replace_line(path, "check the guard bolts", lambda old: old.replace("guard bolts", "guard bolts twice")),
                call("read_file", file_path=path), drop_line(path, "long torque wrench"),
                call("read_file", file_path=path),
                checks=[said("note", "I check the guard bolts twice now")])
    assert tools[1].startswith("Successfully replaced 1 instance(s)")
    assert f"saved #{short(a)}: I check the guard bolts twice now" in tools[1]
    assert f"archived #{short(b)}" in tools[3]
    final = plain(tools[4])
    assert line_id(final, "guard bolts twice") == short(a) and "torque wrench" not in final


# --- S8-S12 guards ---------------------------------------------------------------------------------------------


def test_s8_guards(env):
    tools = run(env, "tidy up",
                call("read_file", file_path=P101),
                lambda m: call("write_file", file_path=P101, content=plain(last_tool(m)).replace(
                    f"#{short(env.seal)}", "#deadbeef")),
                call("read_file", file_path=P101),
                lambda m: call("write_file", file_path=P101, content=plain(last_tool(m)).replace(
                    "# Memory: P-101 (plant-7)", "# My pump")),
                call("write_file", file_path=f"{TEAM}/README.md", content="hello\n"),
                call("write_file", file_path=f"{TEAM}/area/x.md", content="A brand new area\n"))
    assert "refused: line #deadbeef id changed" in tools[1]
    assert "seal weeps after restart" in tools[2]
    assert tools[3].splitlines()[1:] == ["no change"]
    forms = "pages are machine/<id>.md, model/<id>.md or general.md"
    assert forms in tools[4] and forms in tools[5]
    assert env.backend.delete(P101).error == "memory pages are rebuilt from the database: change lines with edit_file"
    assert env.backend.upload_files([(P101, b"x")])[0].error.startswith("memory pages are rebuilt")
    assert len(env.lead.get_all()) == 6


def test_s9_stale_write(env):
    def meanwhile(messages):  # a reviewer's change lands between the agent's read and its write
        seed(env.memory, "machine_fact", {"key": "lubricant", "value": "ISO VG 46"}, [M("P-101")])
        return call("write_file", file_path=P101, content=plain(last_tool(messages)) + "seal: Flowserve\n")

    tools = run(env, "P-101 has a Flowserve seal",
                call("read_file", file_path=P101), meanwhile,
                call("read_file", file_path=P101), append(P101, "seal: Flowserve"),
                checks=[said("machine_fact", "P-101 has a Flowserve seal", key="seal", value="Flowserve")])
    assert "page changed since you read it: read it again" in tools[1]
    assert "lubricant: ISO VG 46" in tools[2]
    assert re.search(r"saved #[0-9a-f]{8}: seal: Flowserve", tools[3])


def test_s10_grep_and_glob(env):
    found, lines_found, pages = run(env, "where did E47 happen?", call("grep", pattern="E47"),
                                    call("grep", pattern="E47", output_mode="content"),
                                    call("glob", pattern="**/*.md"))
    assert sorted(found.split()) == [P101, P102]
    assert lines_found.count("trips on E47 at start") == 2
    for p in (f"{TEAM}/README.md", f"{TEAM}/general.md", P101, P102, f"{TEAM}/model/CR-32.md", f"{ME}/README.md",
              f"{ME}/general.md"):
        assert p in pages


def test_s11_rejected_before(env):
    seed(env.memory, "known_issue", {"behavior": "pump trips on E47 when cold", "impact": "no start",
                                     "failure_mode": "won't start/trips"}, [M("P-101")], status="rejected")
    quote = "the pump trips on E47 when cold"
    tools = run(env, quote, call("read_file", file_path=P101), append(P101, "Trips on E47 when cold"),
                checks=[said("known_issue", quote, behavior="pump trips on E47 when cold", impact="no start",
                             failure_mode="won't start/trips")])
    assert "refused: a reviewer rejected this before" in tools[1]
    assert env.lead.queue() == []


def test_s12_personal_needs_review(env):
    path = f"{ME}/general.md"
    tools = run(env, "I am qualified for HV work", call("read_file", file_path=path),
                append(path, "Qualified for HV work"), call("read_file", file_path=path),
                checks=[said("qualification", "I am qualified for HV work")])
    assert "pending review: I am qualified for HV work (needs review)" in tools[1]
    assert f"- [pending] I am qualified for HV work. Proposed {TODAY}." in plain(tools[2])
    [queued] = env.lead.queue()
    assert (queued.scope, queued.user_id, queued.type) == ("user", "anna", "qualification")


# --- S14-S16 one memory, many machines --------------------------------------------------------------------------


def test_s14_shared_memory(env):
    p101, p102 = run(env, "E47?", call("read_file", file_path=P101), call("read_file", file_path=P102))
    fix_101, fix_102 = page_line(p101, "trips on E47"), page_line(p102, "trips on E47")
    assert fix_101.split(" ")[0] == fix_102.split(" ")[0] == f"#{short(env.fix)}"
    assert "· also P-102" in fix_101 and "· also P-101" in fix_102
    quote = "E47 at start: we replace K1 and check the coil"
    new_fix = {"symptom": "trips on E47 at start", "steps": [{"cause": "worn contactor K1",
                                                              "action": "replace K1 and check the coil"}],
               "failure_mode": "won't start/trips", "outcome": "solved"}
    tools = run(env, quote, call("read_file", file_path=P101),
                replace_line(P101, "trips on E47", lambda old: old.replace("replace K1", "replace K1 and check the coil")),
                checks=[said("fix", quote, **new_fix)])
    content = env.memory.check_fields("fix", {**FIX, **new_fix})["content"]
    assert "replace K1 and check the coil" in content
    assert [ln.rstrip("'") for ln in tools[1].splitlines()[1:]] == [f"pending review: {content}"]  # edit_file quotes
    env.lead.approve(env.fix)
    [p102] = run(env, "P-102?", call("read_file", file_path=P102))
    assert "check the coil" in page_line(p102, "trips on E47") and f"#{short(env.fix)}" in page_line(p102, "E47")
    assert versions(env, env.fix) == [(1, "archived"), (2, "active")]


def test_s15_widen_never_copy(env):
    low_flow = seed(env.memory, "fix", {"symptom": "low flow", "steps": [{"cause": "clogged strainer",
                                                                          "action": "clean the strainer"}],
                                        "failure_mode": "low output", "outcome": "solved"}, [M("P-101")])
    content = env.lead.get(low_flow).content
    quote = "same on P-107: low flow, we cleaned the clogged strainer and it was solved"
    path = f"{TEAM}/machine/P-107.md"
    tools = run(env, quote, call("write_file", file_path=path, content=content + "\n"),
                checks=[said("fix", quote, symptom="low flow", steps=[{"cause": "clogged strainer",
                                                                      "action": "clean the strainer"}],
                             failure_mode="low output", outcome="solved")])
    assert f"pending review: widen #{short(low_flow)} to P-107" in tools[0]
    env.lead.approve(low_flow)
    fixes = [r for r in env.lead.get_all(types=["fix"]) if r.content == content]
    assert [f.id for f in fixes] == [low_flow]
    assert sorted(e["id"] for e in fixes[0].entities) == ["P-101", "P-107"] and fixes[0].version == 2
    for page in run(env, "low flow?", call("read_file", file_path=P101), call("read_file", file_path=path)):
        assert f"#{short(low_flow)}" in page


def test_s16_remove_from_one_machine(env):
    tools = run(env, "the E47 fix no longer applies to P-101", call("read_file", file_path=P101),
                drop_line(P101, "trips on E47"))
    assert f"pending review: remove P-101 from #{short(env.fix)}" in tools[1]
    env.lead.approve(env.fix)
    p101, p102 = run(env, "E47?", call("read_file", file_path=P101), call("read_file", file_path=P102))
    assert "E47" not in p101 and f"#{short(env.fix)}" in p102
    assert env.lead.get(env.fix).status == "active"
    tools = run(env, "and not on P-102 either", call("read_file", file_path=P102), drop_line(P102, "trips on E47"))
    assert f"pending review: archive #{short(env.fix)}" in tools[1]
    env.lead.approve(env.fix)
    with pytest.raises(NotFound):
        env.lead.get(env.fix)


# --- S17-S20 model lines, causes, new pages, general ------------------------------------------------------------


def test_s17_model_lines(env):
    p101, p102, model = run(env, "CR-32?", call("read_file", file_path=P101), call("read_file", file_path=P102),
                            call("read_file", file_path=f"{TEAM}/model/CR-32.md"))
    for page in (p101, p102):
        part = plain(page).split("## From model CR-32 (shared by 2 units)\n", 1)[1]
        assert f"#{short(env.cr32)}" in part.split("\n## ")[0]
    assert "units: P-101, P-102" in model
    refusal = f"refused: #{short(env.cr32)} belongs to model/CR-32.md: edit it there"
    tools = run(env, "the impeller wears late", call("read_file", file_path=P101),
                replace_line(P101, "impeller wears early", lambda old: old.replace("early", "late")),
                call("read_file", file_path=P101), drop_line(P101, "impeller wears early"))
    assert refusal in tools[1] and refusal in tools[3]
    quote = "on CR-32 the impeller wears late, after three years"
    tools = run(env, quote, call("read_file", file_path=f"{TEAM}/model/CR-32.md"),
                replace_line(f"{TEAM}/model/CR-32.md", "impeller wears early",
                             lambda old: old.replace("wears early", "wears late")),
                checks=[said("known_issue", quote, behavior="impeller wears late", impact="low flow after three years",
                             failure_mode="low output")])
    assert "pending review: impeller wears late - low flow after three years (low output)" in tools[1]


def test_s18_cause(env):
    quote = "the misaligned coupling C-2 wears the P-101 seal"
    tools = run(env, quote, call("read_file", file_path=P101),
                append(P101, "Coupling misalignment wears the seal · cause C-2"),
                checks=[said("known_issue", quote, behavior="coupling misalignment wears the seal",
                             impact="seal leaks", failure_mode="leak")])
    assert "pending review: coupling misalignment wears the seal - seal leaks (leak)" in tools[1]
    [queued] = env.lead.queue()
    env.lead.approve(queued.id)
    c2, p101 = run(env, "C-2?", call("read_file", file_path=f"{TEAM}/machine/C-2.md"),
                   call("read_file", file_path=P101))
    assert "· affects P-101" in page_line(c2, "coupling misalignment")
    assert "· cause C-2" in page_line(p101, "coupling misalignment")


def test_s19_new_machine_page(env):
    tools = run(env, "P-205 sits on line 3",
                call("write_file", file_path=f"{TEAM}/machine/p_205.md", content="location: line 3\n"),
                call("read_file", file_path=f"{TEAM}/README.md"), call("ls", path=f"{TEAM}/machine/"),
                checks=[said("machine_fact", "P-205 sits on line 3", key="location", value="line 3")])
    assert re.search(r"saved #[0-9a-f]{8}: location: line 3", tools[0])
    assert "- machine/P-205.md: 1 memory" in tools[1] and f"{TEAM}/machine/P-205.md" in tools[2]
    tools = run(env, "P-205 has a Grundfos seal", call("read_file", file_path=f"{TEAM}/machine/P-205.md"),
                append(f"{TEAM}/machine/P-205.md", "seal: Grundfos"), call("read_file", file_path=f"{TEAM}/machine/P-205.md"),
                checks=[said("machine_fact", "P-205 has a Grundfos seal", key="seal", value="Grundfos")])
    page = plain(tools[2])
    assert page.startswith("# Memory: P-205 (plant-7)")
    assert '[said] "P-205 sits on line 3"' in page and '[said] "P-205 has a Grundfos seal"' in page


def test_s20_general(env):
    quote = "plant-wide, ear protection is required in hall B"
    tools = run(env, quote, call("read_file", file_path=f"{TEAM}/general.md"),
                append(f"{TEAM}/general.md", "Ear protection required in hall B"),
                checks=[said("safety", quote)])
    assert f"pending review: {quote}" in tools[1]
    [queued] = env.lead.queue()
    assert queued.entities == []
    env.lead.approve(queued.id)
    general, p101, p102 = run(env, "hall B?", call("read_file", file_path=f"{TEAM}/general.md"),
                              call("read_file", file_path=P101), call("read_file", file_path=P102))
    assert "ear protection" in general and "ear protection" not in p101 + p102


# --- verifier findings: long pages, the graph's roles, grep / read options -------------------------------------


def test_long_page_read_whole_and_written_back(env):
    """read_file's default limit is 100 lines; a memory page is served whole, so writing it back loses nothing."""
    for i in range(120):  # stored as they are (no reconcile): 120 distinct lines on one page
        seed(env.memory, "note", {"content": f"note {i:03d} on P-101"}, [M("P-101")], scope="user")
    path = f"{ME}/machine/P-101.md"
    tools = run(env, "on P-101 the guard bolts are M12", call("read_file", file_path=path),
                append(path, "Guard bolts are M12"), checks=[said("note", "on P-101 the guard bolts are M12")])
    assert "note 119 on P-101" in tools[0]
    assert re.fullmatch(r"Updated file \S+\nsaved #[0-9a-f]{8}: on P-101 the guard bolts are M12", tools[1].strip())
    assert len(env.anna.get_all(types=["note"])) == 121


def test_assistant_only_quote_from_the_graph_is_a_flag(env):
    """The quote check reads the graph's AI messages as the assistant's: a line only the agent said is a flag."""
    path = f"{ME}/general.md"
    said_by_agent = AIMessage(content="The team uses Amex for travel.", tool_calls=[
        {"name": "read_file", "args": {"file_path": path}, "id": "call-amex"}])
    tools = run(env, "ok", said_by_agent, append(path, "The team uses Amex for travel"),
                checks=[said("note", "The team uses Amex for travel")])
    assert "flag: The team uses Amex for travel (no supporting quote)" in tools[1]


def test_content_blocks_from_the_graph(env):
    path = f"{ME}/machine/P-777.md"  # a new page: a whole write needs no stamp
    blocks = [{"type": "text", "text": "I prefer the morning shift"}, {"type": "image_url", "image_url": "x"}]
    env.memory.llm.queue[:] = [said("note", "I prefer the morning shift")]
    agent = create_deep_agent(model=Agent(steps=[call("write_file", file_path=path, content="Prefers mornings\n"),
                                                 AIMessage(content="done")]),
                              backend=CompositeBackend(default=StateBackend(), routes={"/memories/": env.backend}))
    out = agent.invoke({"messages": [HumanMessage(content=blocks)]}, {"configurable": {"thread_id": "blocks"}},
                       context=CTX)
    [res] = [m.content for m in out["messages"] if isinstance(m, ToolMessage)]
    assert "saved #" in res and not env.memory.llm.queue


def test_grep_path_and_read_offset(env):
    machines_only, models_only, window = run(
        env, "E47?", call("grep", pattern="E47", path=f"{TEAM}/machine"), call("grep", pattern="E47", path=f"{TEAM}/model"),
        call("read_file", file_path=P101, offset=2, limit=1))
    assert sorted(machines_only.split()) == [P101, P102]
    assert "E47" not in models_only and P101 not in models_only
    assert plain(window).splitlines()[0] == "model: CR-32 → model/CR-32.md"  # line 3 of the page
    fixed = load_backend_module().MemhubBackend(env.memory, workspace_from="plant-7", user_from="anna")
    assert len(fixed.grep("E47").matches) == 2 and len(fixed.grep("E47", max_count=1).matches) == 1


def test_edit_reports_occurrences(env):
    mod = load_backend_module()
    fixed = mod.MemhubBackend(env.memory, workspace_from="plant-7", user_from="anna", messages_from=list)
    res = fixed.edit("/team/plant-7/machine/P-101.md", "Machine fact", "Machine fact", replace_all=True)
    assert res.error is None and res.occurrences == 1
    res = fixed.edit("/team/plant-7/machine/P-101.md", "P-10", "P-10", replace_all=True)
    assert res.occurrences > 1 and res.path.splitlines()[1:] == ["no change"]


# --- the backend's own rules ------------------------------------------------------------------------------------


def test_backend_folders_and_ids(env):
    mod = load_backend_module()
    for user in ("../bob", "anna/x"):
        bad = mod.MemhubBackend(env.memory, workspace_from="plant-7", user_from=user)
        assert "cannot name a folder" in bad.ls("/").error
    same = mod.MemhubBackend(env.memory, workspace_from="x", user_from="x", user_folder="f/{user_id}",
                             team_folder="f/{workspace_id}")
    assert "two different paths" in same.read("/f/x/README.md").error
    got = []
    fixed = mod.MemhubBackend(env.memory, workspace_from="plant-7", user_from="anna",
                              messages_from=lambda: got.append(1) or [{"role": "user", "content": "P-101 has a "
                                                                                                    "Flowserve seal"}])
    env.memory.llm.queue[:] = [said("machine_fact", "P-101 has a Flowserve seal", key="seal", value="Flowserve")]
    res = fixed.edit("/team/plant-7/machine/P-101.md", "## How to read this", "seal: Flowserve\n## How to read this")
    assert got == [1] and "saved #" in res.path and res.path.startswith("/team/plant-7/machine/P-101.md\n")
    res.path = "/memories/team/plant-7/machine/P-101.md"  # CompositeBackend rewrites the path: the lines stay
    assert res.path.splitlines()[0] == "/memories/team/plant-7/machine/P-101.md" and "saved #" in res.path
    [dl] = fixed.download_files(["/team/plant-7/machine/P-101.md"])
    assert dl.content.decode().startswith("# Memory: P-101 (plant-7)")
    assert fixed.download_files(["/team/plant-9/x.md"])[0].error == "file_not_found"
    before = len(env.lead.get_all())
    assert fixed.write("/team/plant-9/machine/P-101.md", "x\n").error == "not found"
    assert fixed.edit("/user/bob/general.md", "a", "b").error == "not found"
    assert len(env.lead.get_all()) == before


def test_backend_uses_public_names_only():
    source = (EXAMPLE / "deepagents_backend.py").read_text()
    imported = re.findall(r"^from memhub_lite(\S*) import (.+)$", source, re.MULTILINE)
    assert imported == [("", "Memory, NotFound, ValidationError")]
    assert set(re.findall(r"self\.memory\.(\w+)", source)) == {"render", "write_page"}
    for path in (ROOT / "src" / "memhub_lite").glob("*.py"):
        assert not re.search(r"^\s*(import|from)\s+deepagents", path.read_text(), re.MULTILINE), path
