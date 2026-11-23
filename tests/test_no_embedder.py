"""F15 keyword-only memory: `Memory(db=, llm=)` with no embedder (checks C1-C9 of `.specs/features/keyword-only`).

Nothing is embedded: rows store a NULL vector, search runs the keyword leg only, and duplicates, keyed slots and
rejected repeats are matched by text. The deepagents backend works unchanged (its `grep` is a text match over pages).
Adding an embedder later finds the old rows by keyword and skips them in the vector leg."""
from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from seed import PLANT

from memhub_lite import Memory, ValidationError

PAGES = Path(__file__).parent / "fixtures" / "write.md"
EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "maintenance"
IDS = {"workspace_id": "plant-a", "user_id": "tech-42", "run_id": "ticket-881"}
P101 = {"type": "machine", "id": "P-101"}


@pytest.fixture
def kw(pool, llm, cfg):
    """A keyword-only Memory: no `embedder` argument at all."""
    return Memory(db=pool, llm=llm, config={**cfg, "memory": str(PLANT)})


@pytest.fixture
def k(kw):
    return kw.scope(**IDS)


def vectors(mem) -> list:
    with mem.store.tx() as cur:
        cur.execute(f"SELECT embedding::text AS e FROM {mem.settings.table_prefix}_memory")
        return [r["e"] for r in cur.fetchall()]


def fix(symptom: str, action: str) -> dict:
    return {"symptom": symptom, "steps": [{"cause": "c", "action": action}], "outcome": "solved"}


def test_no_embedder_stores_null_vectors(kw, k):
    assert kw.embedder is None
    mid = k.add("P-101 trips on E47 at start").events[0].id
    lead = kw.scope(**{**IDS, "user_id": "lead-03"}, roles=["approver"])
    fid = lead.propose("fix", fix("E47", "replace K1"), entities=[P101]).events[0].id
    lead.approve(fid, fields={"steps": [{"cause": "c", "action": "replace K1 and the coil"}]})
    k.update(mid, "P-101 trips on E47 when cold")
    assert vectors(kw) and set(vectors(kw)) == {None}
    assert k.get(mid).content == "P-101 trips on E47 when cold"


def test_keyword_search(kw, k):
    a = k.add("P-101 trips on E47 at start").events[0].id
    k.add("P-102 bearing runs hot")
    hits = k.search("E47 again?")
    assert [(h.id, h.matched_by, h.similarity) for h in hits] == [(a, "keyword", None)]
    assert k.search("the and of") == []  # only stopwords: nothing to match
    hits = k.search("E47", hybrid=True)
    assert [h.id for h in hits] == [a]


def test_common_keyword_kept_without_vectors(kw, k):
    """Every P-101 row holds E47: with vectors the keyword would be dropped as too common (MAX_DF); keyword-only
    search keeps it, so a filter that narrows to those rows still finds them."""
    rows = [k.add(f"P-101 E47 {word}", entities=[P101]).events[0].id for word in ("at start", "when cold")]
    hits = k.search("E47", filters={"entities": [P101]})
    assert sorted(h.id for h in hits) == sorted(rows)


def test_config_hybrid_false_still_keyword(pool, llm, cfg):
    """`search.hybrid: false` in config with no embedder: the keyword leg is the only one there is, so it runs."""
    mem = Memory(db=pool, llm=llm, config={**cfg, "memory": str(PLANT), "search": {"hybrid": False}})
    m = mem.scope(**IDS)
    a = m.add("P-101 trips on E47").events[0].id
    assert [h.id for h in m.search("E47")] == [a]


def test_hybrid_false_needs_an_embedder(kw, k, pool):
    k.add("P-101 trips on E47")
    pool.checkouts = 0
    with pytest.raises(ValidationError, match="hybrid=False searches by vector only, and this Memory has no embedder"):
        k.search("E47", hybrid=False)
    assert pool.checkouts == 0


