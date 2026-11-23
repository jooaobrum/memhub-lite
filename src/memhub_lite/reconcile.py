"""What a write means next to what is stored (F4): a new memory, a MERGE, an UPDATE or a CONFLICT. Decision only;
`Memory` writes it.

Two memories are compared only when they are about the same isolated subjects (`entities: {machine: isolate}`), or
about overlapping subjects within one `run_id` (AD-016). A keyed type has one slot per (owner, key, subjects): a new
value updates it, unless a person set it (AD-019). Otherwise the same text or a similarity at or above `duplicate`
merges, and a similarity inside `judge_band` asks the judge once (AD-022). A new value observed before the value in
force is `stale`: it never replaces a later one (F1: backfills and replays arrive out of order).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

Row = dict[str, Any]
PEOPLE = ("user:", "reviewer:")  # `created_by` of a version a person wrote (AD-020)


class Verdict(BaseModel):
    verdict: Literal["same", "updates", "unrelated"]


@dataclass
class New:
    """The write being reconciled."""

    type: str
    content: str
    payload: dict[str, Any]
    entities: list[dict[str, Any]]
    run_id: str
    keyed: bool = False
    observed_at: datetime | None = None  # when it was said; None = now


@dataclass
class Decision:
    action: Literal["add", "merge", "update", "conflict", "stale"]
    target: Row | None = None
    entities: list[dict[str, Any]] = field(default_factory=list)  # what the written version carries
    judged: bool = False


def subjects(entities: list[dict[str, Any]], isolated: list[str]) -> frozenset[tuple[str, str]]:
    return frozenset((e["type"], e["id"]) for e in entities if e.get("type") in isolated)


def comparable(new: New, row: Row, isolated: list[str]) -> bool:
    """Same isolated subjects, or overlapping ones written in the same run (L9)."""
    mine, theirs = subjects(new.entities, isolated), subjects(row["entities"], isolated)
    return mine == theirs or (bool(mine & theirs) and row["run_id"] == new.run_id)


def same_text(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def by_person(row: Row) -> bool:
    """An active version a person wrote: a new value raises CONFLICT. A pending candidate is amended (L17)."""
    return row.get("status") == "active" and str(row.get("created_by") or "").startswith(PEOPLE)


def union(base: list[dict[str, Any]], more: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`base` plus the entities of `more` it does not name (same type and id)."""
    have = {(e["type"], e["id"]) for e in base}
    return [*base, *(e for e in more if (e["type"], e["id"]) not in have)]


def older(new: New, row: Row) -> bool:
    """The new statement was observed before the stored version: it cannot replace it (F1)."""
    return new.observed_at is not None and row.get("observed_at") is not None and new.observed_at < row["observed_at"]


def decide(new: New, peers: list[Row], *, isolated: list[str], duplicate: float, judge_band: tuple[float, float],
           judge: Any = None) -> Decision:
    """`peers`: the newest version of each memory of the same workspace, type, scope and owner, nearest first."""
    rows = [r for r in peers if comparable(new, r, isolated)]
    if new.keyed:
        slot = next((r for r in rows if r["payload"].get("key") == new.payload.get("key")
                     and subjects(r["entities"], isolated) == subjects(new.entities, isolated)), None)
        if slot is None:
            return Decision("add", entities=new.entities)
        if same_text(slot["content"], new.content):
            return Decision("merge", slot, union(slot["entities"], new.entities))
        if older(new, slot):
            return Decision("stale", slot)
        if by_person(slot):
            return Decision("conflict", slot, new.entities)
        return Decision("update", slot, union(slot["entities"], new.entities))
    for row in rows:
        if same_text(row["content"], new.content):
            return Decision("merge", row, union(row["entities"], new.entities))
    if rows and rows[0]["similarity"] >= duplicate:
        return Decision("merge", rows[0], union(rows[0]["entities"], new.entities))
    if rows and rows[0]["similarity"] >= judge_band[0] and judge is not None:
        verdict = ask(judge, rows[0], new)
        if verdict == "same":
            return Decision("merge", rows[0], union(rows[0]["entities"], new.entities), judged=True)
        if verdict == "updates":
            if older(new, rows[0]):
                return Decision("stale", rows[0], judged=True)
            if by_person(rows[0]):
                return Decision("conflict", rows[0], new.entities, judged=True)
            return Decision("update", rows[0], union(rows[0]["entities"], new.entities), judged=True)
        return Decision("add", entities=new.entities, judged=True)
    return Decision("add", entities=new.entities)


def ask(judge: Any, row: Row, new: New) -> str | None:
    """One structured judge call; None when the answer cannot be read (a new memory is written, AD-022)."""
    prompt = ("Two memory statements of the same type about the same subjects. Answer `same` if they say the same "
              "thing, `updates` if the new one replaces the stored one as a later state of the same thing, "
              f"`unrelated` otherwise.\nStored: {row['content']}\nNew: {new.content}")
    try:
        from memhub_lite.extract import structured
        out = structured(judge, Verdict).invoke([("human", prompt)])
        return (out if isinstance(out, Verdict) else Verdict.model_validate(out)).verdict
    except Exception:  # noqa: BLE001 - an unreadable or failed verdict never merges or overwrites
        return None


def merge_evidence(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`old` plus the entries of `new` it does not hold (same `kind` and `id`)."""
    have = {(e.get("kind"), e.get("id")) for e in old}
    out = list(old)
    for e in new:
        if (e.get("kind"), e.get("id")) not in have:
            have.add((e.get("kind"), e.get("id")))
            out.append(e)
    return out
