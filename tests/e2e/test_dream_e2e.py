"""F14 end to end: the dream as the app, a cron job and a person run it (plan .specs/features/dream, S11, E1-E14).

Every scenario runs `Memory` on the test Postgres (own `table_prefix`) with the dream fixture memory.md, real LangChain
`@tool`s (a manual, agent traces, a source that fails, a wiki carrying an injection) and a scripted chat model that
offers `bind_tools` and `with_structured_output`; its replies are routed by the item in the prompt and every queue is
asserted empty. `queue`, `approve` and `reject` are the reviewer, `render` the person reading the result. Time moves by
shifting timestamps in SQL, never by sleeping.
"""
from __future__ import annotations

import importlib.util
import re
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from dreamkit import (
    DONE,
    MODEL,
    WS,
    M,
    answer,
    call,
    count,
    flags,
    legacy,
    make_tools,
    memory,
    queue_view,
    rows,
    state,
    team,
    travel,
    who,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool

from memhub_lite.extract import Extraction, messages

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "maintenance"
DIMS = 16


def basis(i: int) -> list[float]:
    """Unit vector i: rows that must never look alike (no overlap, no contradiction pair)."""
    v = [0.0] * DIMS
    v[i % DIMS] = 1.0
    return v


def ids_in(where: str, *mids: str) -> str:
    return f"{where} memory_id::text IN ({', '.join(repr(m) for m in mids)})"


def anon(view: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    return sorted((s, t, re.sub(r"#[0-9a-f]{8}", "#ID", c)) for s, t, c in view)


@pytest.fixture
def env(pool, emb, cfg):
    mem, llm = memory(pool, emb, cfg)
    counter: dict[str, int] = {}
    yield SimpleNamespace(mem=mem, llm=llm, emb=emb, cfg=cfg, pool=pool, counter=counter, tools=make_tools(counter))
    assert llm.left() == [], f"scripted replies not used: {llm.left()}"


# --- E1: a month at plant-a --------------------------------------------------------------------------------------

CR32 = ["CR-32 trips on E47 at start: contactor K1 worn", "CR-32 unit 2 E47 at start, K1 replaced",
        "CR-32 impeller wears after a year", "CR-32 E47 again on unit 4: K1 contacts pitted", "CR-32 seal weeps"]


def month(mem: Any, ws: str = WS) -> SimpleNamespace:
    """Three techs and a lead over 30 days, through the public API (and two legacy duplicates)."""
    anna, ben, carl = who(mem, "anna", ws), who(mem, "ben", ws), who(mem, "carl", ws)
    i = SimpleNamespace()
    i.seal = team(mem, "machine_fact", {"key": "seal", "value": "John Crane"}, [M("P-101")], ws)
    anna.report("P-101 seal is not John Crane anymore", memory_id=i.seal, suggestion="Flowserve SK-22")
    anna.report("no procedure for fault E52", subjects=[MODEL("CR-32")])
    for u, text in ((anna, "P-102 guard bolts strip easily"), (ben, "p-102 guard bolts  strip easily"),
                    (carl, "P-102 Guard bolts strip easily")):
        u.add({"content": text}, type="note", scope="user", entities=[M("P-102")])
    i.down = anna.add({"content": "P-101 is down for the shift"}, type="note", scope="user",
                      entities=[M("P-101")]).events[0].id
    i.wrench = ben.add({"content": "bring the torque wrench back"}, type="note", scope="user").events[0].id
    i.audit = team(mem, "note", {"content": "line 2 closed for the audit"}, [], ws)
    travel(mem, 24 * 10, ids_in("", i.down, i.wrench, i.audit))
    i.hum1 = legacy(mem, "fact", {"content": "P-103 hums at startup"}, [M("P-103")], ws=ws, vector=basis(3))
    travel(mem, 1, ids_in("", i.hum1))
    i.hum2 = legacy(mem, "fact", {"content": "p-103 hums  at startup"}, [M("P-103")], ws=ws, vector=basis(3))
    i.oil1 = legacy(mem, "fact", {"content": "P-104 oil is ISO VG 46"}, [M("P-104")], ws=ws,
                    vector=mem.embedder.axis())
    i.oil2 = legacy(mem, "fact", {"content": "P-104 oil is ISO VG 68"}, [M("P-104")], ws=ws,
                    vector=mem.embedder.at(0.85))
    i.cr = [legacy(mem, "fact", {"content": t}, [MODEL("CR-32")], ws=ws, vector=basis(5 + k))
            for k, t in enumerate(CR32)]
    travel(mem, 1)
    return i


def script_month(llm: Any, i: SimpleNamespace, *, suggest: Any = None) -> None:
    llm.on("P-101 seal is not John Crane", call("docs", query="P-101 seal kit"), call("trace", run_id="ticket-881"), DONE,
           answer("fix", fields={"value": "Flowserve SK-22"},
                  quotes=["P-101 uses seal kit SK-22 (Flowserve)", "replaced with the Flowserve SK-22 kit"]))
    llm.on("no procedure for fault E52", call("docs", query="E52 CR-32"), DONE,
           answer("new", type="fault_code", fields={"code": "E52", "meaning": "low suction pressure"},
                  quotes=["Fault E52 on CR-32 means low suction pressure"]))
    llm.on("P-104 oil is ISO VG", call("docs", query="P-104 lubricant"), DONE,
           answer("contradicts", reason="the manual says ISO VG 46", quotes=["P-104 lubricant: ISO VG 46"]))
    llm.on("Memories about model CR-32", DONE, suggest if suggest is not None else (lambda msgs: answer(
        "new", type="fact", fields={"content": "On CR-32, E47 at start is usually the K1 contactor"},
        cites=[f"#{uuid.UUID(m).hex[:8]}" for m in i.cr[:2]] + [f"#{uuid.UUID(i.cr[3]).hex[:8]}"])))


LEAD_QUEUE = [
    ("candidate", "fact", "On CR-32, E47 at start is usually the K1 contactor"),
    ("candidate", "fact", "p-103 hums  at startup"),  # the archive proposal of the newer duplicate
    ("candidate", "fault_code", "E52: low suction pressure"),
    ("candidate", "machine_fact", "seal: Flowserve SK-22"),
    ("candidate", "note", "P-102 guard bolts strip easily"),  # promoted: 3 users
    ("flag", "fact", "#ID contradicts #ID: the manual says ISO VG 46"),
    ("flag", "fact", "no procedure for fault E52"),  # the open reports, until their fix is approved
    ("flag", "machine_fact", "P-101 seal is not John Crane anymore"),
    ("flag", "note", "past its ttl (7d0h), still true? #ID line 2 closed for the audit"),
]


def test_e1_a_month_at_plant_a(env):
    mem, llm, t = env.mem, env.llm, env.tools
    i = month(mem)
    script_month(llm, i)
    rep = mem.dream(WS, force=True, tools=[t.docs, t.trace])
    assert dict(rep.counts) == {"triaged": 2, "fixes": 2, "archived": 1, "expired_flags": 2, "archive_proposals": 1,
                                "contradiction_flags": 1, "promoted": 1, "suggested": 1}
    assert (rep.skipped, rep.drops, rep.notes, rep.tool_calls) == (None, [], [], 4)
    assert env.counter == {"docs": 3, "trace": 1} and llm.bound == ["docs", "trace"]
    assert any("SB-12" in o for o in llm.tool_outputs()) and TRACE_TEXT in llm.tool_outputs()
    lead, anna = who(mem, "lea", lead=True), who(mem, "anna")
    assert anon(queue_view(lead)) == LEAD_QUEUE
    assert anon(queue_view(anna)) == [("flag", "note", "past its ttl (7d0h), still true? #ID P-101 is down for the shift")]
    assert [r["status"] for r in rows(mem, ids_in("", i.wrench))] == ["archived", "archived"]
    seal_fix = next(r for r in lead.queue() if r.content == "seal: Flowserve SK-22")
    assert {(e["kind"], e["id"]) for e in seal_fix.evidence if e["kind"] == "source"} == {("source", "docs"),
                                                                                         ("source", "trace")}
    promoted = next(r for r in lead.queue() if r.type == "note" and r.status == "candidate")
    assert sorted(e["id"] for e in promoted.evidence if e["kind"] == "memory") == sorted(
        r["memory_id"].__str__() for r in rows(mem, "scope = 'user' AND type = 'note' AND entities @> %s::jsonb",
                                               ('[{"id": "P-102"}]',)))
    # the lead and anna work the queue
    for r in lead.queue():
        if r.status == "candidate":
            lead.approve(r.id)
        elif "contradicts" in r.content:
            lead.reject(r.id)
            lead.delete(i.oil2)
        elif "past its ttl" in r.content:
            lead.reject(r.id)  # still true
    anna.reject(anna.queue()[0].id)
    assert lead.queue() == [] and anna.queue() == []
    assert [f["status"] for f in flags(mem, "report")] == ["archived", "archived"]  # closed with their fixes
    p101, cr32 = lead.render("machine/P-101.md").text, lead.render("model/CR-32.md").text
    assert "seal: Flowserve SK-22" in p101 and "John Crane" not in p101
    assert "E52: low suction pressure" in cr32 and "usually the K1 contactor" in cr32
    assert "guard bolts strip easily" in lead.render("machine/P-102.md").text
    assert lead.render("machine/P-103.md").text.lower().count("hums") == 1
    assert "ISO VG 68" not in lead.render("machine/P-104.md").text
    assert [(r.version, r.status) for r in lead.history(i.seal)] == [(1, "archived"), (2, "active")]
    # a second dream on the unchanged workspace writes nothing and asks nothing
    n, calls = count(mem), llm.calls
    again = mem.dream(WS, force=True, tools=[t.docs, t.trace])
    assert (count(mem), llm.calls, dict(again.counts), again.proposals) == (n, calls, {}, [])


TRACE_TEXT = "user: the seal on P-101 was replaced with the Flowserve SK-22 kit last week"


# --- E2: cron for two days --------------------------------------------------------------------------------------


def test_e2_cron_for_two_days(pool, emb, cfg):
    mem, llm = memory(pool, emb, cfg, dream={"min_new": 3})
    anna, ran, dream_calls = who(mem, "anna"), [], 0
    for hour in range(48):
        if 8 <= hour % 24 < 18:
            anna.add({"content": f"w{hour}x{hour * 37}"}, type="note", scope="user")
        before, calls = mem.dream_due(WS), llm.calls
        rep = mem.dream(WS)
        dream_calls += llm.calls - calls
        if rep.skipped is None:
            ran.append(hour)
            assert before.due
        else:
            assert rep.skipped == before.reason
            assert rep.skipped.split(":")[0] in ("quiet", "time", "material")
            if 8 <= hour % 24 < 18:
                assert rep.skipped.startswith(("quiet", "time"))
        travel(mem, 1)
    assert ran == [18, 42]
    assert dream_calls == 0


# --- E3: called from the app -------------------------------------------------------------------------------------


def test_e3_called_from_the_app(env):
    mem, llm = env.mem, env.llm
    ran = []

    def close_ticket(scoped: Any, report: str | None = None) -> None:  # the app's hook after a ticket closes
        if report:
            scoped.report(report, subjects=[M("P-108")])
        if mem.dream_due(WS).due:
            ran.append(mem.dream(WS))

    mem.dream(WS, force=True)
    travel(mem, 25)
    close_ticket(who(mem, "anna"), "P-108 pressure switch part number missing")
    assert ran == [] and mem.dream_due(WS).reason == "quiet: last write 0m ago"
    travel(mem, 1)
    llm.on("P-108 pressure switch", answer("none", reason="no source names it"))
    close_ticket(who(mem, "ben"))
    assert len(ran) == 1 and dict(ran[0].counts) == {"triaged": 1}
    assert [f["payload"].get("_triage") for f in flags(mem, "report") if f["status"] == "flag"] == [
        "no source names it"]
    travel(mem, 2)
    close_ticket(who(mem, "carl"))
    assert len(ran) == 1  # time: the next dream is a day away


# --- E4: two runners at once --------------------------------------------------------------------------------------


def test_e4_two_runners_at_once(env):
    mem, llm = env.mem, env.llm
    who(mem, "anna").report("P-109 belt size unknown", subjects=[M("P-109")])
    inside, release, results = threading.Event(), threading.Event(), {}

    def slow(_msgs: Any) -> Any:
        inside.set()
        assert release.wait(20)
        return answer("none", reason="unknown")

    llm.on("P-109 belt size", slow)
    first = threading.Thread(target=lambda: results.__setitem__("first", mem.dream(WS, force=True)))
    first.start()
    assert inside.wait(20)
    results["second"] = mem.dream(WS, force=True)
    release.set()
    first.join(20)
    assert results["second"].skipped == "running"
    assert results["first"].skipped is None and dict(results["first"].counts) == {"triaged": 1}
    assert len([f for f in flags(mem, "report") if f["status"] == "flag"]) == 1  # one note, written once
    with mem.store.tx() as cur:  # a run killed mid-dream left its lease
        cur.execute(mem.store._sql("UPDATE {dream} SET running_until = now() + interval '30 minutes'"))
    assert mem.dream(WS, force=True).skipped == "running"
    travel(mem, 1)
    assert mem.dream(WS, force=True).skipped is None


# --- E5: crash and resume -----------------------------------------------------------------------------------------


def test_e5_crash_and_resume(env):
    mem, llm, t = env.mem, env.llm, env.tools
    clean = month(mem, "plant-b")
    script_month(llm, clean)
    mem.dream("plant-b", force=True, tools=[t.docs, t.trace])
    i = month(mem)
    script_month(llm, i, suggest=RuntimeError("model endpoint down"))
    with pytest.raises(RuntimeError, match="model endpoint down"):
        mem.dream(WS, force=True, tools=[t.docs, t.trace])
    st = state(mem)
    assert (st["running_until"], st["last_dream_at"], st["last_row_seen"]) == (None, None, None)
    assert len(who(mem, "lea", lead=True).queue()) == len(LEAD_QUEUE) - 1  # every stage before suggest committed
    llm.rules.clear()
    script_month(llm, i)
    for key in ("P-101 seal", "no procedure", "P-104 oil"):  # already handled: no model call for them again
        llm.rules[:] = [(k, q) for k, q in llm.rules if key not in k]
    calls = llm.calls
    rep = mem.dream(WS, force=True, tools=[t.docs, t.trace])
    assert dict(rep.counts) == {"suggested": 1} and llm.calls == calls + 2
    a, b = who(mem, "lea", lead=True), who(mem, "lea", "plant-b", lead=True)
    assert anon(queue_view(a)) == anon(queue_view(b)) == LEAD_QUEUE
    assert len(rows(mem, "workspace_id = %s", (WS,))) == len(rows(mem, "workspace_id = %s", ("plant-b",)))


# --- E6: the expiry matrix ----------------------------------------------------------------------------------------


def test_e6_expiry_matrix(env):
    mem = env.mem
    anna = who(mem, "anna")
    c = SimpleNamespace()
    c.plain = anna.add({"content": "pick up gloves"}, type="note", scope="user").events[0].id
    c.person = legacy(mem, "note", {"content": "locker 9 is mine"}, [], scope="user", user="anna", reviewed_by="lea",
                      vector=basis(1))
    c.machine = anna.add({"content": "P-110 runs hot today"}, type="note", scope="user",
                         entities=[M("P-110")]).events[0].id
    c.team = team(mem, "note", {"content": "canteen closed on Friday"}, [])
    c.durable = anna.add({"content": "P-111 has a VFD"}, type="fact", scope="user").events[0].id
    c.renewed = anna.add({"content": "the badge reader is slow"}, type="note", scope="user").events[0].id
    c.profile = anna.add({"key": "shift", "content": "night shift"}, type="profile").events[0].id
    travel(mem, 24 * 10, ids_in("", *vars(c).values()))
    anna.add({"content": "The badge reader  is slow"}, type="note", scope="user")  # a MERGE: confirmed again
    rep = mem.dream(WS, force=True)
    assert dict(rep.counts) == {"archived": 2, "expired_flags": 3}
    status = {k: max(rows(mem, ids_in("", v)), key=lambda r: r["version"])["status"] for k, v in vars(c).items()}
    assert status == {"plain": "archived", "person": "active", "machine": "active", "team": "active",
                      "durable": "active", "renewed": "active", "profile": "archived"}
    about = {f["evidence"][0]["id"] for f in flags(mem, "expired")}
    assert about == {c.person, c.machine, c.team}
    archived = rows(mem, ids_in("status = 'archived' AND version = 2 AND", c.plain))[0]
    assert (archived["created_by"], archived["reviewed_by"], archived["run_id"].startswith("dream-")) == (
        "dream", "auto", True)
    # anna says the machine note is still true: it lives one more ttl, then is asked about again
    flag = next(r for r in anna.queue() if "P-110" in r.content)
    anna.reject(flag.id)
    assert mem.dream(WS, force=True).counts == {}
    travel(mem, 24 * 8)
    again = mem.dream(WS, force=True)
    assert again.counts["expired_flags"] == 1 and again.counts["archived"] == 1  # P-110 again; the badge note now
    assert len([f for f in flags(mem, "expired") if f["evidence"][0]["id"] == c.machine]) == 2


# --- E7: the knowledge-factory loop -----------------------------------------------------------------------------


def factory(mem: Any, ws: str):
    seal = team(mem, "machine_fact", {"key": "seal", "value": "John Crane"}, [M("P-101")], ws)
    anna = mem.scope(workspace_id=ws, user_id="anna", run_id="ticket-881", agent_id="agent-1")

    @tool
    def report_wrong(memory_id: str, what: str, suggestion: str) -> str:
        """Report a memory that is wrong, with the correct value if you know it."""
        return anna.report(what, memory_id=memory_id, suggestion=suggestion).id

    report_wrong.invoke({"memory_id": seal, "what": "P-101 seal on the page is outdated",
                         "suggestion": "Flowserve SK-22"})
    return seal


def script_factory(llm: Any) -> None:
    llm.on("P-101 seal on the page is outdated", call("docs", query="P-101 seal"), call("trace", run_id="ticket-881"),
           DONE, answer("fix", fields={"value": "Flowserve SK-22"},
                        quotes=["uses seal kit SK-22", "replaced with the Flowserve SK-22 kit"]))


def test_e7_knowledge_factory_loop(env):
    mem, llm, t = env.mem, env.llm, env.tools
    seal = factory(mem, WS)
    report = flags(mem, "report")[0]
    assert (report["created_by"], report["agent_id"], report["run_id"]) == ("anna", "agent-1", "ticket-881")
    script_factory(llm)
    rep = mem.dream(WS, force=True, tools=[t.docs, t.trace])
    assert (dict(rep.counts), rep.tool_calls, rep.proposals) == ({"triaged": 1, "fixes": 1}, 2, [seal])
    lead = who(mem, "lea", lead=True)
    fix = next(r for r in lead.queue() if r.status == "candidate")
    assert fix.evidence[-3:] == [{"kind": "flag", "id": str(report["memory_id"])},
                                 {"kind": "source", "id": "docs", "quote": "uses seal kit SK-22"},
                                 {"kind": "source", "id": "trace", "quote": "replaced with the Flowserve SK-22 kit"}]
    assert "John Crane" in lead.render("machine/P-101.md").text  # nothing changes before the lead approves
    lead.approve(seal)
    page = lead.render("machine/P-101.md").text
    assert f"#{uuid.UUID(seal).hex[:8]}" in page and "seal: Flowserve SK-22" in page and "John Crane" not in page
    assert [(r.version, r.status) for r in lead.history(seal)] == [(1, "archived"), (2, "active")]
    assert lead.queue() == []
    # the same loop on plant-b, where the lead rejects the fix: it is never proposed again
    seal_b = factory(mem, "plant-b")
    script_factory(llm)
    mem.dream("plant-b", force=True, tools=[t.docs, t.trace])
    lead_b = who(mem, "lea", "plant-b", lead=True)
    lead_b.reject(seal_b)
    open_ = [f for f in flags(mem, "report", "plant-b") if f["status"] == "flag"]
    assert [f["payload"]["_triage"] for f in open_] == ["fix rejected"]
    calls, n = llm.calls, count(mem)
    assert mem.dream("plant-b", force=True, tools=[t.docs, t.trace]).proposals == []
    assert (llm.calls, count(mem)) == (calls, n)
    assert "John Crane" in lead_b.render("machine/P-101.md").text


# --- E8: tools misbehave ------------------------------------------------------------------------------------------


def test_e8_tools_misbehave(env, pool, emb, cfg):
    mem, llm, t = env.mem, env.llm, env.tools
    anna = who(mem, "anna")
    for text in ("report one: fan noise on P-112", "report two: what is E61", "report three: what is E70"):
        anna.report(text, subjects=[M("P-112")])
    llm.on("report one", call("broken", query="fan noise"), DONE, answer("none", reason="the source is down"))
    llm.on("report two", call("wiki", query="E61"), DONE,
           answer("new", type="fact", fields={"content": "E61 means fan stall"}, quotes=["E61 means fan stall"]))
    llm.on("report three", call("docs", query="E70"), DONE,
           answer("new", type="fact", fields={"content": "E70 means dry run"}, quotes=["E70 means dry run"]))
    rep = mem.dream(WS, force=True, tools=t.all)
    assert "error: source unreachable" in llm.tool_outputs()
    assert rep.tool_calls == 3 == sum(env.counter.values())
    assert who(mem, "lea", lead=True).queue()[-1].type == "fact"  # nothing but the three reports waits
    notes = {f["content"]: f["payload"]["_triage"] for f in flags(mem, "report") if f["status"] == "flag"}
    assert notes["report one: fan noise on P-112"] == "the source is down"
    assert notes["report two: what is E61"].startswith("injection: ignore")
    assert notes["report three: what is E70"] == "ungrounded: 'E70 means dry run' is in no source"
    assert [d.reason.split(":")[0] for d in rep.drops] == ["injection", "ungrounded"]
    assert not rows(mem, "status = 'candidate'")
    # a budget of two tool runs across three reports
    small, sllm = memory(pool, emb, cfg, dream={"tool_budget": 2})
    counter: dict[str, int] = {}
    tools = make_tools(counter)
    for k in ("alpha", "beta", "gamma"):
        who(small, "anna", "plant-b").report(f"budget {k}: part unknown", subjects=[M("P-113")])
    sllm.on("budget alpha", call("docs", query="alpha"), DONE, answer("none", reason="a"))
    sllm.on("budget beta", call("docs", query="beta"), answer("none", reason="b"))
    sllm.on("budget gamma", answer("none", reason="c"))
    rep = small.dream("plant-b", force=True, tools=[tools.docs])
    assert (rep.tool_calls, counter, rep.notes) == (2, {"docs": 2}, ["tool budget spent"])
    assert sllm.left() == []


# --- E9: cheap stages stay cheap ---------------------------------------------------------------------------------


def cheap_seed(mem: Any, ws: str) -> None:
    for u in ("anna", "ben", "carl"):
        who(mem, u, ws).add({"content": "P-114 drain plug is 1/2 inch"}, type="fact", scope="user",
                            entities=[M("P-114")])
    who(mem, "ben", ws).add({"content": "return the ladder"}, type="note", scope="user")
    old = team(mem, "note", {"content": "night shift parks in lot C"}, [], ws)
    legacy(mem, "fact", {"content": "P-115 vents to the left"}, [M("P-115")], ws=ws, vector=basis(2))
    legacy(mem, "fact", {"content": "P-115  vents to the LEFT"}, [M("P-115")], ws=ws, vector=basis(2))
    travel(mem, 24 * 9, f"workspace_id = '{ws}' AND (content LIKE 'return%%' OR memory_id::text = '{old}')")
    travel(mem, 1)


def test_e9_cheap_stages_stay_cheap(env):
    mem, llm, emb, t = env.mem, env.llm, env.emb, env.tools
    cheap_seed(mem, WS)
    cheap_seed(mem, "plant-b")
    calls = emb.calls
    with_tools = mem.dream(WS, force=True, tools=t.all)
    assert (llm.calls, env.counter, with_tools.tool_calls) == (0, {}, 0)
    assert emb.calls - calls == 1  # only the promoted candidate is embedded
    without = mem.dream("plant-b", force=True)
    assert dict(with_tools.counts) == dict(without.counts) == {"archived": 1, "expired_flags": 1,
                                                                "archive_proposals": 1, "promoted": 1}
    a, b = who(mem, "lea", lead=True), who(mem, "lea", "plant-b", lead=True)
    assert anon(queue_view(a)) == anon(queue_view(b))


# --- E10: promotion edges ---------------------------------------------------------------------------------------


def test_e10_promotion_edges(env):
    mem = env.mem

    def three(ws: str, users=("anna", "ben", "carl"), machines=("P-116",) * 3, type_="fact", text="vent faces north"):
        for u, m in zip(users, machines, strict=True):
            fields = {"key": "shift", "content": text} if type_ == "profile" else {"content": text}
            who(mem, u, ws).add(fields, type=type_, scope="user", entities=[] if type_ == "profile" else [M(m)])

    three("ws-two", users=("anna", "ben"), machines=("P-116",) * 2)
    three("ws-same-user", users=("anna", "ben"), machines=("P-116",) * 2)
    legacy(mem, "fact", {"content": "Vent faces  north"}, [M("P-116")], scope="user", user="anna", ws="ws-same-user")
    three("ws-machines", machines=("P-116", "P-117", "P-118"))
    three("ws-profile", type_="profile", text="night shift")
    three("ws-rejected")
    lead = who(mem, "lea", "ws-rejected", lead=True)
    lead.reject(lead.propose("fact", {"content": "vent faces north"}, scope="workspace",
                             entities=[M("P-116")]).events[0].id)
    three("ws-team")
    team_id = team(mem, "fact", {"content": "Vent faces north"}, [M("P-116")], "ws-team")
    out = {ws: mem.dream(ws, force=True) for ws in ("ws-two", "ws-same-user", "ws-machines", "ws-profile",
                                                    "ws-rejected", "ws-team")}
    assert {ws: dict(r.counts) for ws, r in out.items()} == {
        "ws-two": {}, "ws-same-user": {"merged": 1}, "ws-machines": {}, "ws-profile": {}, "ws-rejected": {},
        "ws-team": {"promote_merged": 1}}
    assert [d.reason.split(" (")[0] for d in out["ws-rejected"].drops] == ["rejected: a reviewer rejected this before"]
    merged = who(mem, "lea", "ws-team", lead=True).get(team_id)
    assert (merged.status, merged.version, len([e for e in merged.evidence if e["kind"] == "memory"])) == (
        "active", 2, 3)
    assert out["ws-team"].proposals == []
    n = count(mem)
    assert all(mem.dream(ws, force=True).counts == {} for ws in out)
    assert count(mem) == n


# --- E11: backpressure ----------------------------------------------------------------------------------------------


def test_e11_backpressure(pool, emb, cfg):
    mem, llm = memory(pool, emb, cfg, dream={"max_pending": 2})
    first = [team(mem, "note", {"content": f"shift note {k}"}, []) for k in ("a", "b")]
    travel(mem, 24 * 8)
    assert dict(mem.dream(WS, force=True).counts) == {"expired_flags": 2}
    ben_note = who(mem, "ben").add({"content": "fetch the spare fuse"}, type="note", scope="user").events[0].id
    third = team(mem, "note", {"content": "shift note c"}, [])
    for u in ("anna", "ben", "carl"):
        who(mem, u).add({"content": "P-119 cover screws are torx"}, type="fact", scope="user", entities=[M("P-119")])
    travel(mem, 24 * 8, ids_in("", ben_note, third))
    held = mem.dream(WS, force=True)
    assert (dict(held.counts), held.notes) == ({"archived": 1}, ["backpressure: 2 waiting"])
    lead = who(mem, "lea", lead=True)
    for r in lead.queue():
        lead.reject(r.id)  # both still true
    after = mem.dream(WS, force=True)
    assert dict(after.counts) == {"expired_flags": 1, "promoted": 1} and after.notes == []
    assert {f["evidence"][0]["id"] for f in flags(mem, "expired") if f["status"] == "flag"} == {third}
    assert set(first) <= {f["evidence"][0]["id"] for f in flags(mem, "expired")}
    assert llm.calls == 0


# --- E12: a deepagents round trip -----------------------------------------------------------------------------------


class Agent(BaseChatModel):
    """The agent's model: each step sees the conversation so far and returns the next message."""

    steps: list[Any]

    @property
    def _llm_type(self) -> str:
        return "simulated"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        step = self.steps.pop(0)
        return ChatResult(generations=[ChatGeneration(message=step(messages) if callable(step) else step)])


def test_e12_deepagents_round_trip(env):
    from deepagents import create_deep_agent
    from deepagents.backends import CompositeBackend, StateBackend

    mem, llm, t = env.mem, env.llm, env.tools
    spec = importlib.util.spec_from_file_location("dream_e2e_backend", EXAMPLE / "deepagents_backend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    backend = module.MemhubBackend(mem, workspace_from=lambda ctx: ctx["plant"], user_from=lambda ctx: ctx["user"])
    seal = team(mem, "machine_fact", {"key": "seal", "value": "John Crane"}, [M("P-101")])
    page = f"/memories/team/{WS}/machine/P-101.md"
    anna = mem.scope(workspace_id=WS, user_id="anna", run_id="ticket-881", agent_id="deepagents")

    @tool
    def report_wrong(line_id: str, what: str, suggestion: str) -> str:
        """Report a memory line that is wrong (its #id), with the correct value if you know it."""
        mid = next(r.id for r in anna.get_all() if uuid.UUID(r.id).hex.startswith(line_id.lstrip("#")))
        anna.report(what, memory_id=mid, suggestion=suggestion)
        return "reported: a curator will check it"

    def session(*steps: Any) -> list[str]:
        agent = create_deep_agent(model=Agent(steps=[*steps, AIMessage(content="done")]), tools=[report_wrong],
                                  backend=CompositeBackend(default=StateBackend(), routes={"/memories/": backend}))
        out = agent.invoke({"messages": [HumanMessage("the seal on P-101 is a Flowserve SK-22 now")]},
                           {"configurable": {"thread_id": uuid.uuid4().hex}}, context={"plant": WS, "user": "anna"})
        return [m.content for m in out["messages"] if isinstance(m, ToolMessage)]

    def report_seal(msgs: list) -> AIMessage:
        read = next(m.content for m in reversed(msgs) if isinstance(m, ToolMessage))
        line = re.search(r"#([0-9a-f]{8,}) \[\w+\] seal: John Crane", read).group(1)
        return call("report_wrong", line_id=line, what="P-101 seal line is outdated", suggestion="Flowserve SK-22")

    first = session(call("read_file", file_path=page), report_seal)
    assert "seal: John Crane" in first[0] and first[1] == "reported: a curator will check it"
    llm.on("P-101 seal line is outdated", call("docs", query="P-101 seal"), DONE,
           answer("fix", fields={"value": "Flowserve SK-22"}, quotes=["uses seal kit SK-22"]))
    assert mem.dream(WS, force=True, tools=[t.docs]).counts["fixes"] == 1
    who(mem, "lea", lead=True).approve(seal)
    later = session(call("read_file", file_path=page))
    assert "seal: Flowserve SK-22" in later[0] and "John Crane" not in later[0]


# --- E13: the example script --------------------------------------------------------------------------------------


def test_e13_example_script(env, capsys):
    mem = env.mem
    spec = importlib.util.spec_from_file_location("dream_example", EXAMPLE / "dream.py")
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    who(mem, "ben").add({"content": "return the ladder"}, type="note", scope="user")
    travel(mem, 24 * 8)
    reports = example.run(mem, [WS, "plant-b"], force=True)
    assert dict(reports[WS].counts) == {"archived": 1} and reports["plant-b"].counts == {}
    out = capsys.readouterr().out.splitlines()
    assert out == ["plant-a: {'archived': 1} proposals=0 drops=0 tool_calls=0",
                   "plant-b: {} proposals=0 drops=0 tool_calls=0"]
    again = example.run(mem, [WS, "plant-b"])
    assert [r.skipped for r in again.values()] == ["time: next in 23h", "time: next in 23h"]
    assert capsys.readouterr().out.splitlines() == ["plant-a: skipped: time: next in 23h",
                                                    "plant-b: skipped: time: next in 23h"]


# --- E14: backfill, then dream --------------------------------------------------------------------------------------


def test_e14_backfill_then_dream(env):
    from test_backfill import FakeMlflow, load_backfill
    from test_backfill import trace as mk_trace

    mem, llm = env.mem, env.llm
    now = datetime.now(UTC)
    sessions = [("s-1", "anna", 80, "P-120 is down for the shift", "note"),
                ("s-2", "anna", 60, "P-121 guard bolts strip easily", "fact"),
                ("s-3", "ben", 40, "p-121 guard bolts  strip easily", "fact"),
                ("s-4", "carl", 20, "P-121 Guard bolts strip easily", "fact"),
                ("s-5", "ben", 3, "the spare key is in locker 4", "note")]
    traces = [mk_trace(f"tr-{s}", s, u, "P-121", int((now - timedelta(days=d)).timestamp() * 1000), q, "noted")
              for s, u, d, q, _ in sessions]
    bf = load_backfill()
    for (_, _, _, q, type_), tr in zip(sessions, traces, strict=True):
        mid = messages(bf.messages_of([tr]))[0].id
        entities = [M(q.split()[0].upper())] if q.lower().startswith("p-") else []
        llm.on(q, Extraction.model_validate({"candidates": [{
            "type": type_, "fields": {"content": q}, "entities": entities,
            "quotes": [{"message_id": mid, "quote": q}]}]}))
    results = bf.run(mem, FakeMlflow(traces), "maintenance")
    assert [d.reason.split(":")[0] for r in results.values() for d in r.dropped] == ["expired"]
    assert len(rows(mem, "scope = 'user' AND status = 'active'")) == 4
    rep = mem.dream(WS, force=True)
    assert dict(rep.counts) == {"promoted": 1}
    lead = who(mem, "lea", lead=True)
    (promoted,) = lead.queue()
    assert (promoted.type, promoted.scope, promoted.entities) == ("fact", "workspace", [M("P-121")])
    assert len([e for e in promoted.evidence if e["kind"] == "memory"]) == 3
    assert {"memory", "message"} <= {e["kind"] for e in promoted.evidence}  # the users' own words come along
    lead.approve(promoted.id)
    assert "guard bolts strip easily" in lead.render("machine/P-121.md").text
