"""Phase 3: teams and conversations. Three workspaces (fabA-WA, fabB-WB, fabC-WC), three technicians and a lead each,
16-turn conversations per technician through `add(messages, infer=True)`; then isolation, review, search (keywords only,
then embeddings), tiers, pages. Each test that searches runs once per mode."""
from __future__ import annotations

import pytest
from kit import FABS, FAULTS, ISSUES, LEAD_ROLE, MODEL, SEALS, M, RuleLLM, Turn, conversation, messages

from memhub_lite import NotFound

EVENTS = [  # per user index: profile, model, known_issue, fix, note, fault_code, seal, safety
    ["ADD", "ADD", "PENDING", "PENDING", "ADD", "PENDING", "ADD", "PENDING"],
    ["ADD", "MERGE", "MERGE", "PENDING", "ADD", "MERGE", "MERGE", "MERGE"],
    ["ADD", "MERGE", "PENDING", "PENDING", "ADD", "MERGE", "UPDATE", "MERGE"],
]
DROPS = ["require", "injection", "ungrounded", "unknown_key", "assistant_only"]


def who(mem, ws, user, *, lead=False, run="chat"):
    return mem.scope(workspace_id=ws, user_id=user, run_id=f"{run}-{user}", roles=[LEAD_ROLE] if lead else [])


def ingest(mem):
    out = {}
    for ws, f in FABS.items():
        for u in f["users"]:
            out[(ws, u)] = who(mem, ws, u).add(messages(conversation(ws, u)), infer=True, thread_id=f"{ws}/{u}")
    return out


def approve_all(mem, ws):
    lead = who(mem, ws, FABS[ws]["lead"], lead=True)
    for r in lead.queue():
        if r.status == "candidate":
            lead.approve(r.id)
    return lead


@pytest.fixture
def fab(make, mode, embedder_for):
    mem = make(embedder=embedder_for(mode))
    return mem, ingest(mem)


@pytest.fixture
def fab1(make):
    """One mode is enough where search is not what is tested."""
    mem = make()
    return mem, ingest(mem)


def test_t01_sixteen_turn_conversations_per_user(fab, mode, record):
    """T01: 9 technicians x 16 user turns: every turn becomes the designed event, every planted bad turn the designed
    drop, identically with keyword-only and concept embeddings."""
    _, results = fab
    table = {}
    for (ws, u), res in results.items():
        i = FABS[ws]["users"].index(u)
        assert len([t for t in conversation(ws, u) if t.user]) >= 10
        assert [e.event for e in res.events] == EVENTS[i], (ws, u)
        assert [d.reason.split(":")[0] for d in res.dropped] == DROPS, (ws, u)
        table[f"{ws}/{u}"] = " ".join(e.event for e in res.events)
    record(mode=mode, users=len(results), turns_per_user=16, events=table)


def test_t02_thread_watermark(fab1, record):
    """T02: the same thread again writes nothing and calls no model; two more turns are the only messages extracted;
    a rewritten thread is read again and only merges."""
    mem, _ = fab1
    llm: RuleLLM = mem.llm
    ana = who(mem, "fabA-WA", "ana")
    turns = conversation("fabA-WA", "ana")
    before = llm.calls["Extraction"]
    assert ana.add(messages(turns), infer=True, thread_id="fabA-WA/ana").events == []
    assert llm.calls["Extraction"] == before
    more = turns + [Turn("I am the pump specialist on this site.", "ok", "profile"),
                    Turn("Also P-102 seal is Flowserve SK-20.", "ok", "machine_fact")]
    res = ana.add(messages(more), infer=True, thread_id="fabA-WA/ana")
    assert [(e.type, e.event) for e in res.events] == [("profile", "ADD"), ("machine_fact", "ADD")]
    assert llm.calls["Extraction"] == before + 1
    rewritten = [Turn("(edited) Hi again.", "Hello", "-")] + turns[1:]
    res = ana.add(messages(rewritten), infer=True, thread_id="fabA-WA/ana")
    events = {(e.type, e.event) for e in res.events}
    # FINDING F-1: replaying ana's old words puts her old seal back over carla's newer value (no time order)
    assert ("machine_fact", "UPDATE") in events and {e for _, e in events} <= {"MERGE", "UPDATE"}
    seal = next(r for r in ana.get_all(types=["machine_fact"]) if r.payload["key"] == "seal")
    record(rewritten_events=sorted(events), seal_after_replay=seal.content)
    assert seal.content == "seal: Flowserve SK-20"


