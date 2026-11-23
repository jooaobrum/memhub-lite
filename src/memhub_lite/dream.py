"""F14: the dream tidies one workspace when due: triage report flags, expire (`ttl:`), overlap, contradiction, promote,
suggest. It never makes a workspace memory active: it archives only unreviewed user memories attached to no machine, all
else waits for review. Each write commits alone; the watermark moves at the end, so a crashed dream is run again."""
from __future__ import annotations

import json
import math
import uuid
from collections import Counter
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from memhub_lite import extract, reconcile, schema
from memhub_lite.errors import ValidationError
from memhub_lite.memory import ARCHIVE, AUTO, CallContext, Dropped, Memory, guessed
from memhub_lite.store import READ_COLUMNS, parse_vector

DREAM = "dream"
Row = dict[str, Any]


class DreamDue(BaseModel):
    due: bool
    reason: str


class DreamReport(BaseModel):
    workspace_id: str
    skipped: str | None = None
    counts: dict[str, int] = Field(default_factory=dict)
    proposals: list[str] = Field(default_factory=list)  # memory ids of candidates and flags written
    drops: list[Dropped] = Field(default_factory=list)
    tool_calls: int = 0
    notes: list[str] = Field(default_factory=list)


class Answer(BaseModel):
    """The structured answer of every dream question; each prompt says which `action` values it takes."""

    model_config = ConfigDict(json_schema_extra=extract._require("quotes"))

    action: Literal["fix", "new", "none", "contradicts"] = "none"
    type: str | None = None
    fields: dict[str, Any] | None = None
    cites: list[str] = Field(default_factory=list)  # suggest: the #ids it rests on
    quotes: list[str] = Field(default_factory=list, description="REQUIRED for fix, new and contradicts: passages "
                              "copied word for word from a tool output, the report or the memories")
    reason: str = ""


def _norm(text: Any) -> str:
    return " ".join(str(text).split()).casefold()


def _cos(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=False)) / (na * nb) if na and nb else 0.0


def _ago(delta: Any) -> str:
    return f"{int(delta.total_seconds()) // 3600}h" if delta.total_seconds() >= 3600 else f"{max(int(delta.total_seconds()) // 60, 0)}m"


def _rows(mem: Memory, ws: str, where: str, params: list[Any]) -> list[Row]:
    """Version rows of the workspace with their row id, parsed embedding and the memory's highest version."""
    with mem.store.tx() as cur:
        cur.execute(mem.store._sql(
            "SELECT id AS row_id, " + ", ".join(READ_COLUMNS) + ", embedding::text AS embedding, (SELECT max(version) "
            "FROM {memory} v WHERE v.memory_id = m.memory_id) AS last_version FROM {memory} m WHERE workspace_id = %s "
            "AND " + where + " ORDER BY created_at, version"), [ws, *params])
        rows = cur.fetchall()
    for r in rows:
        r["embedding"] = parse_vector(r["embedding"])
    return rows


def _expired(mem: Memory, ws: str, now: datetime) -> list[tuple[Row, Any]]:
    """Active rows past their type's ttl, with the ttl. Last confirmed: observed, its newest version, or the newest
    expiry flag a reviewer dismissed. A row with an open expiry flag is left alone."""
    ttl = {n: t.ttl for n, t in mem.project.types.items() if t.ttl}
    if not ttl:
        return []
    flags: dict[str, list[Row]] = {}
    for f in _rows(mem, ws, "payload->>'_dream' = 'expired' AND status IN ('flag', 'archived')", []):
        for e in f["evidence"]:
            flags.setdefault(e["id"], []).append(f)
    out = []
    for r in _rows(mem, ws, "status = 'active' AND type = ANY(%s)", [list(ttl)]):
        mine = flags.get(str(r["memory_id"]), [])
        if any(f["status"] == "flag" for f in mine):
            continue
        last = max([r["observed_at"], r["created_at"], *(f["created_at"] for f in mine)])
        if now - last > ttl[r["type"]]:
            out.append((r, ttl[r["type"]]))
    return out


