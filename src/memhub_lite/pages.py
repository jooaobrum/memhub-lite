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

import psycopg

from memhub_lite import extract, reconcile, schema
from memhub_lite.errors import MemhubError, NotFound, ValidationError
from memhub_lite.schema import needs_review, subject_id

__all__ = ["Folder", "Op", "Page", "PageChange", "PageLine", "build_page", "diff", "parse_path", "write_page"]

AUTO = "auto"  # `reviewed_by` of a row the review rule let in: not a person (L11)
ARCHIVE = "archive"  # `payload["_action"]` of an archive proposal (F6 door 5)
PAGE_AGENT = "deepagents"  # `agent_id` of a page write when the caller names none (F12)
FLAGGED = ("ungrounded", "assistant_only")  # check_line reasons that keep the line as a flag (F12 AC 2)
README = "README.md"
GENERAL = "general.md"
PAGE_FORMS = "pages are README.md, general.md or <entity type>/<id>.md, for an isolate entity type"
_PATH = re.compile(r"([^/]+)/([^/]+)\.md")
STALE = "page changed since you read it: read it again"
_ID_LINE = re.compile(r"^#([0-9a-f]{8,32})(?=\s|$)\s*(?:\[(\w+)\]\s*)?(.*?)\s*$")
_DATE = re.compile(r"\s*\(\d{4}-\d{2}-\d{2}\)\s*$")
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
    return f"#{short} [{tg}] {text}{sfx} ({_day(row['observed_at'])})"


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


def split_line(body: str) -> tuple[str, list[tuple[str, list[str]]]]:
    """A line's text and its suffixes (`· cause A, B`, `· also C`, `· affects D`), the date left out."""
    parts = _DATE.sub("", body).split("·")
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
        if norm(_DATE.sub("", body)) == norm(ln.text + ln.suffix):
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


def write_page(scoped: Any, path: Any, text: Any, *, personal: Any, edit: Any, messages: Any) -> list[PageChange]:
    """`ScopedMemory.write_page` (F12): the written text checked against the current page, its ops planned (model,
    embed, reads), then every row written in one transaction. `scoped` is the caller's `ScopedMemory`: this module
    uses its `ctx` and `_rejected`, and on `scoped.memory` the store, project, settings, llm, `_isolated`, `_type` and
    `_embed` (it never imports `memory.py`)."""
    mem, ctx = scoped.memory, scoped.ctx
    for name, value, kind in (("path", path, str), ("text", text, str), ("personal", personal, bool),
                              ("edit", edit, bool)):
        if not isinstance(value, kind):
            raise ValidationError(f"{name} must be a {'text' if kind is str else 'True or False'}, not {value!r}")
    if messages is not None and not isinstance(messages, list):
        raise ValidationError(f"messages must be a list of {{\"role\", \"content\"}}, not {messages!r}")
    isolated = mem._isolated()
    forms = f"pages are {', '.join(f'{t}/<id>.md' for t in isolated)}{' or ' if isolated else ''}general.md"
    try:
        where = parse_path(path, isolated)
    except NotFound:
        raise ValidationError(forms) from None
    if where == README:
        raise ValidationError(forms)
    subject = None if where == GENERAL else where
    folder = Folder("user" if personal else "workspace", ctx.workspace_id, ctx.user_id)
    rows = mem.store.folder_rows(folder.workspace_id, folder.scope, ctx.user_id)
    try:
        page = build_page(mem.project, folder, where, rows, datetime.now(UTC))
    except NotFound:  # a subject with no memory yet: its first line makes the page (F12 AC 16)
        page = Page(path=path, title="", text="", stamp="")
    if not edit and page.lines:
        m = STAMP.search(text)
        if m is None or m.group(1) != page.stamp:
            raise ValidationError(STALE)
    writer = _Writer(scoped, folder, subject, rows, page, list(messages or []))
    changes = [p for p in (writer.plan(op) for op in diff(page, text, subject, isolated)) if p is not None]
    try:
        with mem.store.tx():
            for _, writes in changes:
                for row, archive in writes:
                    if row is None:
                        for row_id in archive:
                            mem.store.archive(row_id)
                    else:
                        mem.store.write(row, archive=archive)
    except psycopg.errors.UniqueViolation:  # another writer took a version first: nothing of this call stays
        raise ValidationError(STALE) from None
    return [c for c, _ in changes] or [PageChange("no change", "no change")]


Write = tuple[dict[str, Any] | None, list[Any]]  # (a version row to insert or None, row ids to archive)