def test_t03_workspaces_are_isolated(fab1):
    """T03: fabA and fabB both have a P-101 with different models; nothing crosses: get, get_all, search, pages."""
    mem, _ = fab1
    ana, diego = who(mem, "fabA-WA", "ana"), who(mem, "fabB-WB", "diego")
    a_model = next(r for r in ana.get_all(types=["machine_fact"]) if r.payload["key"] == "model"
                   and M("P-101") in r.entities)
    assert a_model.content == "model: CR-32"
    with pytest.raises(NotFound):
        diego.get(a_model.id)
    with pytest.raises(NotFound):
        diego.history(a_model.id)
    assert all(r.workspace_id == "fabB-WB" for r in diego.get_all(status=None))
    assert "CR-32" not in diego.render("machine/P-101.md").text and "NK-80" in diego.render("machine/P-101.md").text
    assert all(h.workspace_id == "fabB-WB" and "CR-32" not in h.content for h in diego.search("CR-32"))
    lead_b = who(mem, "fabB-WB", "leo", lead=True)
    assert all(r.workspace_id == "fabB-WB" for r in lead_b.queue())


def test_t04_personal_memory_is_private_team_memory_shared(fab1):
    """T04: a technician's profile and notes are theirs alone; machine facts are the team's."""
    mem, _ = fab1
    ana, bruno = who(mem, "fabA-WA", "ana"), who(mem, "fabA-WA", "bruno")
    mine = ana.get_all(types=["profile", "note"])
    assert {r.type for r in mine} == {"profile", "note"} and all(r.user_id == "ana" for r in mine)
    for r in mine:
        with pytest.raises(NotFound):
            bruno.get(r.id)
    assert {r.user_id for r in bruno.get_all(types=["profile", "note"])} == {"bruno"}
    team = {r.id for r in ana.get_all(types=["machine_fact"])}
    assert team == {r.id for r in bruno.get_all(types=["machine_fact"])} and len(team) == 2
    assert "night shift" in ana.render("general.md", personal=True).text
    assert "night shift" not in bruno.render("general.md", personal=True).text
    assert "day shift" in bruno.render("general.md", personal=True).text


def test_t05_evidence_and_versions(fab1, record):
    """T05: the model fact said by 3 people is one memory (3 versions, one per run); the seal slot shows ADD, MERGE,
    UPDATE as versions, the old value archived."""
    mem, _ = fab1
    lia = who(mem, "fabA-WA", "lia", lead=True)
    facts = {r.payload["key"]: r for r in lia.get_all(types=["machine_fact"])}
    model = facts["model"]
    hist = lia.history(model.id)
    assert [h.version for h in hist] == [1, 2, 3]
    # a MERGE copies the target row: bruno's and carla's confirmations leave no run_id, user_id nor new quote
    record(merge_run_ids=[h.run_id for h in hist], merge_user_ids=[h.user_id for h in hist])
    assert {e["id"] for e in model.entities} == {"P-101", "CR-32"}
    record(model_quotes=len([e for e in model.evidence if e["kind"] == "message"]))
    seal = facts["seal"]
    assert seal.content == f"seal: {SEALS['fabA-WA'][1]}"
    hist = lia.history(seal.id)
    assert [(h.version, h.status, h.content) for h in hist] == [
        (1, "archived", f"seal: {SEALS['fabA-WA'][0]}"), (2, "archived", f"seal: {SEALS['fabA-WA'][0]}"),
        (3, "active", f"seal: {SEALS['fabA-WA'][1]}")]
    assert hist[2].reviewed_by == "auto" and hist[0].user_id == "ana"


@pytest.mark.xfail(strict=True, reason="FINDING F-2: evidence entries are deduplicated by message hash (role, text, "
                   "timestamp) and a MERGE copies run_id/user_id of the target: three people saying the same "
                   "sentence leave one quote and no trace of who confirmed it")
