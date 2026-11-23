"""#9: the PRD's three Simulation scenarios end to end on the test Postgres (checks of `.specs/features/
maintenance-pilot`). Models are simulated: extraction is scripted on `FakeChatModel`, and the similarities the PRD
names are pinned on `FakeEmbeddings` (`emb.at(s)` has cosine `s` to `emb.axis()`, M1's and M5's content).

Setup (PRD): workspace `plant-a`, approver role `maintenance_lead`, `fix` and `machine_fact` workspace scope waiting
for review, `profile` user scope active at once, `duplicate: 0.92`, `judge_band: [0.80, 0.92]`. The memory.md is the
maintenance file the PRD ran on (`tests/fixtures/maintenance_f2.md`: `machine_fact` keyed, no `review:` so the
project rule `workspace` makes it wait).

Two PRD rows changed when its own "What the simulation surfaced" gaps were fixed, and are asserted as the product
behaves now: S2 C8 (a vibration reading) is dropped `unknown_key` since `machine_fact` is keyed (AD-008), so S3 #2 has
no M10 to reject; S2 C7 names no machine, so `entities=` fills P-101 as a default (AD-024) and it still merges.
"""
from __future__ import annotations

import pytest
from conftest import MAINTENANCE_F2
from fakes import FakeChatModel

from memhub_lite import Memory, NotFound, ValidationError
from memhub_lite.extract import Extraction, messages

LEAD_ROLE = "maintenance_lead"
FIX_1 = {"symptom": "XXX", "steps": [{"cause": "DSQPODPO", "action": "IODSQOIDIQ"},
                                     {"cause": "BBBBBB", "action": "9DSIQJDIJ"}], "outcome": "solved"}
FIX_1B = {**FIX_1, "symptom": "XXX again"}  # WO_130 / WO_200: the same fix, worded differently (similarity 0.97)
P101 = {"type": "machine", "id": "P-101"}
CHAT_2 = [
    ("user", "P-101 is vibrating at 7.2 mm/s again. I'm on night shift, I cover the pumps on line 2."),
    ("assistant", "Could be bearing wear or misalignment. Check lubrication too."),
    ("user", ("Bearings are fine. Laser alignment shows a 0.3 mm offset on the coupling, same thing P-102 had last "
             "month.")),
    ("assistant", "Realign under 0.05 mm and re-torque the base bolts."),
    ("user", ("Done: realigned to 0.04 mm, base bolts at 80 Nm. Vibration down to 2.1 mm/s, solved. P-101 is a "
             "Grundfos CR-32 with a Flowserve seal.")),
    ("assistant", "Great, logged."),
]
FIX_5 = {"symptom": "vibration 7.2 mm/s", "steps": [{"cause": "coupling misaligned 0.3 mm",
                                                      "action": "laser realign to 0.04 mm, base bolts to 80 Nm"}],
         "outcome": "solved"}
FIX_7 = {"symptom": "coupling misalignment", "steps": [{"cause": "coupling offset",
                                                        "action": "realign the coupling"}], "outcome": "solved"}


@pytest.fixture
def sim(pool, emb, cfg):
    llm = FakeChatModel()
    mem = Memory(db=pool, llm=llm, embedder=emb, config={
        **cfg, "memory": str(MAINTENANCE_F2), "roles": {"approve": LEAD_ROLE},
        "reconcile": {"duplicate": 0.92, "judge_band": [0.80, 0.92]}})
    return mem


def scope(mem, user, run, *, lead=False):
    return mem.scope(workspace_id="plant-a", user_id=user, run_id=run, roles=[LEAD_ROLE] if lead else [])


def chat(turns):
    return [{"role": r, "content": c} for r, c in turns]


def quote(msgs, i, text):
    assert text in msgs[i].content, (i, text)
    return {"message_id": msgs[i].id, "quote": text}


def content(mem, type_, fields):
    return mem.check_fields(type_, fields)["content"]


def evidence_ids(rec):
    return [e["id"] for e in rec.evidence]


def machines(rec):
    return sorted(e["id"] for e in rec.entities if e["type"] == "machine")


# --- Scenario 1: importing work orders ------------------------------------------------------------------------


