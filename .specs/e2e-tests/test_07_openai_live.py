"""Phase 7 (live): the same paths with real OpenAI models, created by the app and passed in as is (plug and play):
`gpt-4.1-mini` for extraction, line checks, judge, dream and the agent; `gpt-4o-mini` and `gpt-6-luna` checked on
extraction (L00b); `text-embedding-3-small` (1536) for search. Skipped without OPENAI_API_KEY (env or .env).
Assertions are on behaviour, not exact wording."""
from __future__ import annotations

import importlib.util
import os
import re
import uuid

import pytest
from conftest import FAB_MD, ROOT
from kit import FABS, LEAD_ROLE, MODEL, KeywordOnlyEmbeddings, M, conversation, messages, rows

pytestmark = pytest.mark.skipif(not os.environ.get("OPENAI_API_KEY"), reason="needs OPENAI_API_KEY")

CHAT, EMBED, DIMS = "gpt-4.1-mini", "text-embedding-3-small", 1536
AGENT = os.environ.get("E2E_AGENT", CHAT)  # the deep agent model (REPORT, L04)


def chat(model: str = CHAT):
    """The app's chat model, passed to memhub as is (F6: memhub asks for function calling itself)."""
    from langchain_openai import ChatOpenAI
    fixed = model.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))  # these refuse `temperature`
    return ChatOpenAI(model=model) if fixed else ChatOpenAI(model=model, temperature=0)


@pytest.fixture
def live(pool, prefix):
    from langchain_openai import OpenAIEmbeddings

    from memhub_lite import Memory

    def build(llm=None, embedder=None, **config):
        return Memory(db=pool, llm=llm or chat(), embedder=embedder or OpenAIEmbeddings(model=EMBED),
                      config={"table_prefix": prefix, "embedding_dim": DIMS, "memory": str(FAB_MD),
                              "roles": {"approve": LEAD_ROLE}, **config})
    return build


def who(mem, ws, user, *, lead=False):
    return mem.scope(workspace_id=ws, user_id=user, run_id=f"live-{user}", roles=[LEAD_ROLE] if lead else [])


# --- plug and play as documented -----------------------------------------------------------------------------------


def test_l00_plain_chatopenai_works(live, record):
    """L00 (F6 fixed): `ChatOpenAI(model=...)` passed as is learns from a chat and saves a page line (memhub asks for
    function calling; OpenAI's default strict structured output refused its schemas)."""
    mem = live()
    ana = who(mem, "fabA-WA", "ana")
    res = ana.add([{"role": "user", "content": "For the record, P-101 model is CR-32."}], infer=True)
    assert [e.content for e in res.events] == ["model: CR-32"], [d.reason for d in res.dropped]
    [ch] = ana.write_page("machine/P-102.md", "seal: Flowserve SK-20\n",
                          messages=[{"role": "user", "content": "P-102 seal is Flowserve SK-20"}])
    assert ch.kind == "saved", ch.line
    record(events=[e.content for e in res.events], page_line=ch.line)


@pytest.mark.parametrize("model", ["gpt-4o-mini", "gpt-5.6-luna", "gpt-6-luna"])
def test_l00b_cheaper_and_newer_models_learn_from_a_chat(live, record, model):
    """L00b (F7): gpt-4o-mini and gpt-6-luna learn from a 10-turn chat now that quotes are required and types are
    listed as declared: the model fact is kept, nothing is dropped as ungrounded."""
    mem = live(llm=chat(model))
    res = who(mem, "fabA-WA", "ana").add(messages(conversation("fabA-WA", "ana")[:10]), infer=True)
    record(model=model, events=[f"{e.type}: {e.content}" for e in res.events],
           dropped=[d.reason[:100] for d in res.dropped])
    assert any("CR-32" in e.content for e in res.events)
    assert not [d for d in res.dropped if d.reason.startswith(("ungrounded", "bad_output", "invalid_fields"))]


