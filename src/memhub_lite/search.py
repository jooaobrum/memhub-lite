"""Hybrid search: a keyword leg next to the vector leg, fused by reciprocal rank (F3), and subject tiers (F4).

Fixed constants (F3 door 4, lean cut #8): weights 1.0 / 1.0, RRF K = 60, keyword max_df 0.5, legs of
`max(4 * top_k, 20)` rows, keywords of at least 2 characters.
"""
from __future__ import annotations

import math
import re
import unicodedata
from functools import lru_cache
from importlib.resources import files
from typing import Any

from memhub_lite.filters import AllOf, AnyOf, EntityIs, EntityTypeIn, Node, NotOf, Parsed, all_of

Row = dict[str, Any]
RRF_K = 60
WEIGHTS = (1.0, 1.0)  # vector, keyword
MAX_DF = 0.5
LANGUAGES = ("en", "fr", "it")
_TOKEN = re.compile(r"[^\W_]+(?:[-_/.][^\W_]+)*")  # letters and digits, joined inside a token by - _ / .


def leg_limit(top_k: int) -> int:
    return max(4 * top_k, 20)


def fold(text: str) -> str:
    """Case and accents folded: `PRÉFÈRE` -> `prefere`."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


def tokens(text: str) -> list[str]:
    """Folded tokens: split on whitespace, apostrophes and punctuation, except `-`, `_`, `/`, `.` between two letters
    or digits (`P-101`, `WO_123` stay whole; `(E47)` is `e47`)."""
    return _TOKEN.findall(fold(text))


@lru_cache(maxsize=1)
def builtin_stopwords() -> frozenset[str]:
    words: set[str] = set()
    for lang in LANGUAGES:
        text = files("memhub_lite.stopwords").joinpath(f"{lang}.txt").read_text(encoding="utf-8")
        words.update(fold(w.strip()) for w in text.splitlines() if w.strip())
    return frozenset(words)


def query_keywords(query: str, stopwords: list[str] | tuple[str, ...] = ()) -> list[str]:
    """The query's keywords, in order, once each: tokens of 2+ characters, minus the built-in and project stopwords."""
    drop = builtin_stopwords() | {fold(w.strip()) for w in stopwords}
    return list(dict.fromkeys(t for t in tokens(query) if len(t) >= 2 and t not in drop))


def keyword_rank(rows: list[Row], keywords: list[str], *, searchable: int, limit: int,
                 max_df: float = MAX_DF) -> list[Row]:
    """Keyword hits, best first. `rows` hold a keyword as a substring; a hit holds it as a whole token. A keyword held
    by more than `MAX_DF` of the `searchable` rows is ignored. A row scores the sum of
    `ln(1 + (N - df + 0.5) / (df + 0.5))` over the kept keywords it holds; ties go to the higher similarity."""
    if searchable <= 0 or not keywords:
        return []
    held = [(row, set(tokens(row["content"])) & set(keywords)) for row in rows]
    df = {kw: sum(1 for _, found in held if kw in found) for kw in keywords}
    idf = {kw: math.log(1 + (searchable - df[kw] + 0.5) / (df[kw] + 0.5))
           for kw in keywords if df[kw] / searchable <= max_df}
    scored = [(sum(idf.get(kw, 0.0) for kw in found), row) for row, found in held]
    scored = [(s, row) for s, row in scored if s > 0]
    scored.sort(key=lambda sr: (-sr[0], -_sim(sr[1])))
    return [row for _, row in scored[:limit]]


