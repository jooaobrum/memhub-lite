"""Pages (F11): memory read as files, one page per subject, rebuilt from the database on every read (AD-033).

    README.md              every page with its count and last change
    <entity type>/<id>.md  one page per `isolate` subject (machine/P-101.md, model/CR-32.md)
    general.md             memories with no subject

A folder is the team's (`scope="workspace"`) or the caller's own (`scope="user"`). A memory with several subjects
shows on each of their pages under one `#<id>`; its suffixes name the others. Nothing here is stored or written.

F12: `diff` compares a page an agent wrote back with the current one by `#<id>` and returns one op per changed
line; `Memory.write_page` turns the ops into rows. `PageChange.line` is what the agent is told.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from memhub_lite.errors import NotFound, ValidationError
from memhub_lite.schema import subject_id

__all__ = ["Folder", "Op", "Page", "PageChange", "PageLine", "build_page", "diff", "parse_path"]

AUTO = "auto"  # `reviewed_by` of a row the review rule let in: not a person
README = "README.md"
GENERAL = "general.md"
PAGE_FORMS = "pages are README.md, general.md or <entity type>/<id>.md, for an isolate entity type"
_PATH = re.compile(r"([^/]+)/([^/]+)\.md")
STALE = "page changed since you read it: read it again"
_ID_LINE = re.compile(r"^#([0-9a-f]{8,32})(?=\s|$)\s*(?:\[(\w+)\]\s*)?(.*?)\s*$")
_DATE = re.compile(r"\s*\(\d{4}-\d{2}-\d{2}\)\s*$")
_OWNER = re.compile(r"\s+@[^\s·()]+\s*$")  # `(2026-11-23) @ana`: who owns a team memory, after the date (F4)
_SUFFIX = re.compile(r"(cause|also|affects)\s+([A-Za-z0-9][\w.-]*(?:\s*,\s*[A-Za-z0-9][\w.-]*)*)")  # ids, no words
_PARTIAL = re.compile(r"^@@ lines (\d+)-(\d+) of (\d+)")
PARTIAL = "the page was read in part: read it whole, then write it"
STAMP = re.compile(r"\bstamp ([0-9a-f]{12})\b")
_GUTTER = re.compile(r"^\s*\d+(?:\.\d+)?\t")  # deepagents' read_file line-number gutter
_WINDOW = re.compile(r"^@@ .* @@$")  # deepagents' `@@ lines 1-12 of 12 @@`
_PENDING = re.compile(r"^- \[(pending|flag)\]")
_LINK = re.compile(r"^\S+: \S+ → \S+\.md$|^units: ")  # the model link and units lines under the header
_TAGS = r"(?:\[(?:said|reviewed|inferred|added)\]\s*)?"

Row = Mapping[str, Any]
Subject = tuple[str, str]  # (entity type, normalised id)

HOW_TO_READ = """## How to read this
- Each line is one memory: `#<id> [provenance] text (date)`. Quoted text is the user's own words; copy it, never paraphrase.
- Provenance: [said] quoted from the user · [reviewed] approved by a person · [inferred] a guess, check before acting · [added] written by the app, with no quote.
- Lines under "Pending review" are not usable yet.
- This file is read-only. To change a line, edit only that line and keep its `#<id>`; the edit becomes a proposal. To add a fact, append a line with no id. A line needs the user's own words in the conversation, or it is kept as a flag for a reviewer.
- Change memory with `edit_file` on the lines you change; `write_file` resends the whole page and is refused when the page changed since you read it.
- `@user` after the date of a team line is who owns that memory.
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
    suffix: str = ""  # as rendered on this page (` · also P-102`)
    home: str | None = None  # a `From model` line: the page it belongs to (`model/CR-32.md`)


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
            memory.append(_line(page, r, f"From {link[0]} {link[1]}", ids, link, isolated, home=_path(link)))
            body.append(memory[-1])
    if waiting:
        body += ["", "## Pending review (yours, not usable yet)", *(_pending(r, ids) for r in waiting)]
    page.stamp = _stamp(memory)
    how = HOW_TO_READ.format(subject=subject[1] if subject else "this page")
    page.text = "\n".join([*_header(page.title, now, page.stamp), *head, "", how, "", *body]) + "\n"
    return page


def _line(page: Page, row: Row, section: str, ids: dict[str, str], subject: Subject | None,
          isolated: list[str], home: str | None = None) -> str:
    tg = tag(row)
    text = _text(row, tg)
    short = ids[str(row["memory_id"])]
    sfx = suffix(row, subject, isolated)
    page.lines.append(PageLine(short, str(row["memory_id"]), tg, text, section, dict(row), sfx, home))
    owner = f" @{row['owner']}" if row.get("scope") == "workspace" and row.get("owner") else ""  # F4, after the date
    return f"#{short} [{tg}] {text}{sfx} ({_day(row['observed_at'])}){owner}"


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


# --- writing a page back (F12) -------------------------------------------------------------------------------------


@dataclass
class PageChange:
    """What happened to one line of a written page; `line` is what the agent is told (plan door 2)."""

    kind: Literal["saved", "pending", "widened", "removed", "archived", "flag", "refused", "no change"]
    line: str
    memory_id: str | None = None