def scenario_1(mem, emb):
    emb.pinned[content(mem, "fix", FIX_1)] = emb.axis()
    emb.pinned[content(mem, "fix", FIX_1B)] = emb.at(0.97)
    bot = scope(mem, "import-bot", "import-11-14")
    wo = lambda *ids: [{"kind": "work_order", "id": i} for i in ids]
    abc = lambda *ids: [{"type": "machine", "id": i} for i in ids]
    out = {}
    out[1] = bot.add(FIX_1, type="fix", entities=abc("ABC123", "ABC124"), evidence=wo("WO_123", "WO_124"))
    out[2] = bot.add(FIX_1B, type="fix", entities=abc("ABC123"), evidence=wo("WO_130"))
    out[3] = bot.add({"symptom": "XXX", "steps": [{"cause": "worn impeller", "action": "replace impeller"}],
                      "outcome": "solved"}, type="fix", entities=abc("ABC125"), evidence=wo("WO_131"))
    with pytest.raises(ValidationError, match="outcome"):
        bot.add({**FIX_1, "outcome": "not solved"}, type="fix", entities=abc("ABC123"), evidence=wo("WO_132"))
    out[5] = bot.add({"key": "seal", "value": "John Crane T21"}, type="machine_fact", entities=abc("ABC123"),
                     evidence=wo("WO_133"))
    lead = scope(mem, "lead-03", "review", lead=True)
    m1, m3 = out[1].events[0].id, out[5].events[0].id
    steps = [FIX_1["steps"][0], {"cause": "BBBBBB", "action": "9DSIQJDIJ, torque 45 Nm"}]
    emb.pinned[content(mem, "fix", {**FIX_1, "steps": steps})] = emb.axis()  # M1 v3, re-embedded: WO_200 is 0.97 to it
    out["6a"] = lead.approve(m1, fields={"steps": steps})
    out["6b"] = lead.approve(m3)
    out[7] = scope(mem, "import-bot", "import-12-01").add(FIX_1B, type="fix", entities=abc("ABC123"),
                                                         evidence=wo("WO_200"))
    return out


def test_scenario_1_importing_work_orders(sim, emb):
    out = scenario_1(sim, emb)
    ev = {k: out[k].events for k in (1, 2, 3, 5, 7)}
    assert [(e.event, e.status, e.version) for e in ev[1]] == [("PENDING", "candidate", 1)]
    m1 = ev[1][0].id
    assert [(e.id, e.event, e.status, e.version) for e in ev[2]] == [(m1, "MERGE", "candidate", 2)]
    assert [(e.event, e.status) for e in ev[3]] == [("PENDING", "candidate")] and ev[3][0].id != m1
    assert [(e.event, e.status) for e in ev[5]] == [("PENDING", "candidate")]
    assert (out["6a"].id, out["6a"].version, out["6a"].status) == (m1, 3, "active")
    assert (out["6b"].version, out["6b"].status) == (1, "active")
    assert [(e.event, e.status) for e in ev[7]] == [("PENDING", "candidate")] and ev[7][0].id not in (m1,
                                                                                                     ev[3][0].id)
    lead = scope(sim, "lead-03", "check", lead=True)
    stored = lead.get(m1)  # M1 as stored after step 6 (PRD)
    assert stored.content == "XXX -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ, torque 45 Nm"
    assert stored.payload == {"symptom": "XXX", "outcome": "solved", "steps": [
        {"cause": "DSQPODPO", "action": "IODSQOIDIQ"}, {"cause": "BBBBBB", "action": "9DSIQJDIJ, torque 45 Nm"}]}
    assert machines(stored) == ["ABC123", "ABC124"]
    assert evidence_ids(stored) == ["WO_123", "WO_124", "WO_130"]
    # the PRD's JSON shows run_id import-11-14; approve(fields=) writes the reviewer's run (F6 AD-026): a deviation
    assert (stored.run_id, stored.created_by, stored.scope, stored.type) == ("review", "reviewer:lead-03",
                                                                             "workspace", "fix")
    assert [(h.version, h.status) for h in lead.history(m1)] == [(1, "archived"), (2, "archived"), (3, "active")]
    assert len(lead.get_all(status=None)) == 4  # M1-M4; the step-4 work order wrote nothing


# --- Scenario 2: a technician chat about pump P-101 ---------------------------------------------------------