def fuse(vector_rows: list[Row], keyword_rows: list[Row]) -> list[Row]:
    """`1.0/(60 + rank_v) + 1.0/(60 + rank_k)` (a missing leg adds 0), ties by higher similarity. Each row says which
    leg found it in `matched_by`."""
    out: dict[Any, Row] = {}
    for rank, row in enumerate(vector_rows, start=1):
        out[row["memory_id"]] = {**row, "matched_by": "vector", "_score": WEIGHTS[0] / (RRF_K + rank)}
    for rank, row in enumerate(keyword_rows, start=1):
        score = WEIGHTS[1] / (RRF_K + rank)
        if (hit := out.get(row["memory_id"])) is not None:
            hit["matched_by"], hit["_score"] = "both", hit["_score"] + score
        else:
            out[row["memory_id"]] = {**row, "matched_by": "keyword", "_score": score}
    return sorted(out.values(), key=lambda r: (-r["_score"], -_sim(r)))


def _sim(row: Row) -> float:
    """A row's similarity for tie-breaks; None (no embedder, or a row stored without a vector) sorts last."""
    return row["similarity"] if row["similarity"] is not None else -1.0


def keep(rows: list[Row], min_similarity: float, top_k: int) -> list[Row]:
    """Vector-only hits below `min_similarity` are left out; keyword and both hits stay (AD-013)."""
    return [r for r in rows if r["matched_by"] != "vector" or r["similarity"] >= min_similarity][:top_k]


def run(store: Any, *, workspace_id: str, user_id: str, vector: list[float] | None, query: str, flt: Node | None,
        top_k: int, hybrid: bool, stopwords: list[str], min_similarity: float) -> list[Row]:
    """One hybrid search under one WHERE (visibility AND `flt`). `vector=None` (no embedder): the keyword leg only."""
    limit = leg_limit(top_k)
    # The vector leg finds a row only at or above min_similarity; a keyword hit is kept whatever its similarity (AD-013)
    vector_rows = [] if vector is None else [r for r in store.vector_leg(workspace_id, user_id, flt, vector, limit)
                                             if r["similarity"] >= min_similarity]
    keyword_rows: list[Row] = []
    keywords = query_keywords(query, stopwords) if hybrid or vector is None else []
    if keywords:
        candidates, searchable = store.keyword_leg(workspace_id, user_id, flt, vector, keywords)
        # keyword-only (no embedder): no vector leg makes up for a common keyword, so every keyword is kept (F15)
        keyword_rows = keyword_rank(candidates, keywords, searchable=searchable, limit=limit,
                                    max_df=MAX_DF if vector is not None else 1.0)
    return keep(fuse(vector_rows, keyword_rows), min_similarity, top_k)


# --- subject tiers (F4, AD-021) ---------------------------------------------------------------------------------


def tiers(store: Any, parsed: Parsed, isolated: list[str], *, workspace_id: str, user_id: str,
          **search: Any) -> list[Row]:
    """`widen=True`: the subject's memories, then the other isolated subjects its memories carry (its model), then
    memories with no isolated subject; each tier its own top_k, a memory kept in the first tier it matches."""
    subject = parsed.items[0] if len(parsed.items) == 1 else _any(parsed.items)
    broader = [EntityIs(t, "in", (i,)) for t, i in store.co_subjects(workspace_id, user_id, subject, isolated)]
    general = _no_isolated(isolated)
    plan: list[tuple[str, Node | None]] = [("subject", subject)]
    if broader:
        plan.append(("broader", AllOf((_any(broader), _not(subject)))))
    if general is not None:
        plan.append(("general", general))
    out: list[Row] = []
    seen: set[Any] = set()
    for tier, node in plan:
        for row in run(store, workspace_id=workspace_id, user_id=user_id, flt=all_of(node, parsed.rest), **search):
            if row["memory_id"] not in seen:
                seen.add(row["memory_id"])
                out.append({**row, "tier": tier})
    return out[:search["top_k"]]


def _any(items: list[EntityIs]) -> Node:
    return items[0] if len(items) == 1 else AnyOf(tuple(items))


def _not(node: Node) -> Node:
    return NotOf(node)


def _no_isolated(isolated: list[str]) -> Node | None:
    return NotOf(EntityTypeIn(tuple(isolated))) if isolated else None
