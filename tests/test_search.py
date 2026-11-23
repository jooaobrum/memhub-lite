"""F3 search on the real Postgres: hybrid legs, visibility, filters inside the query (checks C1-C22, C40-C42)."""
from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from seed import A42, machine, seed

from memhub_lite import Hit, Memory, ValidationError

E47 = "Pump P-101 trips with fault (E47) after restart"


def ask(m, emb, query, **kw):
    emb.pinned[query] = emb.axis()
    return m.search(query, **kw)


def ids(hits):
    return [h.id for h in hits]


# --- S1 -------------------------------------------------------------------------------------------------------


def test_code_found_by_keyword(plant, pm, emb):
    target = seed(plant, E47, sim=0.05)
    for i in range(10):
        seed(plant, f"unrelated note {i} about lighting", sim=0.1)
    hits = ask(pm, emb, "E47")
    assert hits[0].id == target and hits[0].matched_by == "keyword"


def test_matched_by_vector_and_both(plant, pm, emb):
    vec = seed(plant, "bearing noise on the line", sim=0.9)
    both = seed(plant, "seal leak after E47", sim=0.8)
    hits = {h.id: h.matched_by for h in ask(pm, emb, "E47 seal")}
    assert hits[vec] == "vector" and hits[both] == "both"


def test_hit_shape(plant, pm, emb):
    seed(plant, E47, sim=0.9)
    seed(plant, "filler", sim=-0.9)  # two searchable rows: `e47` in 1 of 2 is kept
    hit = ask(pm, emb, "E47")[0]
    assert isinstance(hit, Hit) and isinstance(hit.similarity, float) and hit.matched_by == "both"
    assert hit.tier is None and "embedding" not in hit.model_dump()
    assert hit.similarity == pytest.approx(0.9, abs=1e-6)


@pytest.mark.parametrize("query,hit", [("E4", False), ("p-101", True), ("101", False), ("wo_123", True)])
def test_keyword_leg_whole_token(plant, pm, emb, query, hit):
    target = seed(plant, "Pump P-101 fault E47, see WO_123", sim=0.0)
    for i in range(3):
        seed(plant, f"filler {i}", sim=0.0)
    assert (target in ids(ask(pm, emb, query))) is hit


def test_keyword_leg_folds_accents(plant, pm, emb):
    target = seed(plant, "il prefere la pompe", sim=0.0)
    seed(plant, "filler", sim=0.0)
    seed(plant, "other", sim=0.0)
    assert ask(pm, emb, "PRÉFÈRE")[0].id == target


def test_max_df_over_searchable_rows(plant, pm, emb):
    pumps = [seed(plant, "pump seal", sim=0.0), seed(plant, "pump seal", sim=0.0), seed(plant, "pump", sim=0.0)]
    seed(plant, "valve", sim=0.0)
    # F3: under MAX_DF_ROWS (20) searchable rows every keyword counts: "pump" (3 of 4) is found
    assert sorted(ids(ask(pm, emb, "pump"))) == sorted(pumps)
    for i in range(9):
        seed(plant, "pump housing", sim=0.0)
    for i in range(7):
        seed(plant, f"valve {i}", sim=0.0)
    assert ask(pm, emb, "pump") == []  # 12 of 20 searchable rows: ignored
    assert sorted(ids(ask(pm, emb, "seal"))) == sorted(pumps[:2])  # 2 of 20: kept
    # rows the caller cannot see do not count: tech-17's pump rows do not push `seal` over the limit
    for _ in range(6):
        seed(plant, "pump seal", sim=0.0, scope="user", user_id="tech-17")
    assert sorted(ids(ask(pm, emb, "seal"))) == sorted(pumps[:2])


def test_min_similarity_keeps_keyword_hits(plant, pm, emb):
    low_vec = seed(plant, "bearing noise", sim=0.2)
    low_kw = seed(plant, "E47 tripped", sim=0.2)
    edge = seed(plant, "coupling offset", sim=0.3)
    seed(plant, "filler a", sim=-0.5)
    seed(plant, "filler b", sim=-0.5)
    got = {h.id: h.matched_by for h in ask(pm, emb, "E47")}
    assert low_vec not in got and got[low_kw] == "keyword" and got[edge] == "vector"