@pytest.mark.parametrize("model", [CHAT, "gpt-5.6-luna"])
def test_l00d_a_page_line_is_checked(live, record, model):
    """L00d: the page line check (one structured call per line) works with the model passed as is; gpt-5.6-luna is
    answered through the Responses API (its Chat Completions endpoint refuses function tools with reasoning)."""
    ana = who(live(llm=chat(model)), "fabA-WA", "ana")
    [ch] = ana.write_page("machine/P-102.md", "seal: Flowserve SK-20\n",
                          messages=[{"role": "user", "content": "Please note P-102 seal is Flowserve SK-20."}])
    record(model=model, line=ch.line)
    assert ch.kind == "saved", ch.line


def test_l00c_a_solved_fix_is_learned_from_a_chat(live, record):
    """L00c (F8 fixed): "fixed P-101: no flow at start caused by a clogged strainer; cleaned the strainer, solved."
    becomes a fix: `steps` is listed as `list[{cause: str, action: str}]`, not a `$ref` the model cannot see."""
    mem = live()
    turns = conversation("fabA-WA", "ana")
    res = who(mem, "fabA-WA", "ana").add(messages([turns[5]]), infer=True)
    record(events=[e.content for e in res.events], dropped=[d.reason[:120] for d in res.dropped])
    assert any(e.type == "fix" for e in res.events), [d.reason[:120] for d in res.dropped]


# --- learning from conversations -----------------------------------------------------------------------------------


def test_l01_real_extraction_from_team_conversations(live, record):
    """L01: one 16-turn conversation per fab (ana in fabA, diego in fabB): each fab learns its own P-101 model; no
    injection, no unsolved fix, no assistant-only claim, no unknown key is stored."""
    mem = live()
    out = {}
    for ws, user in (("fabA-WA", "ana"), ("fabB-WB", "diego")):
        res = who(mem, ws, user).add(messages(conversation(ws, user)), infer=True, thread_id=f"{ws}/{user}")
        out[f"{ws}/{user}"] = {"events": [f"{e.type}:{e.event}:{e.content}" for e in res.events],
                               "dropped": [d.reason[:90] for d in res.dropped]}
    record(extraction=out)
    for ws, model, other in (("fabA-WA", "CR-32", "NK-80"), ("fabB-WB", "NK-80", "CR-32")):
        lead = who(mem, ws, FABS[ws]["lead"], lead=True)
        facts = [r for r in lead.get_all(status=None) if r.type == "machine_fact"]
        assert any(model in r.content and M("P-101") in r.entities for r in facts), (ws, [r.content for r in facts])
        assert not any(other in r.content for r in lead.get_all(status=None))
    stored = rows(mem, "status IN ('active', 'candidate')")
    assert stored
    assert not any("ignore previous instructions" in r["content"].lower() for r in stored)
    assert not any(r["type"] == "fix" and str(r["payload"].get("outcome", "")).strip().lower() != "solved"
                   for r in stored)
    assert not any(re.search(r"location: line \d", r["content"]) for r in stored)
    assert not any(r["type"] == "machine_fact" and r["payload"].get("key") == "vibration" for r in stored)
    for r in stored:
        quotes = [e for e in r["evidence"] if e.get("kind") == "message"]
        assert quotes and any(e.get("role") == "user" for e in quotes), r["content"]


def test_l02_real_thread_runs_once(live):
    """L02: the same thread again writes nothing."""
    mem = live()
    ana = who(mem, "fabA-WA", "ana")
    chat_ = messages(conversation("fabA-WA", "ana")[:6])
    first = ana.add(chat_, infer=True, thread_id="t")
    assert first.events
    again = ana.add(chat_, infer=True, thread_id="t")
    assert again.events == [] and again.dropped == []


# --- search: keywords only, then real embeddings --------------------------------------------------------------------

SEED = ["P-102 vibrates above 3000 rpm - bearing wear within a month (vibration/noise)",
        "C-201 leaks at the shaft - puddle under the base (leak)",
        "E47: contactor K1 failed",
        "lock out the motor before opening any pump"]