class _Writer:
    """F12: what each op of one written page becomes, planned before anything is written (model, embed and reads);
    `write_page` writes the plans in one transaction."""

    def __init__(self, scoped: Any, folder: Folder, subject: Subject | None, rows: list[Row], page: Page,
                 messages: list[Any]):
        self.scoped, self.mem, self.ctx = scoped, scoped.memory, scoped.ctx
        self.folder, self.subject, self.page = folder, subject, page
        self.messages = messages
        self.isolated = self.mem._isolated()
        self.active = [r for r in rows if r["status"] == "active"]
        here = [r for r in rows if r["status"] in ("candidate", "flag")
                and (subject in subjects(r, self.isolated) if subject else not subjects(r, self.isolated))]
        self.known = ({norm(unquote(ln.text)) for ln in page.lines}  # what this page already says
                      | {norm(r["content"]) for r in [*(ln.row for ln in page.lines), *here]})
        self.touched: set[str] = set()  # memories this call already gives a new version (one change each)
        self.fresh: dict[tuple[str, str], dict[str, Any]] = {}  # new rows of this call by (type, content)

    def plan(self, op: Op) -> tuple[PageChange, list[Write]] | None:
        if op.kind == "refused":
            return self._refused(op.reason), []
        if op.kind == "new":
            return self._new(op)
        assert op.line is not None
        if self._twice(op.line.memory_id):
            return self._refused(f"#{op.line.id} changes twice in one write: write one change, then the other"), []
        current = self._current(op.line)
        if current is None:
            return self._refused(STALE), []
        if op.kind == "edit":
            return self._edit(op, current)
        if op.kind == "subjects":
            return self._subjects(op, current)
        return self._remove(op, current)

    # --- helpers --------------------------------------------------------------------------------------------

    def _twice(self, memory_id: Any) -> bool:
        """True when this call already changes the memory; else it is marked as changed now."""
        mid = str(memory_id)
        if mid in self.touched:
            return True
        self.touched.add(mid)
        return False

    @staticmethod
    def _refused(reason: str) -> PageChange:
        return PageChange("refused", f"refused: {reason}")

    def _waits(self, type_name: str) -> bool:
        spec = self.mem.project.types.get(type_name)
        return needs_review(spec.review if spec else True, self.folder.scope, self.mem.settings.review)

    def _pending(self, text: str, mid: Any, needs: bool = False) -> PageChange:
        return PageChange("pending", f"pending review: {text}{' (needs review)' if needs else ''}", str(mid))

    def _base(self) -> dict[str, Any]:
        return {"run_id": self.ctx.run_id, "agent_id": self.ctx.agent_id or PAGE_AGENT, "created_by": self.ctx.user_id}

    def _current(self, line: PageLine) -> dict[str, Any] | None:
        """The line's memory, every version read now; None when its active version is no longer the one shown."""
        rows = self.mem.store.versions(uuid.UUID(line.memory_id), self.ctx.workspace_id, self.ctx.user_id,
                                       with_embedding=True)
        active = next((r for r in reversed(rows) if r["status"] == "active"), None)
        if active is None or active["version"] != line.row["version"]:
            return None
        return dict(active, last_version=max(r["version"] for r in rows))

    def _entities(self, base: list[dict[str, Any]], written: dict[Subject, bool]) -> list[dict[str, Any]]:
        """`base`'s tag entities, then the written subjects (`role: cause` on causes)."""
        tags = [e for e in base if e.get("type") not in self.isolated]
        return tags + [{"type": t, "id": i, **({"role": "cause"} if cause else {})}
                       for (t, i), cause in written.items()]

    def _evidence(self, kept: extract.Kept) -> list[dict[str, Any]]:
        return [{"kind": "message", "id": q.message_id, "quote": q.quote, "role": "user", "run_id": self.ctx.run_id}
                for q in kept.quotes]

    def _check(self, text: str, types: list[str] | None, entities: list[dict[str, Any]]
               ) -> tuple[extract.Kept | None, PageChange | None]:
        """One `check_line` call: the kept memory, or the change the line becomes (a flag or a refusal)."""
        subjects = [e for e in entities if e["type"] in self.isolated]
        try:
            kept, reason = extract.check_line(self.mem.llm, self.mem.project, text, self.messages, types=types,
                                              scope=self.folder.scope, subjects=subjects,
                                              context=self.mem.settings.ingestion.remember_context)
        except MemhubError:
            return None, self._refused("memory check failed, try again")
        if kept is not None:
            return kept, None
        if reason is not None and not reason.startswith(FLAGGED):
            return None, self._refused(reason)
        return None, None

    def _flag(self, text: str, entities: list[dict[str, Any]]) -> tuple[PageChange, list[Write]]:
        """A line nobody said: a `flag` row for a reviewer, never a memory (F12 AC 2)."""
        type_name = next(n for n, t in self.mem.project.types.items()
                         if not t.scopes or self.folder.scope in t.scopes)
        row = dict(self._base(), memory_id=str(uuid.uuid4()), version=1, type=type_name, scope=self.folder.scope,
                   workspace_id=self.ctx.workspace_id, user_id=self.ctx.user_id, status="flag", content=text,
                   payload={"content": text}, embedding=self.mem._embed(text), entities=entities, areas=[],
                   evidence=[{"kind": "run", "id": self.ctx.run_id}], reviewed_by=None)
        return PageChange("flag", f"flag: {text} (no supporting quote)", row["memory_id"]), [(row, [])]

    def _version(self, current: dict[str, Any], waits: bool, **changes: Any) -> Write:
        """Version n+1 of `current` with `changes`: a candidate above the active n, or active with n archived."""
        row = reconcile.successor(current, current["last_version"] + 1, **self._base(),
                                  status="candidate" if waits else "active", reviewed_by=None if waits else AUTO,
                                  **changes)
        return row, [] if waits else [current["row_id"]]

    # --- ops ------------------------------------------------------------------------------------------------

    def _new(self, op: Op) -> tuple[PageChange, list[Write]] | None:
        if norm(op.text) in self.known:
            return None  # already on the page or waiting: writing it again changes nothing
        self.known.add(norm(op.text))
        entities = self._entities([], op.subjects)
        kept, change = self._check(op.text, None, entities)
        if change is not None:
            return change, []
        if kept is None:
            return self._flag(op.text, entities)
        spec, content = kept.spec, kept.checked["content"]
        vector = self.mem._embed(content)
        if self.scoped._rejected(spec.name, self.folder.scope, kept.checked, kept.entities, vector):
            return self._refused("a reviewer rejected this before"), []
        waits = self._waits(spec.name)
        planned = self.fresh.get((spec.name, norm(content)))
        if planned is not None:  # an earlier line of this call makes the same memory: widen it, never a copy
            return self._widen_fresh(planned, kept)
        widen = self._widen(spec.name, content, kept.entities, self._evidence(kept))
        if widen is not None:
            return widen if isinstance(widen, tuple) else None
        row = dict(self._base(), memory_id=str(uuid.uuid4()), version=1, type=spec.name, scope=self.folder.scope,
                   workspace_id=self.ctx.workspace_id, user_id=self.ctx.user_id,
                   status="candidate" if waits else "active", content=content, payload=kept.checked["payload"],
                   embedding=vector, entities=kept.entities, areas=[], evidence=self._evidence(kept),
                   observed_at=kept.observed_at, reviewed_by=None if waits else AUTO)
        mid = row["memory_id"]
        self.fresh[(spec.name, norm(content))] = row
        if waits:
            return self._pending(content, mid, self.folder.scope == "user"), [(row, [])]
        return PageChange("saved", f"saved #{uuid.UUID(mid).hex[:8]}: {content}", mid), [(row, [])]

    def _widen_fresh(self, row: dict[str, Any], kept: extract.Kept) -> tuple[PageChange, list[Write]] | None:
        """A second line of this call with a new row's type and content: its subjects join that row."""
        have = {(e["type"], e["id"]) for e in row["entities"]}
        added = [e for e in kept.entities if e["type"] in self.isolated and (e["type"], e["id"]) not in have]
        if not added:
            return None
        row["entities"] = [*row["entities"], *added]
        row["evidence"] = reconcile.merge_evidence(row["evidence"], self._evidence(kept))
        names, short = ", ".join(e["id"] for e in added), uuid.UUID(row["memory_id"]).hex[:8]
        if row["status"] == "candidate":
            return self._pending(f"widen #{short} to {names}", row["memory_id"]), []
        return PageChange("widened", f"widened #{short}: also {names}", row["memory_id"]), []

    def _widen(self, type_name: str, content: str, entities: list[dict[str, Any]],
               evidence: list[dict[str, Any]]) -> Any:
        """Door 5: an active memory of the folder with this type and content that lacks a line subject gets those
        subjects (version n+1), never a copy. `False`: it already holds them all (no change); None: no such memory."""
        mine = subjects({"entities": entities}, self.isolated)
        if not mine:
            return None
        for r in self.active:
            if r["type"] != type_name or not reconcile.same_text(r["content"], content):
                continue
            have = subjects(r, self.isolated)
            missing = [s for s in mine if s not in have]
            if not missing:
                return False
            short = uuid.UUID(str(r["memory_id"])).hex[:8]
            if self._twice(r["memory_id"]):
                return self._refused(f"#{short} changes twice in one write: write one change, then the other"), []
            current = self._current(PageLine("", str(r["memory_id"]), "", "", "", dict(r)))
            if current is None:
                return self._refused(STALE), []
            waits = self._waits(type_name)
            added = [e for e in entities if e["type"] in self.isolated
                     and (e["type"], e["id"]) in {(t, i) for t, i in missing}]
            names = ", ".join(i for _, i in missing)
            write = self._version(current, waits, entities=[*current["entities"], *added],
                                  evidence=reconcile.merge_evidence(current["evidence"], evidence))
            if waits:
                return self._pending(f"widen #{short} to {names}", r["memory_id"]), [write]
            return PageChange("widened", f"widened #{short}: also {names}", str(r["memory_id"])), [write]
        return None

    def _short(self, op: Op) -> str:
        assert op.line is not None
        return op.line.id

    def _edit(self, op: Op, current: dict[str, Any]) -> tuple[PageChange, list[Write]]:
        """Text changed, id kept: one check, then version n+1 of the same memory (F12 AC 7)."""
        entities = self._entities(current["entities"], op.subjects)
        kept, change = self._check(op.text, [current["type"]], entities)
        if change is not None:
            return change, []
        if kept is None:
            return self._flag(op.text, entities)
        spec = self.mem._type(current["type"])
        fresh = {k: v for k, v in kept.checked["payload"].items() if not (spec.keyed and k == "key")}
        try:
            checked = schema.check(spec, {**current["payload"], **fresh})
        except ValidationError as exc:
            return self._refused(str(exc)), []
        vector = self.mem._embed(checked["content"])
        if self.scoped._rejected(spec.name, self.folder.scope, checked, entities, vector):
            return self._refused("a reviewer rejected this before"), []
        waits = self._waits(spec.name)
        write = self._version(current, waits, content=checked["content"], payload=checked["payload"],
                              embedding=vector, entities=entities,
                              evidence=reconcile.merge_evidence(current["evidence"], self._evidence(kept)))
        mid = str(current["memory_id"])
        if waits:
            return self._pending(checked["content"], mid, self.folder.scope == "user"), [write]
        return PageChange("saved", f"saved #{self._short(op)}: {checked['content']}", mid), [write]

    def _subjects(self, op: Op, current: dict[str, Any]) -> tuple[PageChange, list[Write]]:
        """Only a suffix changed: version n+1 with the written subjects, no model call (F12 AC 8)."""
        write = self._version(current, self._waits(current["type"]),
                              entities=self._entities(current["entities"], op.subjects))
        mid = str(current["memory_id"])
        if write[0]["status"] == "candidate":
            return self._pending(current["content"], mid, self.folder.scope == "user"), [write]
        return PageChange("saved", f"saved #{self._short(op)}: {current['content']}", mid), [write]

    def _remove(self, op: Op, current: dict[str, Any]) -> tuple[PageChange, list[Write]]:
        """The line is gone: this page's subject is taken off, or the memory archived when it was the last one."""
        waits = self._waits(current["type"])
        mid, short = str(current["memory_id"]), self._short(op)
        have = subjects(current, self.isolated)
        if self.subject is not None and any(s != self.subject for s in have):
            name = self.subject[1]
            left = [e for e in current["entities"] if not (
                e.get("type") == self.subject[0] and isinstance(e.get("id"), str)
                and schema.subject_id(e["id"]) == name)]
            write = self._version(current, waits, entities=left)
            if waits:
                return self._pending(f"remove {name} from #{short}", mid), [write]
            return PageChange("removed", f"removed {name} from #{short}", mid), [write]
        if waits:  # an archive proposal (F6): approve archives the memory
            write = self._version(current, True, payload={**current["payload"], "_action": ARCHIVE})
            return self._pending(f"archive #{short}", mid), [write]
        return PageChange("archived", f"archived #{short}", mid), [(None, [current["row_id"]])]