def scenario_2(mem, emb):
    emb.pinned[content(mem, "fix", FIX_5)] = emb.axis()
    emb.pinned[content(mem, "fix", FIX_7)] = emb.at(0.94)
    emb.pinned[content(mem, "machine_fact", {"key": "model", "value": "Grundfos CR-32"})] = emb.at(0.48)
    emb.pinned[content(mem, "machine_fact", {"key": "seal", "value": "Flowserve"})] = emb.at(0.41)
    msgs = messages(chat(CHAT_2))
    candidates = [
        {"type": "fix", "fields": FIX_5,                                                              # C1
         "quotes": [quote(msgs, 2, "Laser alignment shows a 0.3 mm offset on the coupling"),
                    quote(msgs, 4, "realigned to 0.04 mm, base bolts at 80 Nm. Vibration down to 2.1 mm/s, solved")]},
        {"type": "fix", "fields": {"symptom": "bearing wear", "steps": [{"cause": "bearing wear",       # C2
                                                                         "action": "check lubrication"}],
                                   "outcome": "not tested"},
         "quotes": [quote(msgs, 1, "Could be bearing wear or misalignment")]},
        {"type": "machine_fact", "fields": {"key": "model", "value": "Grundfos CR-32"},               # C3
         "entities": [{"type": "model", "id": "grundfos-cr-32"}],
         "quotes": [quote(msgs, 4, "P-101 is a Grundfos CR-32")]},
        {"type": "machine_fact", "fields": {"key": "seal", "value": "Flowserve"},                     # C4
         "quotes": [quote(msgs, 4, "with a Flowserve seal")]},
        {"type": "profile", "fields": {"key": "shift", "content": "night"},                           # C5
         "quotes": [quote(msgs, 0, "I'm on night shift")]},
        {"type": "profile", "fields": {"key": "expertise", "content": "pumps, line 2"},               # C6
         "quotes": [quote(msgs, 0, "I cover the pumps on line 2")]},
        {"type": "fix", "fields": FIX_7,                                                              # C7
         "quotes": [quote(msgs, 2, "same thing P-102 had last month")]},
        {"type": "machine_fact", "fields": {"key": "vibration", "value": "2.1 mm/s"},                 # C8
         "quotes": [quote(msgs, 4, "Vibration down to 2.1 mm/s")]},
    ]
    mem.llm.queue.append(Extraction.model_validate({"candidates": candidates}))
    tech = scope(mem, "tech-42", "ticket-881")
    return tech.add(chat(CHAT_2), infer=True, entities=[P101])


def test_scenario_2_technician_chat(sim, emb):
    res = scenario_2(sim, emb)
    assert sim.llm.invokes == 1  # one extract call
    got = [(e.event, e.type, e.status) for e in res.events]
    assert got == [("PENDING", "fix", "candidate"),            # C1 -> M5
                   ("PENDING", "machine_fact", "candidate"),   # C3 -> M6
                   ("PENDING", "machine_fact", "candidate"),   # C4 -> M7
                   ("ADD", "profile", "active"),               # C5 -> M8
                   ("ADD", "profile", "active"),               # C6 -> M9
                   ("MERGE", "fix", "candidate")]              # C7 -> M5 v2
    m5 = res.events[0].id
    assert res.events[5].id == m5 and res.events[5].version == 2
    assert [d.reason.split(":")[0] for d in res.dropped] == ["require", "unknown_key"]  # C2, C8
    lead = scope(sim, "lead-03", "check", lead=True)
    queued = {r.id: r for r in lead.queue()}
    assert set(queued) == {m5, res.events[1].id, res.events[2].id}
    m6 = queued[res.events[1].id]
    assert sorted((e["type"], e["id"]) for e in m6.entities) == [("machine", "P-101"), ("model", "GRUNDFOS-CR-32")]
    assert machines(queued[m5]) == ["P-101"]
    assert len(sim.scope(workspace_id="plant-a", user_id="tech-42", run_id="x").get_all(types=["profile"])) == 2


# --- Scenario 3: a week later -------------------------------------------------------------------------------