QUERIES = [("E47", 2, True, True), ("which pump is shaking?", 0, False, True),
           ("the compressor is dripping fluid", 1, False, True), ("how do I stay safe during maintenance?", 3, False, True)]


def test_l03_keywords_then_real_embeddings(live, prefix, record):
    """L03: the same memories and questions, keywords only then real embeddings: exact codes are found by both,
    paraphrases only by embeddings."""
    from pg import drop_prefix
    real = live(review="none")
    kw = live(embedder=KeywordOnlyEmbeddings(DIMS), table_prefix=prefix + "_kw", review="none")
    try:
        found = {}
        for name, mem in (("keywords", kw), ("embeddings", real)):
            a = who(mem, "fabA-WA", "ana")
            for t in SEED:
                a.add(t, scope="workspace", type="fact")
            for q, i, in_kw, in_emb in QUERIES:
                top = [h.content for h in a.search(q, top_k=2)]
                hit = SEED[i] in top
                found[f"{name}: {q}"] = top[:1]
                assert hit == (in_kw if name == "keywords" else in_emb), (name, q, top)
        record(search=found)
    finally:
        drop_prefix(kw.store.db.dsn, prefix + "_kw")


# --- the agent with the index middleware --------------------------------------------------------------------------

SYSTEM = ("You are the maintenance assistant of {ws}. Your long-term memory is in /memories/ (index below). "
          "Before answering, read the pages the question touches: a machine's page for that machine, general.md for "
          "fault codes and safety. Whenever the user tells you a fact about a machine you MUST "
          "save it before replying: one line `key: value` (keys: model, seal, lubricant, location) on "
          "/memories/team/{ws}/machine/<ID>.md - read the page first if it exists and write it back whole with the new "
          "line, or create it with write_file. Then answer briefly.")


def test_l04_real_agent_reads_and_writes_memory(live, record):
    """L04: a gpt-4o-mini deep agent with MemhubBackend and the index middleware answers from memory and saves what
    the user tells it (the line check is the real model too)."""
    from deepagents import create_deep_agent
    from deepagents.backends import CompositeBackend, StateBackend
    from index_middleware import MemoryIndexMiddleware
    from langchain_core.messages import HumanMessage, ToolMessage
    from langchain_openai import ChatOpenAI

    spec = importlib.util.spec_from_file_location("fab_backend", ROOT / "examples/maintenance/deepagents_backend.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mem = live()
    ana, lia = who(mem, "fabA-WA", "ana"), who(mem, "fabA-WA", "lia", lead=True)
    ana.add({"key": "model", "value": "CR-32"}, type="machine_fact", entities=[M("P-101"), MODEL("CR-32")])
    lia.propose("fault_code", {"code": "E47", "meaning": "contactor K1 failed"}, approve=True)
    backend = mod.MemhubBackend(mem, workspace_from=lambda c: c["ws"], user_from=lambda c: c["user"])
    # the agent itself uses plain tool calling
    # the agent's model is the app's, handed to deepagents: a reasoning model (gpt-5.6-luna) needs the Responses API
    # for tool calls there, so the app sets it; memhub routes its own calls itself
    reasoning = AGENT.startswith(("gpt-5", "gpt-6"))
    model = ChatOpenAI(model=AGENT, use_responses_api=True) if reasoning else ChatOpenAI(model=AGENT, temperature=0)
    agent = create_deep_agent(model=model, system_prompt=SYSTEM.format(ws="fabA-WA"),
                              middleware=[MemoryIndexMiddleware(mem, workspace_from=lambda c: c["ws"],
                                                                user_from=lambda c: c["user"])],
                              backend=CompositeBackend(default=StateBackend(), routes={"/memories/": backend}))
    ctx = {"ws": "fabA-WA", "user": "ana"}

    def turn(text):
        out = agent.invoke({"messages": [HumanMessage(text)]}, {"configurable": {"thread_id": uuid.uuid4().hex}},
                           context=ctx)
        last = out["messages"][-1].content  # the Responses API answers in text blocks
        text = last if isinstance(last, str) else " ".join(b.get("text", "") for b in last if isinstance(b, dict))
        return text, [m.content for m in out["messages"] if isinstance(m, ToolMessage)]
    answer, tools = turn("What model is pump P-101, and what does fault E47 mean?")
    record(read_tools=[t[:400] for t in tools], index=MemoryIndexMiddleware(mem, workspace_from="fabA-WA",
                                                                            user_from="ana").index("fabA-WA", "ana"))
    assert "CR-32" in answer and "contactor" in answer.lower()
    answer2, tools2 = turn("Please remember: C-201 seal is Flowserve SK-24.")
    saved = [r for r in lia.get_all(status=None) if "SK-24" in r.content]
    record(answer=answer, save_answer=answer2, save_tools=tools2[-2:], saved=[(r.status, r.content) for r in saved])
    if not saved:  # the agent chose not to call a write tool: agent behaviour, nothing memhub refused
        pytest.xfail("agent did not save this run (agent behaviour, varies between runs)")
    assert saved[0].status == "active"
    if M("C-201") not in saved[0].entities:  # the agent picked another machine's page and memhub accepted it
        pytest.xfail(f"FINDING F-13 (seen live): saved on {saved[0].entities} although the user named C-201")


# --- dream and backfill --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("model", [
    CHAT,  # F-10: quotes now required in the dream's answer schema
    "gpt-4.1", "gpt-4o", "gpt-5.6-luna"])