def test_widened_keyword_search(kw, k):
    model = {"type": "model", "id": "CR-32"}
    on_machine = k.add({"key": "model", "value": "CR-32 E47 series"}, type="machine_fact",
                       entities=[P101, model]).events[0].id
    general = k.add("E47 resets need a lockout").events[0].id
    lead = kw.scope(**{**IDS, "user_id": "lead-03"}, roles=["approver"])
    lead.approve(on_machine)
    hits = k.search("E47", filters={"entities": [P101]}, widen=True)
    assert [(h.id, h.tier) for h in hits] == [(on_machine, "subject"), (general, "general")]


def test_same_text_merges_similar_text_does_not(kw, k):
    a = k.add("P-101 trips on E47").events
    b = k.add("  p-101 TRIPS on e47 ").events
    c = k.add("P-101 trips on E47 every morning").events
    assert [e.event for e in a + b + c] == ["ADD", "MERGE", "ADD"]
    assert b[0].id == a[0].id != c[0].id


def test_keyed_slot_without_vectors(kw):
    me = kw.scope(**IDS)
    first = me.add({"key": "shift", "content": "night"}, type="profile").events[0]
    second = me.add({"key": "shift", "content": "day"}, type="profile").events[0]
    assert (first.event, second.event, second.id) == ("ADD", "UPDATE", first.id)


def test_rejected_repeat_by_text(kw):
    lead = kw.scope(**{**IDS, "user_id": "lead-03"}, roles=["approver"])
    mid = lead.propose("fix", fix("E47", "replace K1"), entities=[P101]).events[0].id
    lead.reject(mid)
    again = lead.propose("fix", fix("e47", "replace K1"), entities=[P101])
    assert again.events == [] and again.dropped[0].reason.startswith("rejected:")
    other = lead.propose("fix", fix("E47", "replace K2"), entities=[P101])
    assert [e.event for e in other.events] == ["PENDING"]


def test_deepagents_backend_without_embedder(pool, llm, cfg):
    """write_file and grep over the backend on a keyword-only Memory: the line saves, grep finds it, a repeat on
    another machine widens by text."""
    mem = Memory(db=pool, llm=llm, config={**cfg, "memory": str(PAGES)})
    spec = importlib.util.spec_from_file_location("kw_backend", EXAMPLE / "deepagents_backend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    chat = [{"role": "user", "content": "P-101 coupling offset 0.3 mm"}]
    backend = module.MemhubBackend(mem, workspace_from="plant-a", user_from="tech-42", messages_from=lambda: chat)
    said = {"memory": {"type": "note", "fields": {"content": "coupling offset 0.3 mm"},
                       "quote": "coupling offset 0.3 mm"}}
    llm.queue += [said, said]
    res = backend.write("/team/plant-a/machine/P-101.md", "Coupling offset 0.3 mm\n")
    assert "saved #" in res.path
    res = backend.write("/team/plant-a/machine/P-107.md", "Coupling offset 0.3 mm\n")
    assert "widened #" in res.path and "also P-107" in res.path
    found = backend.grep("offset 0.3")
    assert sorted(m["path"] for m in found.matches) == ["/team/plant-a/machine/P-101.md",
                                                       "/team/plant-a/machine/P-107.md"]
    assert set(vectors(mem)) == {None}


def test_embedder_added_later(pool, llm, emb, cfg, kw, k):
    """Rows stored without a vector stay findable by keyword after an embedder is added, and the vector leg skips
    them instead of failing."""
    old = k.add("P-101 trips on E47").events[0].id
    later = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(PLANT)})
    m = later.scope(**IDS)
    new = m.add("P-102 bearing runs hot").events[0].id
    emb.pinned["bearing hot E47"] = emb._vec("P-102 bearing runs hot")
    hits = {h.id: h for h in m.search("bearing hot E47")}
    assert hits[old].matched_by == "keyword" and hits[old].similarity is None
    assert hits[new].matched_by in ("vector", "both") and hits[new].similarity is not None
    assert m.add("P-101 trips on E47").events[0].event == "MERGE"  # same text still merges into the NULL row
    assert str(uuid.UUID(old)) == old