def test_scenario_3_a_week_later(sim, emb):
    scenario_1(sim, emb)
    s2 = scenario_2(sim, emb)
    m5, m6, m7, m8, m9 = (e.id for e in s2.events[:5])
    lead = scope(sim, "lead-03", "review", lead=True)
    for mid in (m5, m6, m7):                                                               # 1
        assert lead.approve(mid).status == "active"
    assert lead.get(m5).version == 2

    chat_17 = [("user", "P-101 vibrates, the coupling was offset again, realigned it, solved."),
               ("assistant", "Noted."),
               ("user", "Did the same realignment on P-102, solved too. I mostly work on compressors.")]
    fix_17 = {"symptom": "P-101 vibrates", "steps": [{"cause": "coupling offset", "action": "realigned"}],
              "outcome": "solved"}
    fix_102 = {"symptom": "P-102 vibrates", "steps": [{"cause": "coupling offset", "action": "realigned"}],
               "outcome": "solved"}
    emb.pinned[content(sim, "fix", fix_17)] = emb.at(0.95)
    msgs = messages(chat(chat_17))
    sim.llm.queue.append(Extraction.model_validate({"candidates": [
        {"type": "fix", "fields": fix_17, "quotes": [quote(msgs, 0, "realigned it, solved")]},                    # 3
        {"type": "fix", "fields": fix_102, "entities": [{"type": "machine", "id": "P-102"}],                     # 4
         "quotes": [quote(msgs, 2, "Did the same realignment on P-102, solved too")]},
        {"type": "profile", "fields": {"key": "expertise", "content": "compressors"},                           # 5
         "quotes": [quote(msgs, 2, "I mostly work on compressors")]},
    ]}))
    tech17 = scope(sim, "tech-17", "ticket-902")
    r = tech17.add(chat(chat_17), infer=True, entities=[P101])
    assert [(e.id == m5, e.event, e.status) for e in r.events] == [(True, "MERGE", "active"),
                                                                    (False, "PENDING", "candidate"),
                                                                    (False, "ADD", "active")]
    m11, m12 = r.events[1].id, r.events[2].id
    merged = lead.get(m5)
    assert merged.version == 3 and merged.content == content(sim, "fix", FIX_5)  # content unchanged, no new review
    assert any(e.get("id") == msgs[0].id for e in merged.evidence)                # evidence gains ticket-902
    assert machines(lead.get_all(status="candidate", types=["fix"])[0]) == ["P-102"]

    tech42 = scope(sim, "tech-42", "app-ui")
    up = tech42.update(m9, {"content": "pumps line 2, laser alignment certified"})               # 6
    assert [(e.event, e.status, e.version) for e in up.events] == [("UPDATE", "active", 2)]
    assert tech42.get(m9).created_by == "user:tech-42"

    chat_910 = [("user", "I moved to day shift. I handle pumps.")]
    msgs = messages(chat(chat_910))
    sim.llm.queue.append(Extraction.model_validate({"candidates": [
        {"type": "profile", "fields": {"key": "shift", "content": "day"}, "quotes": [quote(msgs, 0, "I moved to day shift")]},
        {"type": "profile", "fields": {"key": "expertise", "content": "pumps"}, "quotes": [quote(msgs, 0, "I handle pumps")]},
    ]}))
    # the S2 profile rows carry P-101 (entities= fills it, AD-024), so ticket-910 names the same machine; without it
    # see test_gap_profile_without_machine
    r = scope(sim, "tech-42", "ticket-910").add(chat(chat_910), infer=True, entities=[P101])  # 7, 8
    assert [(e.id, e.event, e.status) for e in r.events] == [(m8, "UPDATE", "active"), (m9, "CONFLICT", "candidate")]
    assert [(h.version, h.status) for h in tech42.history(m8)] == [(1, "archived"), (2, "active")]
    assert tech42.get(m9).content == "pumps line 2, laser alignment certified"           # v2 kept

    assert scope(sim, "tech-17", "hr-offboarding").delete_all() == 1                      # 9
    with pytest.raises(NotFound):
        lead.get(m12)
    assert lead.history(m11)[-1].status == "candidate" and lead.get(m5).version == 3     # workspace rows stay

    question = "P-101 vibrates again, what fixed it last time?"
    emb.pinned[question] = emb.axis()  # M5's content sits on the axis; M6 at 0.48 and M7 at 0.41 to it (PRD)
    hits = scope(sim, "tech-55", "ticket-930").search(question, filters={"entities": [P101]}, widen=True, top_k=5)
    assert [(h.id, h.tier) for h in hits] == [(m5, "subject"), (m6, "subject"), (m7, "subject")]
    assert [round(h.similarity, 2) for h in hits[1:]] == [0.48, 0.41]
    assert not {m8, m9, m11} & {h.id for h in hits}  # another user's profile, a candidate on P-102


def test_gap_profile_without_machine(sim, emb):
    """Open gap (flagged for a decision): `entities=` on the S2 chat also tags the user's profile with P-101, so a
    later profile change in a chat with no machine is compared with nothing and becomes a second `shift` memory."""
    s2 = scenario_2(sim, emb)
    m8 = s2.events[3].id
    tech42 = scope(sim, "tech-42", "ticket-910")
    assert machines(tech42.get(m8)) == ["P-101"]
    msgs = messages(chat([("user", "I moved to day shift.")]))
    sim.llm.queue.append(Extraction.model_validate({"candidates": [
        {"type": "profile", "fields": {"key": "shift", "content": "day"}, "quotes": [quote(msgs, 0, "I moved to day shift")]}]}))
    r = tech42.add(chat([("user", "I moved to day shift.")]), infer=True)
    assert [(e.event, e.status) for e in r.events] == [("ADD", "active")] and r.events[0].id != m8
    assert sorted(x.content for x in tech42.get_all(types=["profile"]) if x.payload["key"] == "shift") == ["day", "night"]
