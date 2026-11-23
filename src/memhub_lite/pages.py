"""Pages (F11): memory read as files, one page per subject, rebuilt from the database on every read (AD-033).

    README.md              every page with its count and last change
    <entity type>/<id>.md  one page per `isolate` subject (machine/P-101.md, model/CR-32.md)
    general.md             memories with no subject

A folder is the team's (`scope="workspace"`) or the caller's own (`scope="user"`). A memory with several subjects
shows on each of their pages under one `#<id>`; its suffixes name the others. Nothing here is stored or written.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from memhub_lite.errors import NotFound
from memhub_lite.schema import subject_id

__all__ = ["Folder", "Page", "PageLine", "build_page", "parse_path"]

AUTO = "auto"  # `reviewed_by` of a row the review rule let in: not a person
README = "README.md"
GENERAL = "general.md"
PAGE_FORMS = "pages are README.md, general.md or <entity type>/<id>.md, for an isolate entity type"
_PATH = re.compile(r"([^/]+)/([^/]+)\.md")

Row = Mapping[str, Any]
Subject = tuple[str, str]  # (entity type, normalised id)

HOW_TO_READ = """## How to read this
- Each line is one memory: `#<id> [provenance] text (date)`. Quoted text is the user's own words; copy it, never paraphrase.
- Provenance: [said] quoted from the user · [reviewed] approved by a person · [inferred] a guess, check before acting · [added] written by the app, with no quote.
- Lines under "Pending review" are not usable yet.
- This file is read-only. To change a line, edit only that line and keep its `#<id>`; the edit becomes a proposal. To add a fact, append a line with no id. A line needs the user's own words in the conversation, or it is kept as a flag for a reviewer.
- Change memory with `edit_file` on the lines you change; `write_file` resends the whole page and is refused when the page changed since you read it.
- A line marked `· also X` is shared: editing it changes it for X too. Removing it here takes only {subject} off it. Lines under "From model" belong to the model page."""


@dataclass(frozen=True)
class Folder:
    """Whose pages: the workspace's (`scope="workspace"`) or the caller's own (`scope="user"`). `user_id` is the
    caller in both: their pending rows are the only pending rows shown."""

    scope: Literal["user", "workspace"]
    workspace_id: str
    user_id: str

    @property
    def label(self) -> str:
        return self.user_id if self.scope == "user" else self.workspace_id


@dataclass
class PageLine:
    """One memory line as shown: `id` is the short hex id on this page, `section` the heading it is under."""

    id: str
    memory_id: str
    tag: str
    text: str
    section: str
    row: dict[str, Any]


@dataclass
class Page:
    path: str
    title: str
    text: str
    stamp: str
    lines: list[PageLine] = field(default_factory=list)


# --- paths and subjects ---------------------------------------------------------------------------------------


def parse_path(path: str, isolated: list[str]) -> Subject | str:
    """README.md, general.md, or the (entity type, normalised id) of a subject page; `NotFound` otherwise."""
    if path in (README, GENERAL):
        return path
    m = _PATH.fullmatch(path)
    if m is None or m.group(1) not in isolated or not subject_id(m.group(2)):
        raise NotFound(f"no page {path!r}: {PAGE_FORMS}")
    return m.group(1), subject_id(m.group(2))


def subjects(row: Row, isolated: list[str]) -> dict[Subject, bool]:
    """The row's subjects (isolate entities), each with whether it is a cause."""
    out: dict[Subject, bool] = {}
    for e in row.get("entities") or []:
        if isinstance(e, dict) and e.get("type") in isolated and isinstance(e.get("id"), str):
            key = (e["type"], subject_id(e["id"]))
            out[key] = out.get(key, False) or e.get("role") == "cause"
    return out


def _path(subject: Subject) -> str:
    return f"{subject[0]}/{subject[1]}.md"