def test_min_similarity_boundary_is_inclusive(pool, llm, emb, cfg, plant, pm):
    """A vector hit whose similarity equals min_similarity exactly is kept. The bar is set to the similarity the
    database measured for the row: float4 vectors make a seeded 0.3 come back as 0.30000001."""
    from seed import PLANT
    edge = seed(plant, "coupling offset", sim=0.3)
    seed(plant, "filler", sim=-0.5)
    measured = next(h.similarity for h in ask(pm, emb, "q") if h.id == edge)
    exact = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(PLANT),
                                                           "search": {"min_similarity": measured}})
    assert edge in ids(ask(exact.scope(**A42), emb, "q"))


def test_search_visibility(plant, pm, emb):
    mine = seed(plant, "E47 own note", sim=0.9, scope="user")
    shared = seed(plant, "E47 shared", sim=0.9)
    hidden = [seed(plant, "E47 candidate", sim=0.95, status="candidate"),
              seed(plant, "E47 archived", sim=0.95, status="archived"),
              seed(plant, "E47 tech-17 private", sim=0.95, scope="user", user_id="tech-17"),
              seed(plant, "E47 other plant", sim=0.95, workspace_id="plant-b")]
    got = ids(ask(pm, emb, "E47", top_k=10))
    assert set(got) == {mine, shared} and not set(hidden) & set(got)


@pytest.mark.parametrize("top_k", [0, -1, "5", True])
def test_top_k_rules(plant, pm, emb, pool, top_k):
    before, calls = pool.checkouts, emb.calls
    with pytest.raises(ValidationError) as err:
        pm.search("E47", top_k=top_k)
    assert "top_k" in str(err.value) and pool.checkouts == before and emb.calls == calls


def test_top_k_one(plant, pm, emb):
    for i in range(3):
        seed(plant, f"E47 note {i}", sim=0.9)
    assert len(ask(pm, emb, "E47", top_k=1)) == 1


@pytest.mark.parametrize("query", ["", "   ", None, 5])
def test_query_rules(plant, pm, emb, pool, query):
    before, calls = pool.checkouts, emb.calls
    with pytest.raises(ValidationError) as err:
        pm.search(query)
    assert "query" in str(err.value) and pool.checkouts == before and emb.calls == calls


@pytest.mark.parametrize("hybrid", [True, False])
def test_one_embedding_per_search(plant, pm, emb, llm, hybrid):
    seed(plant, E47, sim=0.5)
    calls, chats = emb.calls, llm.calls
    pm.search("E47", hybrid=hybrid)
    assert emb.calls == calls + 1 and llm.calls == chats


# --- S2 -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("hybrid", [True, False])
def test_filter_inside_query_fills_top_k(plant, pm, emb, hybrid):
    for i in range(30):
        seed(plant, f"vibration P-102 note {i}", sim=0.9, entities=[machine("P-102")])
    p101 = {seed(plant, f"vibration P-101 note {i}", sim=0.5, entities=[machine("P-101")]) for i in range(3)}
    hits = ask(pm, emb, "vibration", top_k=3, hybrid=hybrid,
               filters={"entities": {"type": "machine", "id": "P-101"}})
    assert set(ids(hits)) == p101


def test_entities_containment(plant, pm, emb):
    both = seed(plant, "fix on two machines", sim=0.9, entities=[machine("ABC123"), machine("ABC124")])
    p101 = seed(plant, "on P-101", sim=0.9, entities=[machine("P-101")])
    p102 = seed(plant, "on P-102", sim=0.9, entities=[machine("P-102")])
    p103 = seed(plant, "on P-103", sim=0.9, entities=[machine("P-103")])
    for one in ("ABC123", "ABC124"):
        assert ids(ask(pm, emb, "fix", filters={"entities": machine(one)})) == [both]
    got = set(ids(ask(pm, emb, "fix", top_k=10, filters={"entities": [machine("P-101"), machine("P-102")]})))
    assert got == {p101, p102} and p103 not in got