def due(mem: Memory, ws: str) -> DreamDue:
    s = mem.settings.dream
    with mem.store.tx() as cur:
        cur.execute(mem.store._sql(
            "SELECT now() AS now, d.last_dream_at, d.last_row_seen, d.running_until, (SELECT max(created_at) FROM "
            "{memory} WHERE workspace_id = %s) AS newest, (SELECT count(*) FROM {memory} WHERE workspace_id = %s AND "
            "created_at > coalesce(d.last_row_seen, '-infinity')) AS new_rows, (SELECT count(*) FROM {memory} WHERE "
            "workspace_id = %s AND status = 'flag' AND payload ? '_report' AND NOT payload ? '_triage') AS flags "
            "FROM (SELECT 1) one LEFT JOIN {dream} d ON d.workspace_id = %s"), [ws, ws, ws, ws])
        st = cur.fetchone()
    now = st["now"]
    if st["last_dream_at"] is not None and now - st["last_dream_at"] < schema.duration(s.every):
        return DreamDue(due=False, reason=f"time: next in {_ago(schema.duration(s.every) - (now - st['last_dream_at']))}")
    if st["newest"] is not None and now - st["newest"] < schema.duration(s.quiet):
        return DreamDue(due=False, reason=f"quiet: last write {_ago(now - st['newest'])} ago")
    if st["new_rows"] >= max(s.min_new, 1):
        return DreamDue(due=True, reason=f"due: {st['new_rows']} new rows")
    if st["flags"]:
        return DreamDue(due=True, reason=f"due: {st['flags']} open reports")
    if expired := _expired(mem, ws, now):
        return DreamDue(due=True, reason=f"due: {len(expired)} expired")
    return DreamDue(due=False, reason=f"material: {st['new_rows']} new rows")


def workspace(ws: Any) -> str:
    if not isinstance(ws, str) or not ws.strip():
        raise ValidationError("workspace_id is required on every memhub call")
    return ws


def run(mem: Memory, ws: Any, force: Any = False, tools: Any = None) -> DreamReport:
    ws = workspace(ws)
    if not isinstance(force, bool):
        raise ValidationError(f"force must be True or False, not {force!r}")
    if tools is not None and not (isinstance(tools, list) and all(
            isinstance(getattr(t, "name", None), str) and callable(getattr(t, "invoke", None)) for t in tools)):
        raise ValidationError("tools must be a list of tools with .name and .invoke (the app's LangChain tools)")
    if not force and not (d := due(mem, ws)).due:
        return DreamReport(workspace_id=ws, skipped=d.reason)
    with mem.store.tx() as cur:
        cur.execute(mem.store._sql(
            "INSERT INTO {dream} AS d (workspace_id, running_until) VALUES (%s, now() + %s) ON CONFLICT (workspace_id) "
            "DO UPDATE SET running_until = EXCLUDED.running_until WHERE d.running_until IS NULL OR d.running_until < "
            "now() RETURNING last_row_seen, now() AS now"), (ws, schema.duration(mem.settings.dream.lease)))
        claimed = cur.fetchone()
    if claimed is None:
        return DreamReport(workspace_id=ws, skipped="running")
    dreamer = _Dreamer(mem, ws, tools or [], claimed["now"], claimed["last_row_seen"])
    ok = False
    try:
        for stage in (dreamer.triage, dreamer.expire, dreamer.overlap, dreamer.contradiction, dreamer.promote,
                      dreamer.suggest):
            if not dreamer.held or stage in (dreamer.expire, dreamer.overlap):  # backpressure: no new proposals
                stage()
        ok = True
    finally:  # the lease is cleared either way; the watermark moves only when every stage ran
        done = (", last_dream_at = now(), counts = %s, last_row_seen = (SELECT max(created_at) FROM {memory} WHERE "
                "workspace_id = %s)") if ok else ""
        with mem.store.tx() as cur:
            cur.execute(mem.store._sql("UPDATE {dream} SET running_until = NULL" + done + " WHERE workspace_id = %s"),
                        [json.dumps(dreamer.report.counts), ws, ws] if ok else [ws])
    return dreamer.report