def _links(project: Any, rows: list[Row], isolated: list[str]) -> dict[Subject, Subject]:
    """Door 7: a keyed fact whose key names another isolate entity type links its subjects to that page."""
    out = {}
    for r in rows:
        spec = project.types.get(r["type"])
        key = (r.get("payload") or {}).get("key")
        if spec is None or not spec.keyed or key not in isolated:
            continue
        value = r["payload"].get("value", r["payload"].get("content"))
        if not isinstance(value, str) or not subject_id(value):
            continue
        for s in subjects(r, isolated):
            if s[0] != key:
                out[s] = (key, subject_id(value))
    return out


# --- lines --------------------------------------------------------------------------------------------------------


def _quote(row: Row) -> str | None:
    """The user's own words behind a row: its first quote whose role is the user's (or not recorded, AD-034)."""
    for e in row.get("evidence") or []:
        if isinstance(e, dict) and e.get("quote") and e.get("role") in (None, "user"):
            return str(e["quote"])
    return None


def tag(row: Row) -> str:
    """A person approved it > inferred > the user said it > the app added it (memhub AD-063)."""
    if row.get("reviewed_by") not in (None, "", AUTO):
        return "reviewed"
    if any(isinstance(e, dict) and e.get("assertion") == "inferred" for e in row.get("evidence") or []):
        return "inferred"
    return "said" if _quote(row) else "added"


def _text(row: Row, tg: str) -> str:
    quote = _quote(row) if tg == "said" else None
    return f'"{" ".join(quote.split())}"' if quote else " ".join(str(row["content"]).split())


def _day(value: datetime) -> str:
    return value.astimezone(UTC).date().isoformat()


def short_ids(memory_ids: list[Any]) -> dict[str, str]:
    """Each memory id's shortest hex prefix, at least 8, that no other id on the page shares."""
    hexes = {str(m): uuid.UUID(str(m)).hex for m in memory_ids}
    out = {}
    for key, h in hexes.items():
        n = 8
        while n < 32 and any(o != h and o[:n] == h[:n] for o in hexes.values()):
            n += 1
        out[key] = h[:n]
    return out


def suffix(row: Row, page: Subject | None, isolated: list[str]) -> str:
    """` · cause <ids>` then ` · also <ids>`, or ` · affects <ids>` on a cause's own page."""
    subs = subjects(row, isolated)
    others = {s: cause for s, cause in subs.items() if s != page}
    causes = sorted(s[1] for s, cause in others.items() if cause)
    rest = sorted(s[1] for s, cause in others.items() if not cause)
    out = f" · cause {', '.join(causes)}" if causes else ""
    if rest:
        out += f" · {'affects' if page is not None and subs.get(page) else 'also'} {', '.join(rest)}"
    return out


def _order(row: Row) -> tuple[Any, ...]:
    return row["observed_at"], row["created_at"], str(row["memory_id"])


def readable(type_name: str) -> str:
    """`machine_fact` -> `Machine fact`."""
    text = type_name.replace("_", " ")
    return text[:1].upper() + text[1:]


def _pending(row: Row, ids: dict[str, str]) -> str:
    text = " ".join(str(row["content"]).split()).rstrip(".")
    day = _day(row["created_at"])
    if row["status"] == "flag":
        return f"- [flag] {text}. Noted {day}."
    if (row.get("payload") or {}).get("_action") == "archive":
        text = f"archive #{ids.get(str(row['memory_id'])) or uuid.UUID(str(row['memory_id'])).hex[:8]}: {text}"
    return f"- [pending] {text}. Proposed {day}."