@pytest.mark.parametrize("op,arg,hit,miss", [
    ("prefix", "PRD_", ["PRD_1"], ["XPRD_1"]),
    ("contains", "RD_", ["PRD_1", "XPRD_1"], []),
    ("in", ["A", "B"], ["A"], ["C"]),
])
def test_entity_id_operators(plant, pm, emb, op, arg, hit, miss):
    made = {mid: seed(plant, f"row {mid}", sim=0.9, entities=[machine(mid)]) for mid in ["PRD_1", "XPRD_1", "A", "C"]}
    got = set(ids(ask(pm, emb, "row", top_k=10, filters={"entities": {"type": "machine", "id": {op: arg}}})))
    assert {made[h] for h in hit} <= got and not {made[m] for m in miss} & got


def test_entity_type_filter(plant, pm, emb):
    part = seed(plant, "with part", sim=0.9, entities=[{"type": "part", "id": "6205"}])
    model = seed(plant, "with model", sim=0.9, entities=[{"type": "model", "id": "CR-32"}])
    only = seed(plant, "machine only", sim=0.9, entities=[machine("P-101")])
    assert ids(ask(pm, emb, "x", top_k=10, filters={"entity_type": "part"})) == [part]
    got = set(ids(ask(pm, emb, "x", top_k=10, filters={"entity_type": {"in": ["part", "model"]}})))
    assert got == {part, model} and only not in got


def test_types_filter(plant, pm, emb):
    fix = seed(plant, "fix row", sim=0.9, type="fix")
    seed(plant, "fact row", sim=0.9)
    assert ids(ask(pm, emb, "row", top_k=10, types=["fix"])) == [fix]
    assert ids(ask(pm, emb, "row", top_k=10, filters={"types": ["fix"]})) == [fix]
    with pytest.raises(ValidationError):
        pm.search("row", types=["fix"], filters={"types": ["fix"]})


def test_areas_filter(plant, pm, emb):
    pumps = seed(plant, "pump row", sim=0.9, areas=["pumps"])
    comp = seed(plant, "compressor row", sim=0.9, areas=["compressors"])
    assert ids(ask(pm, emb, "row", top_k=10, filters={"areas": "pumps"})) == [pumps]
    assert set(ids(ask(pm, emb, "row", top_k=10, filters={"areas": {"in": ["pumps", "compressors"]}}))) == {pumps,
                                                                                                         comp}


@pytest.mark.parametrize("bound,hit", [
    ({"lte": "2026-10-31"}, True),
    ({"lte": "2026-10-31T12:00:00"}, False),
    ({"gte": "2026-11-01"}, False),
    ({"gte": "2026-10-31T23:30:00+00:00"}, True),
    ({"lte": "2026-10-31T23:30:00"}, True),
])
def test_observed_at_bounds(plant, pm, emb, bound, hit):
    row = seed(plant, "late row", sim=0.9, observed_at=datetime(2026, 10, 31, 23, 30, tzinfo=UTC))
    assert (row in ids(ask(pm, emb, "row", filters={"observed_at": bound}))) is hit


def test_content_contains(plant, pm, emb):
    seal = seed(plant, "Mechanical SEAL leak", sim=0.9)
    seed(plant, "bearing noise", sim=0.9)
    assert ids(ask(pm, emb, "x", top_k=10, filters={"content": {"contains": "seal"}})) == [seal]


