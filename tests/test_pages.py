"""F11 page view: one page per subject, sections per type, rebuilt from the database on every read (checks C1-C18).

Rows are seeded through `Store.insert` (`put`) so a test sets status, scope, author, reviewer, evidence, dates and the
memory id; the public calls (`add`, `propose`, `update`, `delete`, `add(infer=True)`) are used where the check is
about them."""
from __future__ import annotations

import hashlib
import re
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from memhub_lite import Memory, NotFound, ValidationError
from memhub_lite.extract import Extraction, messages
from memhub_lite.pages import HOW_TO_READ

PAGES = Path(__file__).parent / "fixtures" / "pages.md"
A = {"workspace_id": "plant-a", "user_id": "tech-42", "run_id": "ticket-881"}


def M(id_):
    return {"type": "machine", "id": id_}


CR32 = {"type": "model", "id": "CR-32"}


@pytest.fixture
def pg(pool, llm, emb, cfg):
    return Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(PAGES)})


@pytest.fixture
def me(pg):
    return pg.scope(**A)


def at(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(hour=12, tzinfo=UTC)


def put(mem, content, *, type="known_issue", scope="workspace", status="active", user="tech-42", ws="plant-a",
        entities=(), payload=None, evidence=(), reviewed_by=None, observed="2026-10-01", created_by=None,
        memory_id=None, version=1, created=None) -> str:
    mid = memory_id or str(uuid.uuid4())
    mem.store.insert(memory_id=mid, version=version, type=type, scope=scope, workspace_id=ws, user_id=user,
                     status=status, content=content, payload=payload or {"content": content},
                     embedding=mem.embedder._vec(content), run_id="seed", agent_id=None, created_by=created_by or user,
                     reviewed_by=reviewed_by, entities=list(entities), areas=[], evidence=list(evidence),
                     observed_at=observed if isinstance(observed, datetime) else at(observed))
    if created is not None:
        with mem.store.tx() as cur:
            cur.execute(mem.store._sql("UPDATE {memory} SET created_at = %s WHERE memory_id = %s AND version = %s"),
                        (at(created), mid, version))
    return mid


def model_fact(mem, machine, model, **kw):
    return put(mem, f"model: {model}", type="machine_fact", entities=[M(machine)],
               payload={"key": "model", "value": model}, **kw)


def lines_of(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if re.match(r"#[0-9a-f]{8,} \[", ln)]


def line_with(text: str, content: str) -> str:
    found = [ln for ln in text.splitlines() if content in ln and ln.startswith("#")]
    assert len(found) == 1, (content, text)
    return found[0]


def short(line: str) -> str:
    return line.split(" ", 1)[0]


def section(text: str, heading: str) -> list[str]:
    rows = text.splitlines()
    i = rows.index(heading)
    out = []
    for ln in rows[i + 1:]:
        if not ln or ln.startswith("## "):
            break
        out.append(ln)
    return out


# --- S1 -------------------------------------------------------------------------------------------------------


def test_team_and_personal_folders(pg):
    put(pg, "anna note on P-101", type="note", scope="user", user="anna", entities=[M("P-101")])
    put(pg, "team issue on P-101", entities=[M("P-101")])
    put(pg, "plant-b issue on P-101", ws="plant-b", entities=[M("P-101")])
    anna = pg.scope(workspace_id="plant-a", user_id="anna", run_id="r")
    personal = anna.render("machine/P-101.md", personal=True).text
    team = anna.render("machine/P-101.md").text
    assert "anna note on P-101" in personal and "team issue on P-101" not in personal
    assert "team issue on P-101" in team and "anna note on P-101" not in team
    assert "plant-b issue" not in team and "plant-b issue" not in personal
    bob = pg.scope(workspace_id="plant-a", user_id="bob", run_id="r")
    with pytest.raises(NotFound):
        bob.render("machine/P-101.md", personal=True)
    assert "anna note" not in bob.render("machine/P-101.md").text


def test_only_active_rows(pg, me):
    p = [M("P-101")]
    put(pg, "row-active", entities=p)
    put(pg, "row-archived", status="archived", entities=p)
    put(pg, "row-rejected", status="rejected", entities=p)
    put(pg, "row-bob-candidate", status="candidate", user="bob", entities=p)
    put(pg, "row-bob-flag", status="flag", user="bob", entities=p)
    page = me.render("machine/P-101.md")
    assert [ln.text for ln in page.lines] == ["row-active"]
    for other in ("row-archived", "row-rejected", "row-bob-candidate", "row-bob-flag"):
        assert other not in page.text
    assert "## Pending review" not in page.text


# --- S2 -------------------------------------------------------------------------------------------------------


def test_page_exists(pg, me):
    put(pg, "on the machine", entities=[M("P-101")])
    put(pg, "on the model", entities=[CR32])
    put(pg, "plant wide", entities=[{"type": "part", "id": "6205"}])
    assert "on the machine" in me.render("machine/P-101.md").text
    assert "on the model" in me.render("model/CR-32.md").text
    assert "plant wide" in me.render("general.md").text


@pytest.mark.parametrize("path", ["part/6205.md", "machine/P-999.md", "readme.md", "machine/P-101",
                                  "machine/P-101.txt", "machine/x/P-101.md", "area/x.md", "machine/P-205.md"])
def test_not_found_paths(pg, me, path):
    put(pg, "on the machine", entities=[M("P-101")])
    put(pg, "a part only", entities=[{"type": "part", "id": "6205"}])
    put(pg, "only pending", status="candidate", entities=[M("P-205")])
    with pytest.raises(NotFound):
        me.render(path)


def test_not_found_paths_general_in_an_empty_folder(pg, me):
    put(pg, "team row", entities=[M("P-101")])
    with pytest.raises(NotFound):
        me.render("general.md", personal=True)


def test_readme(pg, me):
    put(pg, "plant wide", observed="2026-09-01")
    put(pg, "model issue", entities=[CR32], observed="2026-08-20")
    put(pg, "p102 issue", entities=[M("P-102")], observed="2026-10-02")
    model_fact(pg, "P-101", "CR-32", observed="2026-08-20")
    put(pg, "p101 late", entities=[M("P-101")], observed="2026-11-03")
    put(pg, "p101 early", entities=[M("P-101")], observed="2026-10-02")
    put(pg, "cell row", entities=[{"type": "cell", "id": "A-1"}], observed="2026-07-01")
    page = me.render("README.md")
    assert section(page.text, "## Pages") == [  # entity types in memory.md order (cell after model), then ids
        "- machine/P-101.md: 3 memories, last 2026-11-03",
        "- machine/P-102.md: 1 memory, last 2026-10-02",
        "- model/CR-32.md: 1 memory, last 2026-08-20",
        "- cell/A-1.md: 1 memory, last 2026-07-01",
        "- general.md: 1 memory, last 2026-09-01",
    ]
    assert "## From model CR-32" in me.render("machine/P-101.md").text  # the copy exists, and is not counted
    assert "<!-- no pages yet -->" in me.render("README.md", personal=True).text


def test_subject_ids_normalised(pg, me, llm):
    a = me.add({"content": "first on 205"}, type="note", scope="workspace", entities=[M(" p 205")]).events[0].id
    b = me.add({"content": "second on 205"}, type="note", scope="workspace",
               entities=[M("p_205"), {"type": "part", "id": "ab_1"}]).events[0].id
    assert me.get(a).entities == [M("P-205")]
    assert me.get(b).entities == [M("P-205"), {"type": "part", "id": "ab_1"}]
    c = me.propose("known_issue", "proposed on 205", entities=[M("p-205")]).events[0].id
    assert me.history(c)[-1].entities == [M("P-205")]
    chat = [{"role": "user", "content": "pump p-205 hums at night"}]
    mid = messages(chat)[0].id
    llm.queue.append(Extraction.model_validate({"candidates": [{
        "type": "note", "fields": {"content": "p-205 hums at night"},
        "quotes": [{"message_id": mid, "quote": "hums at night"}], "entities": [M("p-205")]}]}))
    d = me.add(chat, infer=True).events[0].id
    assert me.get(d).entities == [M("P-205")]
    put(pg, "legacy lower case", entities=[M("p-205")])
    upper, lower = me.render("machine/P-205.md"), me.render("machine/p_205.md")
    assert upper.path == lower.path == "machine/P-205.md" and upper.stamp == lower.stamp
    assert upper.text.startswith("# Memory: P-205 (plant-a)")
    for text in ("first on 205", "second on 205", "legacy lower case"):
        assert text in upper.text
    hits = me.search("first on 205", filters={"entities": [M("p 205")]})
    assert a in [h.id for h in hits]
    assert {a, b} <= {r.id for r in me.get_all(filters={"entities": [M("p 205")]})}
    assert [r.id for r in me.get_all(filters={"entities": [{"type": "part", "id": "ab_1"}]})] == [b]  # tag as given


# --- S3 -------------------------------------------------------------------------------------------------------


def test_shared_memory_suffixes(pg, me):
    put(pg, "shared fix", entities=[M("P-101"), M("P-102")])
    put(pg, "dryer clogged", entities=[M("P-101"), M("CV-12"), {"type": "machine", "id": "C-2", "role": "cause"}])
    p101, p102 = me.render("machine/P-101.md").text, me.render("machine/P-102.md").text
    cv12, c2 = me.render("machine/CV-12.md").text, me.render("machine/C-2.md").text
    a, b = line_with(p101, "shared fix"), line_with(p101, "dryer clogged")
    assert a.endswith("[added] shared fix · also P-102 (2026-10-01) @tech-42")
    assert line_with(p102, "shared fix") == f"{short(a)} [added] shared fix · also P-101 (2026-10-01) @tech-42"
    assert b.endswith("[added] dryer clogged · cause C-2 · also CV-12 (2026-10-01) @tech-42")
    assert line_with(cv12, "dryer clogged") == f"{short(b)} [added] dryer clogged · cause C-2 · also P-101 (2026-10-01) @tech-42"
    assert line_with(c2, "dryer clogged") == f"{short(b)} [added] dryer clogged · affects CV-12, P-101 (2026-10-01) @tech-42"


# --- S4 -------------------------------------------------------------------------------------------------------


def test_sections_follow_memory_md(pg, me):
    p = [M("P-101")]
    put(pg, "issue late", entities=p, observed="2026-11-03")
    put(pg, "issue early", entities=p, observed="2026-10-02")
    put(pg, "a fix", type="fix", entities=p)
    model_fact(pg, "P-101", "CR-32")
    put(pg, "hot surface", type="safety", entities=p)
    text = me.render("machine/P-101.md").text
    heads = [ln for ln in text.splitlines() if ln.startswith("## ") and ln != "## How to read this"]
    assert heads == ["## Safety", "## Machine fact", "## Fix", "## Known issue"]
    assert "## Note" not in text
    assert [ln.split("] ", 1)[1] for ln in section(text, "## Known issue")] == ["issue early (2026-10-02) @tech-42",
                                                                              "issue late (2026-11-03) @tech-42"]


def test_sections_follow_memory_md_tie_breaks(pg, me):
    p = [M("P-101")]
    put(pg, "made second", entities=p, memory_id="00000000-0000-4000-8000-000000000001", created="2026-10-05")
    put(pg, "made first", entities=p, memory_id="ffffffff-0000-4000-8000-000000000001", created="2026-10-04")
    put(pg, "same time, higher id", entities=p, memory_id="eeeeeeee-0000-4000-8000-000000000001", created="2026-10-06")
    put(pg, "same time, lower id", entities=p, memory_id="dddddddd-0000-4000-8000-000000000001", created="2026-10-06")
    got = [ln.split("] ", 1)[1].rsplit(" (", 1)[0] for ln in section(me.render("machine/P-101.md").text,
                                                                     "## Known issue")]
    assert got == ["made first", "made second", "same time, lower id", "same time, higher id"]


def test_line_format(pg, me):
    late = datetime(2026, 10, 2, 23, 30, tzinfo=timezone(timedelta(hours=-3)))
    mid = put(pg, "Seal   leak\n after   dry run", entities=[M("P-101")], observed=late)
    page = me.render("machine/P-101.md")
    assert lines_of(page.text) == [f"#{uuid.UUID(mid).hex[:8]} [added] Seal leak after dry run (2026-10-03) @tech-42"]


def test_short_ids(pg, me):
    ids = ["aaaaaaaa-a100-4000-8000-000000000000", "aaaaaaaa-a200-4000-8000-000000000000",
           "bbbbbbbb-0000-4000-8000-000000000000"]
    for i, mid in enumerate(ids):
        put(pg, f"row {i}", entities=[M("P-101")], memory_id=mid)
    text = me.render("machine/P-101.md").text
    assert [short(line_with(text, f"row {i}")) for i in range(3)] == ["#aaaaaaaaa1", "#aaaaaaaaa2", "#bbbbbbbb"]


def test_short_ids_ignore_pending_rows(pg, me):
    put(pg, "active row", entities=[M("P-101")], memory_id="cccccccc-1000-4000-8000-000000000000")
    before = me.render("machine/P-101.md")
    put(pg, "waits", status="candidate", entities=[M("P-101")], memory_id="cccccccc-2000-4000-8000-000000000000")
    after = me.render("machine/P-101.md")
    assert lines_of(after.text) == lines_of(before.text) == ["#cccccccc [added] active row (2026-10-01) @tech-42"]
    assert after.stamp == before.stamp and "- [pending] waits." in after.text


def test_tags_by_provenance(pg, me):
    p = [M("P-101")]
    user_q = {"kind": "message", "id": "m1", "quote": "I'm on  night shift", "role": "user"}
    put(pg, "approved row", entities=p, reviewed_by="lead-03", evidence=[user_q])
    put(pg, "inferred row", entities=p, reviewed_by="auto",
        evidence=[{"kind": "message", "id": "m2", "quote": "maybe", "assertion": "inferred"}])
    put(pg, "said row", entities=p, reviewed_by="auto", evidence=[user_q])
    put(pg, "old said row", entities=p, evidence=[{"kind": "message", "id": "m3", "quote": "an older quote"}])
    put(pg, "assistant row", entities=p, reviewed_by="auto",
        evidence=[{"kind": "message", "id": "m4", "quote": "the assistant said", "role": "assistant"}])
    put(pg, "blank reviewer row", entities=p, reviewed_by="",
        evidence=[{"kind": "message", "id": "m5", "quote": "blank reviewer quote", "role": "user"}])
    me.add({"content": "direct row"}, type="note", scope="workspace", entities=p)
    tags = {ln.text: ln.tag for ln in me.render("machine/P-101.md").lines}
    assert tags == {"approved row": "reviewed", "inferred row": "inferred", '"I\'m on night shift"': "said",
                    '"an older quote"': "said", "assistant row": "added", "direct row": "added",
                    '"blank reviewer quote"': "said"}


def test_evidence_role(pg, me, llm):
    chat = [{"role": "user", "content": "I keep the spare seals in cabinet 4"},
            {"role": "assistant", "content": "Cabinet 4 holds the spare seals."}]
    ids = [m.id for m in messages(chat)]
    llm.queue.append(Extraction.model_validate({"candidates": [{
        "type": "note", "fields": {"content": "spare seals are in cabinet 4"},
        "quotes": [{"message_id": ids[0], "quote": "spare seals in cabinet 4"},
                   {"message_id": ids[1], "quote": "Cabinet 4 holds the spare seals"}]}]}))
    mid = me.add(chat, infer=True).events[0].id
    assert [(e["id"], e["role"]) for e in me.get(mid).evidence] == [(ids[0], "user"), (ids[1], "assistant")]


def test_header(pg, me, pool, llm, emb, cfg):
    model_fact(pg, "P-101", "CR-32")
    put(pg, "plant wide")
    rows = me.render("machine/P-101.md").text.splitlines()
    assert rows[0] == "# Memory: P-101 (plant-a)"
    assert re.fullmatch(r"<!-- memhub · rendered \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ · stamp [0-9a-f]{12} · read-only view, "
                        r"rebuilt from the database -->", rows[1])
    assert rows[2:5] == ["model: CR-32 → model/CR-32.md", "", "## How to read this"]
    assert "Removing it here takes only P-101 off it." in rows[11]
    assert me.render("general.md").text.startswith("# Memory: general (plant-a)\n")
    assert me.render("README.md", personal=True).text.startswith("# Memory (tech-42)\n")


# --- S5 -------------------------------------------------------------------------------------------------------


def test_from_model(pg, me):
    model_fact(pg, "P-101", "CR-32")
    model_fact(pg, "P-102", "CR-32")
    nut = put(pg, "impeller nut loosens", entities=[CR32], reviewed_by="lead-03")
    put(pg, "seal on unit and model", entities=[M("P-101"), CR32])
    for machine in ("P-101", "P-102"):
        text = me.render(f"machine/{machine}.md").text
        heads = [ln for ln in text.splitlines() if ln.startswith("## ")]
        assert heads.index("## From model CR-32 (shared by 2 units)") > heads.index("## Machine fact")
        got = section(text, "## From model CR-32 (shared by 2 units)")
        assert got[0] == f"#{uuid.UUID(nut).hex[:8]} [reviewed] impeller nut loosens (2026-10-01) @tech-42"
        assert text.count("seal on unit and model") == 1
    model_fact(pg, "P-103", "CR-99")
    text = me.render("machine/P-103.md").text
    assert "model: CR-99 → model/CR-99.md" in text and "## From model" not in text
    model_fact(pg, "Q-1", "CR-50", ws="plant-b")
    put(pg, "cr-50 issue", entities=[{"type": "model", "id": "CR-50"}], ws="plant-b")
    b = pg.scope(workspace_id="plant-b", user_id="tech-42", run_id="r")
    assert "## From model CR-50 (shared by 1 unit)" in b.render("machine/Q-1.md").text


def test_model_page_units(pg, me):
    model_fact(pg, "P-102", "CR-32")
    model_fact(pg, "P-101", "CR-32")
    put(pg, "impeller nut loosens", entities=[CR32])
    assert me.render("model/CR-32.md").text.splitlines()[2] == "units: P-101, P-102"


# --- S6 -------------------------------------------------------------------------------------------------------


def test_pending_section(pg, me):
    p = [M("P-101")]
    put(pg, "active row", entities=p)
    x = put(pg, "X.", entities=p)
    put(pg, "Coupling misaligned after motor swap.", type="fix", status="candidate", entities=p, created="2026-11-22")
    put(pg, "Line nobody said", status="flag", entities=p, created="2026-11-23")
    put(pg, "X.", status="candidate", entities=p, memory_id=x, version=2, created="2026-11-24",
        payload={"content": "X.", "_action": "archive"}, created_by="user:tech-42")
    put(pg, "bob waits", status="candidate", user="bob", entities=p, created="2026-11-20")
    put(pg, "p102 waits", status="candidate", entities=[M("P-102")], created="2026-11-21")
    put(pg, "p103 row", entities=[M("P-103")])
    text = me.render("machine/P-101.md").text
    assert section(text, "## Pending review (yours, not usable yet)") == [
        "- [pending] Coupling misaligned after motor swap. Proposed 2026-11-22.",
        "- [flag] Line nobody said. Noted 2026-11-23.",
        f"- [pending] archive {short(line_with(text, 'X.'))}: X. Proposed 2026-11-24.",
    ]
    assert "bob waits" not in text and "p102 waits" not in text
    assert "## Pending review" not in me.render("machine/P-103.md").text


def test_pending_section_on_general(pg, me):
    put(pg, "plant wide")
    put(pg, "general waits", status="candidate", created="2026-11-22")
    put(pg, "p101 waits", status="candidate", entities=[M("P-101")], created="2026-11-22")
    text = me.render("general.md").text
    assert section(text, "## Pending review (yours, not usable yet)") == ["- [pending] general waits. Proposed 2026-11-22."]


def test_stamp(pg, me):
    approver = pg.scope(**A, roles=["approver"])
    model_fact(pg, "P-101", "CR-32")
    note = me.add({"content": "first note"}, type="note", scope="workspace", entities=[M("P-101")]).events[0].id
    page = me.render("machine/P-101.md")
    assert page.stamp == hashlib.sha256("\n".join(lines_of(page.text)).encode()).hexdigest()[:12]
    assert me.render("machine/P-101.md").stamp == page.stamp  # another render time
    put(pg, "waits for review", status="candidate", entities=[M("P-101")])
    assert me.render("machine/P-101.md").stamp == page.stamp  # a pending row is not a memory line
    stamps = [page.stamp]
    put(pg, "another line", entities=[M("P-101")])
    stamps.append(me.render("machine/P-101.md").stamp)
    approver.update(note, "first note, edited")
    stamps.append(me.render("machine/P-101.md").stamp)
    approver.delete(note)
    stamps.append(me.render("machine/P-101.md").stamp)
    put(pg, "a model line", entities=[CR32])
    stamps.append(me.render("machine/P-101.md").stamp)
    assert len(set(stamps)) == 5


def test_sample_machine_page(pg):
    """The issue #11 sample page, plus the `model` fact line the sample leaves out of its Machine fact section."""
    p101 = M("P-101")
    def uid(prefix): return f"{prefix}-0000-4000-8000-000000000000"
    ws = {"ws": "plant-7", "user": "anna"}
    put(pg, "Hot surface: let it cool 30 min before opening the seal housing", type="safety", entities=[p101],
        reviewed_by="lead-03", observed="2026-09-12", memory_id=uid("5b2e7710"), **ws)
    model_fact(pg, "P-101", "CR-32", observed="2026-08-01", memory_id=uid("9d000001"), **ws)
    for unit in ("P-102", "P-103", "P-104"):
        model_fact(pg, unit, "CR-32", **ws)
    put(pg, "seal: John Crane 2100", type="machine_fact", entities=[p101], observed="2026-09-30",
        payload={"key": "seal", "value": "John Crane 2100"}, memory_id=uid("a10c55e2"), **ws)
    put(pg, "Seal leak after dry run (E47) -> replace seal, fit low-level cutout", type="fix",
        entities=[p101, M("P-102")], reviewed_by="lead-03", observed="2026-10-02", memory_id=uid("3f9a21c0"), **ws)
    put(pg, "Low discharge pressure -> C-2 dryer clogged: replace cartridge", type="fix",
        entities=[p101, {"type": "machine", "id": "C-2", "role": "cause"}, M("CV-12")], reviewed_by="lead-03",
        observed="2026-11-03", memory_id=uid("e2093b17"), **ws)
    put(pg, "Impeller nut loosens after ~2000 h: re-torque at each PM (watch)", entities=[CR32],
        reviewed_by="lead-03", observed="2026-08-20", memory_id=uid("7c41d0aa"), **ws)
    put(pg, "Coupling misaligned after motor swap", type="fix", status="candidate", entities=[p101],
        created="2026-11-22", **ws)
    memory = [
        "#5b2e7710 [reviewed] Hot surface: let it cool 30 min before opening the seal housing (2026-09-12) @anna",
        "#9d000001 [added] model: CR-32 (2026-08-01) @anna",
        "#a10c55e2 [added] seal: John Crane 2100 (2026-09-30) @anna",
        ("#3f9a21c0 [reviewed] Seal leak after dry run (E47) -> replace seal, fit low-level cutout · also P-102 "
        "(2026-10-02) @anna"),
        ("#e2093b17 [reviewed] Low discharge pressure -> C-2 dryer clogged: replace cartridge · cause C-2 · also CV-12 "
        "(2026-11-03) @anna"),
        "#7c41d0aa [reviewed] Impeller nut loosens after ~2000 h: re-torque at each PM (watch) (2026-08-20) @anna",
    ]
    stamp = hashlib.sha256("\n".join(memory).encode()).hexdigest()[:12]
    expected = "\n".join([
        "# Memory: P-101 (plant-7)",
        f"<!-- memhub · rendered T · stamp {stamp} · read-only view, rebuilt from the database -->",
        "model: CR-32 → model/CR-32.md",
        "",
        HOW_TO_READ.format(subject="P-101"),
        "",
        "## Safety", memory[0],
        "## Machine fact", memory[1], memory[2],
        "## Fix", memory[3], memory[4],
        "",
        "## From model CR-32 (shared by 4 units)", memory[5],
        "",
        "## Pending review (yours, not usable yet)",
        "- [pending] Coupling misaligned after motor swap. Proposed 2026-11-22.",
    ]) + "\n"
    page = pg.scope(workspace_id="plant-7", user_id="anna", run_id="r").render("machine/P-101.md")
    assert re.sub(r"rendered \S+ ·", "rendered T ·", page.text) == expected
    assert page.stamp == stamp


# --- S7 -------------------------------------------------------------------------------------------------------


def test_render_inputs(pg, me, pool):
    with pytest.raises(ValidationError):
        me.render(5)
    with pytest.raises(ValidationError):
        me.render("general.md", personal="yes")
    before = pool.checkouts
    with pytest.raises(ValidationError):
        pg.render("general.md", workspace_id="plant-a", user_id="tech-42")
    assert pool.checkouts == before


def test_render_reads_only(pg, me, llm, emb):
    model_fact(pg, "P-101", "CR-32")
    put(pg, "issue", entities=[M("P-101"), CR32])
    put(pg, "plant wide")
    put(pg, "mine waits", status="candidate", entities=[M("P-101")])
    count = "SELECT count(*) AS n, max(created_at) AS t FROM {memory}"
    with pg.store.tx() as cur:
        cur.execute(pg.store._sql(count))
        before = cur.fetchone()
    calls, invokes = emb.calls, llm.invokes
    readme = me.render("README.md").text
    for path in re.findall(r"^- (\S+\.md):", readme, re.MULTILINE):
        me.render(path)
    me.render("README.md", personal=True)
    with pg.store.tx() as cur:
        cur.execute(pg.store._sql(count))
        assert cur.fetchone() == before
    assert (emb.calls, llm.invokes) == (calls, invokes)