def _stamp(lines: list[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:12]


def _header(title: str, now: datetime, stamp: str) -> list[str]:
    return [f"# {title}", (f"<!-- memhub · rendered {now.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')} · stamp {stamp} "
                          "· read-only view, rebuilt from the database -->")]


# --- pages --------------------------------------------------------------------------------------------------------


def build_page(project: Any, folder: Folder, where: Subject | str, rows: list[Row], now: datetime) -> Page:
    """The page `where` (from `parse_path`) of `folder`, from the folder's active rows and the caller's pending rows.
    `NotFound` for a subject page or `general.md` with no active row."""
    isolated = [n for n, mode in project.entities.items() if mode["isolate"]]
    active = [r for r in rows if r["status"] == "active"]
    pending = sorted((r for r in rows if r["status"] in ("candidate", "flag")),
                     key=lambda r: (r["created_at"], r["version"]))
    on: dict[Subject | str, list[Row]] = {}
    for r in active:
        for s in subjects(r, isolated) or [GENERAL]:
            on.setdefault(s, []).append(r)
    if where == README:
        return _readme(folder, on, isolated, now)
    own = on.get(where, [])
    if not own:
        raise NotFound(f"no page {where if isinstance(where, str) else _path(where)!r} in the "
                       f"{'personal' if folder.scope == 'user' else 'team'} folder")
    subject = None if where == GENERAL else where
    links = _links(project, active, isolated)
    head: list[str] = []
    copied: list[Row] = []
    link = links.get(subject) if subject else None
    if link is not None:
        head.append(f"{link[0]}: {link[1]} → {_path(link)}")
        seen = {str(r["memory_id"]) for r in own}
        copied = [r for r in on.get(link, []) if str(r["memory_id"]) not in seen]
    units = sorted(s[1] for s, target in links.items() if target == subject)
    if subject and units:
        head.append(f"units: {', '.join(units)}")
    waiting = [r for r in pending if (subject in subjects(r, isolated) if subject else not subjects(r, isolated))]
    ids = short_ids([r["memory_id"] for r in [*own, *copied]])  # pending rows show no id: they never lengthen one
    rank = {name: i for i, name in enumerate(project.types)}

    def by_type(r: Row) -> tuple[Any, ...]:
        return (rank.get(r["type"], len(rank)), r["type"], *_order(r))

    page = Page(path=_path(subject) if subject else GENERAL, title=f"Memory: {subject[1] if subject else 'general'} "
                f"({folder.label})", text="", stamp="")
    body: list[str] = []
    memory: list[str] = []
    section = None
    for r in sorted(own, key=by_type):
        if r["type"] != section:
            section = r["type"]
            body.append(f"## {readable(section)}")
        memory.append(_line(page, r, readable(section), ids, subject, isolated))
        body.append(memory[-1])
    if copied:
        n = len([s for s, target in links.items() if target == link])
        body += ["", f"## From {link[0]} {link[1]} (shared by {n} unit{'' if n == 1 else 's'})"]
        for r in sorted(copied, key=by_type):
            memory.append(_line(page, r, f"From {link[0]} {link[1]}", ids, link, isolated))
            body.append(memory[-1])
    if waiting:
        body += ["", "## Pending review (yours, not usable yet)", *(_pending(r, ids) for r in waiting)]
    page.stamp = _stamp(memory)
    how = HOW_TO_READ.format(subject=subject[1] if subject else "this page")
    page.text = "\n".join([*_header(page.title, now, page.stamp), *head, "", how, "", *body]) + "\n"
    return page


def _line(page: Page, row: Row, section: str, ids: dict[str, str], subject: Subject | None,
          isolated: list[str]) -> str:
    tg = tag(row)
    text = _text(row, tg)
    short = ids[str(row["memory_id"])]
    page.lines.append(PageLine(short, str(row["memory_id"]), tg, text, section, dict(row)))
    return f"#{short} [{tg}] {text}{suffix(row, subject, isolated)} ({_day(row['observed_at'])})"


def _readme(folder: Folder, on: dict[Subject | str, list[Row]], isolated: list[str], now: datetime) -> Page:
    keys = sorted((k for k in on if k != GENERAL), key=lambda k: (isolated.index(k[0]), k[1]))
    listed = []
    for k in [*keys, *([GENERAL] if GENERAL in on else [])]:
        rows = on[k]
        n = len(rows)
        last = _day(max(r["observed_at"] for r in rows))
        listed.append(f"- {GENERAL if k == GENERAL else _path(k)}: {n} memor{'y' if n == 1 else 'ies'}, last {last}")
    page = Page(path=README, title=f"Memory ({folder.label})", text="", stamp=_stamp(listed))
    body = ["## Pages", *(listed or ["<!-- no pages yet -->"])]
    page.text = "\n".join([*_header(page.title, now, page.stamp), "", *body]) + "\n"
    return page