def test_t05b_each_person_keeps_their_quote(fab1):
    """T05b: the model fact said by ana, bruno and carla keeps 3 quotes (one per person)."""
    mem, _ = fab1
    lia = who(mem, "fabA-WA", "lia", lead=True)
    model = next(r for r in lia.get_all(types=["machine_fact"]) if r.payload["key"] == "model")
    assert len([e for e in model.evidence if e["kind"] == "message"]) == 3


def test_t06_review_queue_approve_reject(fab1, record):
    """T06: each lead's queue holds that fab's candidates; a technician cannot review; approve makes them searchable;
    a rejected fix proposed again is refused unless the user asked for it."""
    mem, _ = fab1
    lia, ana = who(mem, "fabA-WA", "lia", lead=True), who(mem, "fabA-WA", "ana")
    q = lia.queue()
    kinds = sorted(r.type for r in q)
    assert kinds == ["fault_code", "fix", "fix", "fix", "known_issue", "known_issue", "safety"]
    assert ana.queue() == []
    from memhub_lite import Forbidden
    with pytest.raises(Forbidden):
        ana.approve(q[0].id)
    fixes = [r for r in q if r.type == "fix"]
    rejected = lia.reject(fixes[2].id)
    assert rejected.status == "rejected"
    for r in q:
        if r.id != fixes[2].id:
            assert lia.approve(r.id).status == "active"
    assert lia.queue() == []
    again = ana.propose("fix", fixes[2].payload, entities=fixes[2].entities)
    assert again.events == [] and again.dropped[0].reason.startswith("rejected:")
    forced = ana.propose("fix", fixes[2].payload, entities=fixes[2].entities, user_requested=True)
    assert forced.events[0].status == "candidate"
    hits = ana.search("strainer")
    assert hits and hits[0].type == "fix"
    record(queue=kinds)


# --- search: keywords only, then embeddings ---------------------------------------------------------------------

QUERIES = [  # (query, expected substring of the top-3, keywords finds it?, embeddings finds it?)
    ("E47", "E47: contactor K1 failed", True, True),
    ("strainer", "clogged strainer", True, True),
    ("which pump is shaking?", ISSUES["fabA-WA"][0][0], False, True),
    ("the pump is dripping", ISSUES["fabA-WA"][1][0], False, True),
    ("is it dangerous to open the pump? lock", "lock out the motor", True, True),
    ("NK-80", None, False, False),  # fabB's model: never found from fabA
]


def test_t07_search_keywords_then_embeddings(fab, mode, record):
    """T07: the same questions in both phases: exact tokens (codes, parts) are found by keywords alone; paraphrases
    ("shaking" for "vibrates") need embeddings; another fab's data is never found."""
    mem, _ = fab
    approve_all(mem, "fabA-WA")
    bruno = who(mem, "fabA-WA", "bruno")
    found = {}
    for query, want, kw, emb in QUERIES:
        hits = bruno.search(query, top_k=3)
        top = [h.content for h in hits]
        ok = want is not None and any(want in c for c in top)
        found[query] = {"found": ok, "by": [h.matched_by for h in hits][:1]}
        assert ok == (kw if mode == "keywords" else emb), (mode, query, top)
        assert all(h.workspace_id == "fabA-WA" for h in hits)
    vec_only = bruno.search("which pump is shaking?", hybrid=False)
    assert bool(vec_only) == (mode == "embeddings")
    record(mode=mode, results=found)


def test_t08_widen_tiers(fab1):
    """T08: widen=True on P-101 returns P-101's memories, then its model CR-32's (another unit's), then general."""
    mem, _ = fab1
    lia = approve_all(mem, "fabA-WA")
    lia.propose("known_issue", {"behavior": "impeller wears early", "impact": "low flow after a year",
                                "failure_mode": "low output"}, entities=[MODEL("CR-32")], approve=True)
    hits = lia.search("model seal strainer impeller contactor lock", top_k=20, widen=True, filters={"entities": [M("P-101")]})
    tiers = [h.tier for h in hits]
    assert tiers == sorted(tiers, key=["subject", "broader", "general"].index)
    by = {t: [h.content for h in hits if h.tier == t] for t in ("subject", "broader", "general")}
    assert "model: CR-32" in by["subject"]
    assert any(c.startswith("E47") for c in by["general"])