@dataclass
class Op:
    """One changed line: `new` (no id), `edit` (text changed, id kept), `subjects` (only a suffix changed),
    `remove` (id and text gone), `refused`. `subjects` are the line's subjects as written, each with its cause flag."""

    kind: Literal["new", "edit", "subjects", "remove", "refused"]
    text: str = ""
    line: PageLine | None = None
    subjects: dict[Subject, bool] = field(default_factory=dict)
    reason: str = ""


def norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def unquote(text: str) -> str:
    t = text.strip()
    return t[1:-1].strip() if len(t) >= 2 and t[0] == t[-1] == '"' else t


def _owned(body: str) -> str:
    """The line without its trailing `@owner` (shown on team lines, never written back, F4)."""
    return _OWNER.sub("", body)


def split_line(body: str) -> tuple[str, list[tuple[str, list[str]]]]:
    """A line's text and its suffixes (`· cause A, B`, `· also C`, `· affects D`), the date left out."""
    parts = _DATE.sub("", _owned(body)).split("·")
    found: list[tuple[str, list[str]]] = []
    while len(parts) > 1 and (m := _SUFFIX.fullmatch(parts[-1].strip())):
        found.insert(0, (m.group(1), [i.strip() for i in m.group(2).split(",") if i.strip()]))
        parts.pop()
    return "·".join(parts).strip(), found


def line_subjects(page: Subject | None, found: list[tuple[str, list[str]]], row: Row | None,
                  isolated: list[str]) -> dict[Subject, bool]:
    """The page subject (its cause role kept) and every suffix id; `cause` ids are causes. A suffix id takes the type of
    the memory's own subject with that id, else the page subject's type, else the first isolate type."""
    have = subjects(row, isolated) if row is not None else {}
    typed = {s[1]: s[0] for s in have}
    default = page[0] if page else (isolated[0] if isolated else None)
    out: dict[Subject, bool] = {}
    if page is not None:
        out[page] = have.get(page, False)
    for kind, ids in found:
        for raw in ids:
            sid = subject_id(raw)
            kind_of = typed.get(sid, default)
            if sid and kind_of is not None and (kind_of, sid) != page:
                out[(kind_of, sid)] = kind == "cause"
    return out


def diff(page: Page, written: str, subject: Subject | None, isolated: list[str]) -> list[Op]:
    """The written page against the current one: ops in written order, then removals in page order. The header, the
    how-to-read text, the model link and units lines, the pending section and deepagents' read gutter are not memory.

    An id names one line: an id the page does not show, or one written on two lines, refuses every line holding it
    and nothing happens to those memories; while such a line is written, no line is read as removed. A line is
    removed only when both its id and its text are gone. A `From model` line belongs to the model page: changing or
    removing it here is refused. A text read in part (deepagents' `@@ lines 1-100 of 132 @@`) is refused."""
    parsed: list[tuple[str | None, str]] = []
    section = None
    for raw in written.splitlines():
        line = _GUTTER.sub("", raw).strip()
        if (part := _PARTIAL.match(line)) and (part.group(1) != "1" or part.group(2) != part.group(3)):
            raise ValidationError(PARTIAL)  # lines past the window would read as removed
        if _WINDOW.match(line):
            continue
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if (not line or section == "How to read this" or line.startswith(("# ", "<!--")) or line == "#"
                or _PENDING.match(line) or _LINK.match(line)):
            continue
        m = _ID_LINE.match(line)
        parsed.append((m.group(1), m.group(3)) if m else (None, re.sub(r"^(?:[-*]\s+)?" + _TAGS, "", line)))
    by_id = {ln.id: ln for ln in page.lines}
    counts = Counter(i for i, _ in parsed if i is not None)
    texts = {norm(unquote(split_line(body)[0])) for _, body in parsed}  # a refused id line keeps its memory
    ops: list[Op] = []
    kept: set[str] = set()
    for line_id, body in parsed:
        text, found = split_line(body)
        if line_id is None:
            ops.append(Op("new", text=unquote(text), subjects=line_subjects(subject, found, None, isolated)))
            continue
        ln = by_id.get(line_id)
        if ln is None or counts[line_id] > 1:
            ops.append(Op("refused", reason=f"line #{line_id} id changed"))
            continue
        kept.add(line_id)
        if norm(_DATE.sub("", _owned(body))) == norm(ln.text + ln.suffix):
            continue  # unchanged, whatever its text holds
        if ln.home is not None:
            ops.append(Op("refused", line=ln, reason=f"#{ln.id} belongs to {ln.home}: edit it there"))
            continue
        written_subjects = line_subjects(subject, found, ln.row, isolated)
        if norm(unquote(text)) != norm(unquote(ln.text)):
            ops.append(Op("edit", text=unquote(text), line=ln, subjects=written_subjects))
        elif written_subjects != subjects(ln.row, isolated):
            ops.append(Op("subjects", line=ln, subjects=written_subjects))
    if any(op.kind == "refused" and op.line is None for op in ops):
        return ops  # a line with a changed id may be any of the page's lines: nothing is read as removed
    for ln in page.lines:
        if ln.id in kept or counts[ln.id] > 1 or norm(unquote(ln.text)) in texts:
            continue
        if ln.home is not None:
            ops.append(Op("refused", line=ln, reason=f"#{ln.id} belongs to {ln.home}: edit it there"))
        else:
            ops.append(Op("remove", line=ln))
    return ops