class _Dreamer:
    def __init__(self, mem: Memory, ws: str, tools: list[Any], now: datetime, seen: datetime | None):
        self.mem, self.ws, self.tools, self.now, self.seen = mem, ws, tools, now, seen
        self.s, self.run_id, self.iso = mem.settings.dream, f"dream-{ws}-{now.date().isoformat()}", mem._isolated()
        self.budget, self.report = self.s.tool_budget, DreamReport(workspace_id=ws)
        self.counts = self.report.counts = Counter()
        self.ctx = CallContext(workspace_id=ws, user_id=DREAM, run_id=self.run_id, agent_id=DREAM)
        waiting = len(_rows(mem, ws, "status IN ('candidate', 'flag') AND run_id LIKE 'dream-%%'", []))
        self.held = waiting >= self.s.max_pending
        if self.held:
            self.report.notes.append(f"backpressure: {waiting} waiting")

    def _ctx(self, row: Row) -> CallContext:
        return self.ctx.model_copy(update={"user_id": row["user_id"] if row["scope"] == "user" else DREAM})

    def _next(self, row: Row, **changes: Any) -> Row:
        base = {k: v for k, v in row.items() if k not in ("row_id", "id", "last_version", "similarity")}
        return {**base, "version": row["last_version"] + 1, "run_id": self.run_id, "agent_id": DREAM,
                "created_by": DREAM, **changes}

    def _flag(self, kind: str, about: list[Row], content: str, extra: list[Row] | None = None) -> None:
        row = about[0]
        flag = {**self._next(row, version=1), "memory_id": str(uuid.uuid4()), "status": "flag", "content": content,
                "payload": {"content": content, "_dream": kind}, "areas": [], "reviewed_by": None,
                "user_id": row["user_id"] if row["scope"] == "user" else DREAM,
                "evidence": [{"kind": "memory", "id": str(r["memory_id"])} for r in about] + (extra or [])}
        self.mem.store.write(flag)
        self.report.proposals.append(flag["memory_id"])
        self.counts[f"{kind}_flags"] += 1

    def _same(self, a: Row, b: Row) -> bool:
        return (a["type"] == b["type"] and a["scope"] == b["scope"] and a["user_id"] == b["user_id"]
                and reconcile.subjects(a["entities"], self.iso) == reconcile.subjects(b["entities"], self.iso))

    def _drop(self, content: str, reason: str) -> None:
        self.report.drops.append(Dropped(content=content, reason=reason))

    def ask(self, prompt: str) -> tuple[Answer | None, list[tuple[str, str]]]:
        """Tool rounds (at most `tool_calls`, within the dream's budget), then one structured answer. A tool error is
        its output; an answer that cannot be read is None; any other model error stops the dream."""
        msgs: list[Any] = [{"role": "user", "content": prompt}]
        outs: list[tuple[str, str]] = []
        if self.tools:
            bound, by = extract.with_tools(self.mem.llm, self.tools), {t.name: t for t in self.tools}
            for _ in range(self.s.tool_calls):
                if self.budget <= 0:
                    self.report.notes += [] if "tool budget spent" in self.report.notes else ["tool budget spent"]
                    break
                ai = bound.invoke(msgs)
                calls = getattr(ai, "tool_calls", None) or []
                if not calls:
                    break
                msgs.append(ai)
                for c in calls:
                    out = "error: tool budget spent"
                    if self.budget > 0:
                        self.budget, self.report.tool_calls = self.budget - 1, self.report.tool_calls + 1
                        try:
                            out = str(by[c["name"]].invoke(c.get("args") or {}))
                        except Exception as exc:  # noqa: BLE001 - a failing tool is an answer, not a crash
                            out = f"error: {exc}"
                        outs.append((c["name"], out))
                    msgs.append({"role": "tool", "content": out, "tool_call_id": c.get("id") or c["name"]})
        try:
            ans = extract.structured(self.mem.llm, Answer).invoke(msgs)
            return (ans if isinstance(ans, Answer) else None), outs
        except ValueError:
            return None, outs

    def _ground(self, quotes: list[str], outs: list[tuple[str, str]], corpus: list[str]) -> list[Row] | str:
        """The source evidence of `quotes`, or a drop reason: injected tool output, or a quote found nowhere."""
        if hit := extract.injection([o for _, o in outs]):
            return f"injection: {hit}"
        found = []
        for q in quotes:
            src = next((n for n, o in outs if _norm(q) and _norm(q) in _norm(o)), None)
            if src is not None:
                found.append({"kind": "source", "id": src, "quote": q})
            elif not _norm(q) or not any(_norm(q) in _norm(c) for c in corpus):
                return f"ungrounded: {q!r} is in no source"
        return found

    def triage(self) -> None:
        """Open report flags, oldest first: a fix of the target, a new memory, or a note on the flag (F14 S3)."""
        for flag in _rows(self.mem, self.ws, "status = 'flag' AND payload ? '_report' AND NOT payload ? '_triage'", []):
            if _rows(self.mem, self.ws, "status = 'candidate' AND evidence @> %s::jsonb",
                                  [json.dumps([{"kind": "flag", "id": str(flag["memory_id"])}])]):
                continue
            about = [e["id"] for e in flag["evidence"] if e.get("kind") == "memory"]
            target = next(iter(_rows(self.mem, self.ws, "memory_id::text = ANY(%s) AND status = 'active'", [about])), None)
            p, quotes = flag["payload"], [e["quote"] for e in (target or {}).get("evidence", []) if e.get("quote")]
            corpus = [flag["content"], p.get("_suggestion") or "", *quotes] + ([target["content"]] if target else [])
            prompt = (f"An agent reported {'wrong' if target else 'missing'} knowledge: {flag['content']}\nSuggested: "
                      f"{p.get('_suggestion') or '-'}\nSubjects: {json.dumps(flag['entities'])}\nTypes: "
                      f"{', '.join(self.mem.project.types)}\n" + (
                          f"Memory ({target['type']}): {target['content']}\nFields: {json.dumps(target['payload'])}\n"
                          f"Its evidence: {json.dumps(quotes)}\n" if target else "")
                      + "Check the sources you have. Answer `fix` (corrected fields of the memory), `new` (type and "
                      "fields) or `none` (why), quoting the passages that support it word for word.")
            ans, outs = self.ask(prompt)
            self.counts["triaged"] += 1
            note = self._fix(flag, target, ans, outs, corpus)
            if note:
                self.mem.store.write(self._next(flag, payload={**p, "_triage": note}, created_by=flag["created_by"]),
                                     archive=flag["row_id"])

    def _fix(self, flag: Row, target: Row | None, ans: Any, outs: list[tuple[str, str]], corpus: list[str]) -> str:
        if ans is None:
            return "model failed"
        if ans.action not in ("fix", "new") or (ans.action == "fix" and target is None):
            return ans.reason or "not enough evidence"
        sources = self._ground(ans.quotes, outs, corpus) if ans.quotes else "ungrounded: no quote"
        if isinstance(sources, str):
            self._drop(flag["content"], sources)
            return sources
        link = [{"kind": "flag", "id": str(flag["memory_id"])}, *sources]
        try:
            if ans.action == "fix":
                assert target is not None
                spec = self.mem._type(target["type"])
                checked = schema.check(spec, {**target["payload"], **(ans.fields or {})})
                vector = self.mem._embed(checked["content"])
                ctx = self._ctx(target)
                if self.mem._rejected(ctx, spec.name, target["scope"], checked, target["entities"], vector):
                    return "fix rejected"
                row = self._next(target, status="candidate", content=checked["content"], payload=checked["payload"],
                                 embedding=vector, reviewed_by=None, created_by=ctx.user_id,
                                 evidence=reconcile.merge_evidence(target["evidence"], link))
                self.mem.store.write(row)
                mid = str(target["memory_id"])
            else:
                res = self.mem._propose(self._ctx(flag), ans.type or "", ans.fields or {}, flag["scope"],
                                        flag["entities"], link, False, None, False)
                if res.dropped:
                    return res.dropped[0].reason
                mid = res.events[0].id
        except ValidationError as exc:
            self._drop(json.dumps(ans.fields, default=str), f"{exc.code}: {exc}")
            return f"{exc.code}: {exc}"
        self.report.proposals.append(mid)
        self.counts["fixes"] += 1
        return ""

    def expire(self) -> None:
        for row, ttl in _expired(self.mem, self.ws, self.now):
            attached = any(e["type"] in self.iso for e in row["entities"])  # a machine fact stays: a person decides
            if row["scope"] == "user" and not attached and row["reviewed_by"] in (None, AUTO):
                self.mem.store.write(self._next(row, status="archived", reviewed_by=AUTO), archive=row["row_id"])
                self.counts["archived"] += 1
            elif not self.held:
                self._flag("expired", [row], f"past its ttl ({ttl.days}d{ttl.seconds // 3600}h), still true? "
                                             f"#{str(row['memory_id'])[:8]} {row['content']}")

    def _pairs(self) -> list[tuple[Row, Row, float]]:
        rows = _rows(self.mem, self.ws, "status = 'active'", [])
        return [(a, b, _cos(a["embedding"], b["embedding"])) for i, b in enumerate(rows) for a in rows[:i]
                if self._same(a, b)]

    def overlap(self) -> None:
        """Same type, scope, owner and subjects, same text or similarity >= duplicate: user rows merge into the older
        one; a workspace duplicate gets an archive proposal (F14 S5)."""
        gone: set[Any] = set()
        for a, b, sim in self._pairs():
            if a["memory_id"] in gone or b["memory_id"] in gone:
                continue
            spec = self.mem.project.types.get(a["type"])
            if not (reconcile.same_text(a["content"], b["content"])
                    or (not (spec and spec.keyed) and sim >= self.mem.settings.reconcile.duplicate)):
                continue
            if a["scope"] == "user":  # a survivor merges once per dream: its version moved
                gone |= {a["memory_id"], b["memory_id"]}
                with self.mem.store.tx():
                    more = [*b["evidence"], {"kind": "memory", "id": str(b["memory_id"])}]
                    self.mem.store.write(self._next(a, created_by=a["created_by"],
                                                    evidence=reconcile.merge_evidence(a["evidence"], more)),
                                         archive=a["row_id"])
                    self.mem.store.write(self._next(b, status="archived", reviewed_by=AUTO), archive=b["row_id"])
                self.counts["merged"] += 1
            elif not self.held and not _rows(self.mem, self.ws, "memory_id = %s AND status = 'candidate'",
                                             [b["memory_id"]]):
                gone.add(b["memory_id"])
                self.mem.store.write(self._next(b, status="candidate", reviewed_by=None,
                                                payload={**b["payload"], "_action": ARCHIVE},
                                                evidence=[*b["evidence"], {"kind": "memory", "id": str(a["memory_id"])}]))
                self.report.proposals.append(str(b["memory_id"]))
                self.counts["archive_proposals"] += 1

    def contradiction(self) -> None:
        lo, hi = self.mem.settings.reconcile.judge_band
        flagged = {frozenset(e["id"] for e in f["evidence"] if e.get("kind") == "memory")
                   for f in _rows(self.mem, self.ws, "payload->>'_dream' = 'contradiction'", [])}
        for a, b, sim in self._pairs():
            spec, fresh = self.mem.project.types.get(a["type"]), max(a["created_at"], b["created_at"])
            if (not lo <= sim < hi or (spec and spec.keyed) or (self.seen and fresh <= self.seen)
                    or frozenset((str(a["memory_id"]), str(b["memory_id"]))) in flagged):
                continue
            ans, outs = self.ask(f"Two {a['type']} memories about the same subjects:\nA: {a['content']}\nB: "
                                 f"{b['content']}\nAnswer `contradicts` (and why) or `none`. Check the sources you "
                                 "have; quote them word for word.")
            if ans is None or ans.action != "contradicts":
                continue
            sources = self._ground(ans.quotes, outs, [a["content"], b["content"]])
            if isinstance(sources, str):
                self._drop(f"{a['content']} / {b['content']}", sources)
                continue
            self._flag("contradiction", [a, b], f"#{str(a['memory_id'])[:8]} contradicts #{str(b['memory_id'])[:8]}: "
                                                f"{ans.reason}", sources)

    def promote(self) -> None:
        """The same user fact noted by >= promote_k people becomes a workspace candidate (F14 S7). No model call."""
        types = [n for n, t in self.mem.project.types.items() if not t.scopes or "workspace" in t.scopes]
        groups: list[list[Row]] = []
        for r in _rows(self.mem, self.ws, "status = 'active' AND scope = 'user' AND type = ANY(%s)", [types]):
            if guessed(r):  # F9: a guess is never team memory, however many people guessed it
                continue
            for g in groups:
                head = g[0]
                if (head["type"] == r["type"] and reconcile.subjects(head["entities"], self.iso)
                        == reconcile.subjects(r["entities"], self.iso)
                        and (reconcile.same_text(head["content"], r["content"])
                             or _cos(head["embedding"], r["embedding"]) >= self.mem.settings.reconcile.duplicate)):
                    g.append(r)
                    break
            else:
                groups.append([r])
        for g in groups:
            refs = [{"kind": "memory", "id": str(r["memory_id"])} for r in g]
            if len({r["user_id"] for r in g}) < self.s.promote_k or any(_rows(
                    self.mem, self.ws, "scope = 'workspace' AND evidence @> %s::jsonb", [json.dumps([e])]) for e in refs):
                continue  # too few people, or already proposed (pending, rejected or merged)
            pick = max(g, key=lambda r: (len(r["evidence"]), -r["created_at"].timestamp()))
            evidence: list[Row] = []
            for r, ref in zip(g, refs, strict=True):
                evidence = reconcile.merge_evidence(evidence, [*r["evidence"], ref])
            fields = {k: v for k, v in pick["payload"].items() if not k.startswith("_")}
            res = self.mem._propose(self.ctx, pick["type"], fields, "workspace", pick["entities"], evidence, False, None,
                                    False)
            self.report.drops += res.dropped
            for ev in res.events:  # a MERGE into a team memory already there proposes nothing
                self.counts["promoted" if ev.event == "PENDING" else "promote_merged"] += 1
                self.report.proposals += [ev.id] if ev.event == "PENDING" else []

    def suggest(self) -> None:
        """One reflection per busy subject with something new: a candidate citing >= 2 of its memories (F14 S8)."""
        rows = _rows(self.mem, self.ws, "status = 'active' AND scope = 'workspace'", [])
        subjects = sorted({(e["type"], e["id"]) for r in rows for e in r["entities"] if e["type"] in self.iso})
        for kind, sid in subjects:
            on = [r for r in rows if any((e["type"], e["id"]) == (kind, sid) for e in r["entities"])]
            if len(on) < self.s.suggest_min or (self.seen and all(r["created_at"] <= self.seen for r in on)):
                continue
            short = {str(r["memory_id"])[:8]: r for r in on}
            listing = "\n".join(f"#{k} [{r['type']}] {r['content']}" for k, r in short.items())
            ans, outs = self.ask(f"Memories about {kind} {sid}:\n{listing}\nTypes: {', '.join(self.mem.project.types)}"
                                 "\nIf they show a pattern worth remembering, answer its type and fields and cite at "
                                 "least two #ids (action `new`); else answer `none`.")
            if ans is None or ans.action != "new" or not ans.type:
                continue
            cited = [short[c.strip().lstrip("#")[:8]] for c in ans.cites if c.strip().lstrip("#")[:8] in short]
            sources = self._ground(ans.quotes, outs, [r["content"] for r in on])
            if len({r["memory_id"] for r in cited}) < 2 or isinstance(sources, str):
                self._drop(json.dumps(ans.fields, default=str), sources if isinstance(sources, str)
                           else "ungrounded: a suggestion cites at least two memories")
                continue
            evidence = [{"kind": "memory", "id": str(r["memory_id"])} for r in cited] + sources
            try:
                res = self.mem._propose(self.ctx, ans.type, ans.fields or {}, "workspace", [{"type": kind, "id": sid}],
                                        evidence, False, None, False)
            except ValidationError as exc:
                self._drop(json.dumps(ans.fields, default=str), f"{exc.code}: {exc}")
                continue
            self.report.drops += res.dropped
            for ev in res.events:
                self.report.proposals.append(ev.id)
                self.counts["suggested"] += 1