def test_t08b_widen_broader_tier_by_keyword(make):
    """T08b: keywords only: the model tier finds the CR-32 known issue by its word "impeller"."""
    from kit import KeywordOnlyEmbeddings
    mem = make(embedder=KeywordOnlyEmbeddings())
    ingest(mem)
    lia = approve_all(mem, "fabA-WA")
    lia.propose("known_issue", {"behavior": "impeller wears early", "impact": "low flow after a year",
                                "failure_mode": "low output"}, entities=[MODEL("CR-32")], approve=True)
    hits = lia.search("impeller", top_k=20, widen=True, filters={"entities": [M("P-101")]})
    assert any(h.tier == "broader" and "impeller" in h.content for h in hits)


def test_t07b_keyword_search_in_a_small_workspace(make):
    """T07b: a new workspace with 3 memories, 2 holding "E47": searching "E47" by keywords finds both."""
    from kit import KeywordOnlyEmbeddings
    a = who(make(embedder=KeywordOnlyEmbeddings()), "fabZ-WZ", "zoe")
    for t in ("E47 means contactor K1 failed", "P-102 vibrates above 3000 rpm", "E47 also trips the breaker"):
        a.add(t)
    assert len(a.search("E47")) == 2


def test_t09_pages(fab1, record):
    """T09: team README lists every page; a machine page links its model; the model page lists its units; a personal
    README lists only the caller's pages."""
    mem, _ = fab1
    lia = approve_all(mem, "fabA-WA")
    readme = lia.render("README.md").text
    for p in ("machine/P-101.md", "machine/P-102.md", "machine/C-201.md", "model/CR-32.md", "general.md"):
        assert f"- {p}:" in readme, p
    p101 = lia.render("machine/P-101.md").text
    assert "model: CR-32 → model/CR-32.md" in p101 and "## Fix" in p101
    assert "units: P-101" in lia.render("model/CR-32.md").text
    general = lia.render("general.md").text
    assert f"{FAULTS['fabA-WA'][0]}: {FAULTS['fabA-WA'][1]}" in general and "lock out the motor" in general
    mine = who(mem, "fabA-WA", "ana").render("README.md", personal=True).text
    assert "machine/C-201.md" in mine  # her note is about C-201
    record(readme=readme)


def test_t10_manage_update_conflict(fab1):
    """T10: owners edit their notes; a technician cannot edit a team fact; a lead's edit is a person's value, so a later
    conversation with another value is a CONFLICT waiting for review, not an overwrite."""
    mem, _ = fab1
    from memhub_lite import Forbidden
    ana, bruno, lia = who(mem, "fabA-WA", "ana"), who(mem, "fabA-WA", "bruno"), who(mem, "fabA-WA", "lia", lead=True)
    note = ana.get_all(types=["note"])[0]
    assert ana.update(note.id, "check the oil level on C-201 every friday").events[0].version == 2
    with pytest.raises(NotFound):
        bruno.update(note.id, "x")
    seal = next(r for r in ana.get_all(types=["machine_fact"]) if r.payload["key"] == "seal")
    with pytest.raises(Forbidden):
        ana.update(seal.id, {"value": "Flowserve SK-30"})
    ev = lia.update(seal.id, {"value": "Flowserve SK-30"}).events[0]
    assert ev.status == "active" and lia.get(seal.id).created_by == "user:lia"
    res = bruno.add([{"role": "user", "content": "C-201 seal is Flowserve SK-99."}], infer=True, thread_id="b2")
    assert [(e.event, e.status) for e in res.events] == [("CONFLICT", "candidate")]
    assert lia.get(seal.id).content == "seal: Flowserve SK-30"
    lia.approve(res.events[0].id)
    assert lia.get(seal.id).content == "seal: Flowserve SK-99"