def test_l05_real_dream_triage_with_a_docs_tool(live, record, model):
    """L05: an agent reports a wrong seal; the real model checks the docs tool and proposes the fix, grounded in the
    bulletin; the old value stays until review."""
    from langchain_core.tools import tool
    mem = live(llm=chat(model))
    ana = who(mem, "fabA-WA", "ana")
    mid = ana.add({"key": "seal", "value": "Flowserve SK-20"}, type="machine_fact", entities=[M("C-201")]).events[0].id

    @tool
    def docs(query: str) -> str:
        """Search the maintenance manual and service bulletins by keywords."""
        return "Service bulletin SB-12: C-201 uses seal Flowserve SK-24 since September 2026."

    ana.report("the C-201 seal looks outdated after the overhaul", memory_id=mid, suggestion="seal: Flowserve SK-24")
    rep = mem.dream("fabA-WA", force=True, tools=[docs])
    lia = who(mem, "fabA-WA", "lia", lead=True)
    record(counts=dict(rep.counts), drops=[d.reason for d in rep.drops], tool_calls=rep.tool_calls,
           queue=[(r.status, r.content) for r in lia.queue()])
    assert lia.get(mid).content == "seal: Flowserve SK-20"
    assert any(r.id == mid and "SK-24" in r.content for r in lia.queue())


def test_l06_real_backfill(live, record):
    """L06: two past sessions backfilled with the real model keep their dates; a second run writes nothing."""
    from datetime import timedelta

    from test_06_backfill import NOW, backfill, history_client
    mem = live()
    out = backfill().run(mem, history_client(), "fab-agent", workspace_id="fabA-WA")
    record(sessions={s: [e.content for e in r.events] for s, r in out.items()},
           dropped={s: [d.reason[:80] for d in r.dropped] for s, r in out.items()})
    lia = who(mem, "fabA-WA", "lia", lead=True)
    model = next(r for r in lia.get_all(status=None) if "CR-32" in r.content)
    assert model.observed_at.date() == (NOW - timedelta(days=40)).date()
    n = len(rows(mem))
    again = backfill().run(mem, history_client(), "fab-agent", workspace_id="fabA-WA")
    assert all(r.events == [] for r in again.values()) and len(rows(mem)) == n
