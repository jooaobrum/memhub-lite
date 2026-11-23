"""F3 rules with no database: tokens, keyword rank, fusion, min_similarity, the filter grammar, stopwords
(checks C4-C7, C22, C23, C39, C40)."""
from __future__ import annotations

import pytest

from memhub_lite import ValidationError
from memhub_lite.filters import Declared, parse
from memhub_lite.search import fuse, keep, keyword_rank, query_keywords, tokens

DECL = Declared(types=("fix", "machine_fact", "profile"), areas=("compressors", "pumps"),
                entities=("machine", "model", "part"))


def row(mid, content="", similarity=0.5):
    return {"memory_id": mid, "content": content, "similarity": similarity}


# --- C4 -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("query,content,hit", [
    ("E4", "fault E47", False),
    ("p-101", "Pump P-101 trips", True),
    ("PRÉFÈRE", "il prefere", True),
    ("wo_123", "see WO_123", True),
    ("101", "Pump P-101", False),
    ("e47", "trips with fault (E47) after", True),
])
def test_whole_token_match(query, content, hit):
    kw = query_keywords(query)
    assert bool(set(kw) & set(tokens(content))) is hit


# --- C5 -------------------------------------------------------------------------------------------------------


def test_fusion_order():
    # a: 1st in the vector leg only; b: 2nd in both legs -> 2/62 > 1/61
    vector = [row("a", similarity=0.9), row("b", similarity=0.8)]
    keyword = [row("c", similarity=0.1), row("b", similarity=0.8)]
    fused = fuse(vector, keyword)
    assert [r["memory_id"] for r in fused][:2] == ["b", "a"]
    assert fused[0]["matched_by"] == "both" and fused[1]["matched_by"] == "vector"
    assert fused[0]["_score"] == pytest.approx(2 / 62)
    # ties go to the higher similarity
    tie = fuse([row("x", similarity=0.2)], [row("y", similarity=0.7)])
    assert [r["memory_id"] for r in tie] == ["y", "x"]
    assert len(keep(fuse([row(str(i), similarity=0.9) for i in range(8)], []), 0.0, 3)) == 3


# --- C6 -------------------------------------------------------------------------------------------------------


def test_max_df():
    rows = [row("1", "pump seal"), row("2", "pump seal"), row("3", "pump"), row("4", "valve")]
    # F3: under MAX_DF_ROWS searchable rows max_df is not applied: a small set keeps every keyword
    assert sorted(r["memory_id"] for r in keyword_rank(rows, ["pump"], searchable=4, limit=10)) == ["1", "2", "3"]
    many = rows + [row(str(i), "pump") for i in range(5, 13)] + [row(str(i), "valve") for i in range(13, 21)]
    assert keyword_rank(many, ["pump"], searchable=20, limit=20) == []  # 11 of 20 > 0.5: ignored
    got = keyword_rank(many, ["seal"], searchable=20, limit=20)  # 2 of 20: kept
    assert sorted(r["memory_id"] for r in got) == ["1", "2"]


# --- C7 -------------------------------------------------------------------------------------------------------


def test_min_similarity_vector_only():
    rows = [{**row("v02", similarity=0.2), "matched_by": "vector"},
            {**row("k02", similarity=0.2), "matched_by": "keyword"},
            {**row("b02", similarity=0.2), "matched_by": "both"},
            {**row("v03", similarity=0.3), "matched_by": "vector"}]
    assert [r["memory_id"] for r in keep(rows, 0.3, 10)] == ["k02", "b02", "v03"]


# --- C22 ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("filters,named", [
    ({"valid_until": {"gte": "2026-10-01"}}, "valid_until"),
    ({"entities": {"type": "machine"}}, "id"),
    ({"observed_at": {"gt": "2026-10-01"}}, "gt"),
    ({"observed_at": {"gte": "yesterday"}}, "observed_at"),
    ({"OR": []}, "OR"),
    ({"NOT": [{}]}, "NOT"),
    ({"content": "seal"}, "content"),
    ({"entities": {"type": "machine", "id": {"suffix": "1"}}}, "suffix"),
    ("{not json", "JSON"),
    ([{"types": ["fix"]}], "dict"),
])
def test_malformed_filters(filters, named):
    with pytest.raises(ValidationError) as err:
        parse(filters, DECL)
    assert named in str(err.value)


# --- C23 ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("filters,named,listed", [
    ({"types": ["fixes"]}, "fixes", "fix, machine_fact, profile"),
    ({"areas": "pump"}, "pump", "compressors, pumps"),
    ({"entity_type": "line"}, "line", "machine, model, part"),
    ({"entities": {"type": "line", "id": "L2"}}, "line", "machine, model, part"),
])
def test_undeclared_names(filters, named, listed):
    with pytest.raises(ValidationError) as err:
        parse(filters, DECL)
    assert repr(named) in str(err.value) and listed in str(err.value)


def test_undeclared_names_types_parameter():
    with pytest.raises(ValidationError) as err:
        parse(None, DECL, types=["fixes"])
    assert "fix, machine_fact, profile" in str(err.value)


# --- C39, C40 -------------------------------------------------------------------------------------------------


def test_builtin_stopwords():
    assert query_keywords("the seal of la pompe e47") == ["seal", "pompe", "e47"]
    assert query_keywords("não") == ["nao"]  # no Portuguese list: it stays a keyword
    assert query_keywords("a b e47") == ["e47"]  # one-character tokens dropped


def test_project_stopwords():
    assert query_keywords("pump E47", ["Pump"]) == ["e47"]