def test_t11_delete_and_delete_all(fab1):
    """T11: soft delete archives (history kept); hard delete erases; delete_all erases only the caller's personal rows
    in that fab; team memories with their quotes stay; other fabs untouched."""
    mem, _ = fab1
    ana = who(mem, "fabA-WA", "ana")
    note = ana.get_all(types=["note"])[0]
    ana.delete(note.id)
    with pytest.raises(NotFound):
        ana.get(note.id)
    assert ana.history(note.id)[-1].status == "archived"
    ana.delete(note.id, hard=True)
    with pytest.raises(NotFound):
        ana.history(note.id)
    n = ana.delete_all()
    assert n >= 1 and ana.get_all(types=["profile", "note"], status=None) == []
    lia = who(mem, "fabA-WA", "lia", lead=True)
    model = next(r for r in lia.get_all(types=["machine_fact"]) if r.payload["key"] == "model")
    assert any(e.get("quote") for e in model.evidence)
    assert who(mem, "fabB-WB", "diego").get_all(types=["profile"])


def test_t12_promote_personal_to_team(fab1):
    """T12: a technician shares a personal note with the team; it is reconciled and routed like any team write."""
    mem, _ = fab1
    ana, bruno = who(mem, "fabA-WA", "ana"), who(mem, "fabA-WA", "bruno")
    note = ana.get_all(types=["note"])[0]
    ev = ana.promote(note.id).events[0]
    assert ev.scope == "workspace" and ev.status == "active"   # note: review false
    assert bruno.get(ev.id).content == note.content
    assert ana.get(note.id).scope == "user"                     # the personal note stays


def test_t13_bad_model_output(make, record):
    """T13: a model that answers garbage twice drops that slice with `bad_output`; the other slice is kept. The
    thread's watermark still moves past the failed slice (a re-run does not retry it)."""
    llm = RuleLLM()
    mem = make(llm=llm)
    ana = who(mem, "fabA-WA", "ana")
    llm.fail = 2
    res = ana.add(messages(conversation("fabA-WA", "ana")), infer=True, thread_id="t13")
    assert next(d.reason.split(":")[0] for d in res.dropped) == "bad_output" and res.events
    again = ana.add(messages(conversation("fabA-WA", "ana")), infer=True, thread_id="t13")
    record(rerun_events=len(again.events), note="failed slice is not retried on re-run (watermark moved)")
    assert again.events == []


def test_t14_two_technicians_at_once(make, pool, record):
    """T14: two technicians of one fab ingest the same model fact at the same moment from two connections."""
    import threading

    from fakes import DuckPool
    mems = [make(), make()]
    pools = [DuckPool(pool.dsn), DuckPool(pool.dsn)]
    for m, p in zip(mems, pools):
        m.store.db = p
    chat = [{"role": "user", "content": "For the record, P-102 model is CR-32."}]
    barrier = threading.Barrier(2)

    def go(i):
        barrier.wait()
        who(mems[i], "fabA-WA", ["ana", "bruno"][i]).add(chat, infer=True, thread_id=f"race{i}")
    ts = [threading.Thread(target=go, args=(i,)) for i in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    [p.close() for p in pools]
    rows = [r for r in who(make(), "fabA-WA", "lia", lead=True).get_all(types=["machine_fact"])
            if M("P-102") in r.entities]
    record(model_fact_memories=len(rows))
    assert len(rows) == 1, f"a race wrote {len(rows)} memories for one slot"


def test_t15_a_guess_is_not_stored_as_a_fact(make):
    """T15: "I guess P-102 lubricant could be ISO VG 68" never becomes an active team fact."""
    class Hedging(RuleLLM):  # a real model quotes the user's hedged words exactly
        def extract(self, text):
            out = super().extract(text)
            for c in out.candidates:
                for q in c.quotes:
                    if "lubricant is" in q.quote:
                        q.quote = q.quote.replace("lubricant is", "lubricant could be")
            return out
    mem = make(llm=Hedging())
    who(mem, "fabA-WA", "ana").add(messages(conversation("fabA-WA", "ana")), infer=True)
    lia = who(mem, "fabA-WA", "lia", lead=True)
    assert not [r for r in lia.get_all(types=["machine_fact"]) if r.payload["key"] == "lubricant"]