def test_combinators(plant, pm, emb):
    on101 = seed(plant, "fact on P-101", sim=0.9, entities=[machine("P-101")])
    on102 = seed(plant, "fact on P-102", sim=0.9, entities=[machine("P-102")])
    bare = seed(plant, "fact with no subject", sim=0.9)
    fix = seed(plant, "a fix", sim=0.9, type="fix")
    pumps = seed(plant, "pump fact", sim=0.9, areas=["pumps"], entities=[machine("P-101")])
    q = lambda f: set(ids(ask(pm, emb, "x", top_k=20, filters=f)))
    assert q({"NOT": {"entities": machine("P-101")}}) == {on102, bare, fix}
    assert q({"OR": [{"types": ["fix"]}, {"areas": "pumps"}]}) == {fix, pumps}
    assert q({"AND": [{"entities": machine("P-101")}, {"areas": "pumps"}]}) == {pumps}
    assert q({"entities": machine("P-101"), "areas": "pumps"}) == {pumps}
    assert on101 in q({"entities": machine("P-101")})


def test_filters_as_json_text(plant, pm, emb):
    for mid in ("P-101", "P-102"):
        seed(plant, f"on {mid}", sim=0.9, entities=[machine(mid)])
    f = {"OR": [{"entities": machine("P-101")}, {"content": {"contains": "P-102"}}]}
    assert set(ids(ask(pm, emb, "x", filters=f))) == set(ids(ask(pm, emb, "x", filters=json.dumps(f))))
    assert len(ids(ask(pm, emb, "x", filters=f))) == 2


# --- S3 -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("filters", [
    {"valid_until": {"gte": "2026-10-01"}}, {"entities": {"type": "machine"}}, {"observed_at": {"gt": "2026-10-01"}},
    {"OR": []}, "{not json", [{"types": ["fix"]}],
])
@pytest.mark.parametrize("call", ["search", "get_all"])
def test_bad_filter_before_sql(plant, pm, emb, pool, filters, call):
    before, calls = pool.checkouts, emb.calls
    with pytest.raises(ValidationError):
        pm.search("x", filters=filters) if call == "search" else pm.get_all(filters=filters)
    assert pool.checkouts == before and emb.calls == calls


# --- S7 -------------------------------------------------------------------------------------------------------


def test_project_stopwords_setting(pool, llm, emb, cfg):
    from seed import PLANT
    mem = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(PLANT),
                                                          "search": {"stopwords": ["Pump"]}})
    m = mem.scope(**A42)
    target = seed(mem, "E47 here", sim=0.0)
    pumps = [seed(mem, f"pump {i}", sim=0.0) for i in range(2)]
    for i in range(3):
        seed(mem, f"filler {i}", sim=0.0)
    got = ids(ask(m, emb, "pump E47"))
    assert got == [target] and not set(pumps) & set(got)


def test_hybrid_per_call(pool, llm, emb, cfg, plant, pm):
    target = seed(plant, E47, sim=0.05)
    for i in range(3):
        seed(plant, f"filler {i}", sim=0.0)
    off = ask(pm, emb, "E47", hybrid=False)
    assert target not in ids(off) and all(h.matched_by == "vector" for h in off)
    assert ask(pm, emb, "E47", hybrid=None)[0].id == target  # follows search.hybrid (true)
    with pytest.raises(ValidationError):
        pm.search("E47", hybrid="yes")
    from seed import PLANT
    nohy = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(PLANT), "search": {"hybrid": False}})
    m2 = nohy.scope(**A42)
    assert target not in ids(ask(m2, emb, "E47"))
    assert ask(m2, emb, "E47", hybrid=True)[0].id == target


def test_hybrid_false_runs_no_keyword_sql(plant, pm, emb, monkeypatch):
    seed(plant, E47, sim=0.5)
    called = []
    monkeypatch.setattr(plant.store, "keyword_leg", lambda *a, **k: called.append(1) or ([], 0))
    ask(pm, emb, "E47", hybrid=False)
    assert called == []
    ask(pm, emb, "E47", hybrid=True)
    assert called == [1]


def test_no_keyword_left(plant, pm, emb):
    seed(plant, "the and of", sim=0.9)
    hits = ask(pm, emb, "the and of")
    assert hits and all(h.matched_by == "vector" for h in hits)
