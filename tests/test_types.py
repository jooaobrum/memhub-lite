"""Typed writes: direct add, require, keyed types and check_fields (checks C16-C27, C29, C30, C32-C35)."""
from __future__ import annotations

import copy
import textwrap

import psycopg
import pytest
from conftest import MAINTENANCE_F2 as MAINTENANCE

from memhub_lite import Memory, ValidationError

IDS = {"workspace_id": "plant-a", "user_id": "tech-42", "run_id": "import-11-14"}
FIX = {"symptom": "XXX",
       "steps": [{"cause": "DSQPODPO", "action": "IODSQOIDIQ"}, {"cause": "BBBBBB", "action": "9DSIQJDIJ"}],
       "outcome": "solved"}
FIX_CONTENT = "XXX -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ"
KEYS = "model, seal, bearing, coupling, motor, location"


def fix(**changes):
    out = copy.deepcopy(FIX)
    out.update(changes)
    return out


@pytest.fixture
def maint(pool, llm, emb, cfg):
    return Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(MAINTENANCE)})


@pytest.fixture
def mm(maint):
    return maint.scope(**IDS)


def payload_of(dsn, prefix, memory_id):
    with psycopg.connect(dsn) as conn:
        return conn.execute(f"SELECT payload FROM {prefix}_memory WHERE memory_id = %s", (memory_id,)).fetchone()[0]


def raises(call, *named):
    with pytest.raises(ValidationError) as err:
        call()
    msg = str(err.value)
    for n in named:
        assert n in msg, (n, msg)
    return msg


# --- S3 ---------------------------------------------------------------------------------------------------------


def test_direct_add_fix(dsn, prefix, mm):
    res = mm.add(copy.deepcopy(FIX), type="fix", scope="workspace")
    assert [(e.event, e.status, e.type, e.scope, e.content) for e in res.events] == [
        ("PENDING", "candidate", "fix", "workspace", FIX_CONTENT)]
    stored = payload_of(dsn, prefix, res.events[0].id)
    assert stored == FIX
    assert [s["cause"] for s in stored["steps"]] == ["DSQPODPO", "BBBBBB"]


def test_default_scope(mm, pool, llm, emb, cfg):
    assert [(e.scope, e.event) for e in mm.add(fix(), type="fix").events] == [("workspace", "PENDING")]
    ev = mm.add({"key": "shift", "content": "night shift"}, type="profile").events[0]
    assert (ev.scope, ev.event, ev.status) == ("user", "ADD", "active")
    facts = Memory(db=pool, llm=llm, embedder=emb, config=cfg).scope(**IDS)  # fact: "{content}", no scopes
    assert facts.add("a fact").events[0].scope == "user"


def test_default_scope_two_scopes(tmp_path, pool, llm, emb, cfg):
    path = tmp_path / "memory.md"
    path.write_text('---\ntypes:\n  note: {content_template: "{content}", scopes: [workspace, user]}\n---\n')
    m = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(path)}).scope(**IDS)
    ev = m.add("x", type="note").events[0]
    assert (ev.scope, ev.event) == ("user", "ADD")


def test_scope_not_allowed(mm):
    raises(lambda: mm.add(fix(), type="fix", scope="user"), "'user'", "fix")


@pytest.mark.parametrize("steps,named", [
    ([{"cause": "x"}], ("steps", "0", "action")),
    ([{"cause": "x", "action": "y", "note": "z"}], ("note",)),
    ("x", ("steps",)),
    ([{"cause": "x", "action": 5}], ("steps.0.action",)),
])
def test_object_list_rule(steps, named, mm):
    raises(lambda: mm.add(fix(steps=steps), type="fix"), *named)


@pytest.fixture
def tagged(tmp_path, pool, llm, emb, cfg):
    path = tmp_path / "memory.md"
    path.write_text(textwrap.dedent("""\
        ---
        types:
          fault:
            content_template: "{symptom}: codes {codes}[ ({note})]"
            fields: {symptom: str, codes: "list[str]", note: "str?"}
        ---
        """))
    return Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(path)}).scope(**IDS)


def test_str_list_rule(dsn, prefix, tagged):
    ev = tagged.add({"symptom": "trip", "codes": ["E47", "6205"]}, type="fault").events[0]
    assert ev.content == "trip: codes E47, 6205"
    assert payload_of(dsn, prefix, ev.id)["codes"] == ["E47", "6205"]
    raises(lambda: tagged.add({"symptom": "trip", "codes": ["E47", 3]}, type="fault"), "codes")
    raises(lambda: tagged.add({"symptom": "trip", "codes": "E47"}, type="fault"), "codes")


def test_empty_required_values(mm, tagged):
    raises(lambda: mm.add(fix(symptom="  "), type="fix"), "symptom")
    raises(lambda: mm.add(fix(steps=[]), type="fix"), "steps")
    ev = tagged.add({"symptom": "trip", "codes": ["E47"], "note": ""}, type="fault").events[0]
    assert ev.content == "trip: codes E47"


def test_undeclared_field(mm):
    raises(lambda: mm.add(fix(machine="P-101"), type="fix"), "machine")


def test_undeclared_type(mm):
    raises(lambda: mm.add("text"), "'fact'", "fix, machine_fact, profile")
    raises(lambda: mm.add({"content": "x"}, type="nope"), "nope")


@pytest.mark.parametrize("data", ["text", {"content": "text"}])
def test_fact_text_add(data, dsn, prefix, m):
    ev = m.add(data).events[0]
    assert (ev.event, ev.status, ev.type) == ("ADD", "active", "fact")
    assert payload_of(dsn, prefix, ev.id) == {"content": "text"}


@pytest.mark.parametrize("data,kw", [
    (fix(), {"type": "fix", "scope": "user"}),
    (fix(steps=[{"cause": "x"}]), {"type": "fix"}),
    (fix(symptom=" "), {"type": "fix"}),
    (fix(extra="y"), {"type": "fix"}),
    ({"content": "x"}, {"type": "nope"}),
    (fix(outcome="not solved"), {"type": "fix"}),
    ({"key": "vibration", "value": "2.1 mm/s"}, {"type": "machine_fact"}),
])
def test_refused_add_no_embed_no_sql(data, kw, maint, pool, emb):
    mm = maint.scope(**IDS)
    before = pool.checkouts
    with pytest.raises(ValidationError):
        mm.add(data, **kw)
    assert emb.calls == 0
    assert pool.checkouts == before


# --- S4 ---------------------------------------------------------------------------------------------------------


def test_require_match(mm):
    raises(lambda: mm.add(fix(outcome="not solved"), type="fix"), "outcome", "'solved'", "'not solved'")
    raises(lambda: mm.add(fix(outcome="solved?"), type="fix"), "outcome")
    assert mm.add(fix(outcome="Solved"), type="fix").events[0].event == "PENDING"
    # accepted; F4 reconciles it into the same fix just written (same content, same subjects)
    assert mm.add(fix(outcome=" solved "), type="fix").events[0].event == "MERGE"


def test_require_absent_optional(tmp_path, pool, llm, emb, cfg):
    path = tmp_path / "memory.md"
    path.write_text('---\ntypes:\n  fix:\n    content_template: "{symptom}"\n'
                    '    fields: {symptom: str, outcome: "str?"}\n    require: {outcome: solved}\n---\n')
    m = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(path)}).scope(**IDS)
    raises(lambda: m.add({"symptom": "x"}, type="fix"), "outcome")


# --- S5 ---------------------------------------------------------------------------------------------------------


def test_keyed_machine_fact(dsn, prefix, mm):
    ev = mm.add({"key": "seal", "value": "John Crane T21"}, type="machine_fact").events[0]
    assert (ev.event, ev.content) == ("PENDING", "seal: John Crane T21")
    assert payload_of(dsn, prefix, ev.id)["key"] == "seal"
    ev = mm.add({"key": " Seal ", "value": "Flowserve"}, type="machine_fact").events[0]
    assert payload_of(dsn, prefix, ev.id)["key"] == "seal"
    assert ev.content == "seal: Flowserve"


def test_keyed_unknown_or_missing_key(mm):
    raises(lambda: mm.add({"key": "vibration", "value": "2.1 mm/s"}, type="machine_fact"), "vibration", KEYS)
    raises(lambda: mm.add({"value": "2.1 mm/s"}, type="machine_fact"), "key", KEYS)


def test_keyed_content_type(maint):
    assert maint.check_fields("profile", {"key": "shift", "content": "night shift"})["content"] == "night shift"
    raises(lambda: maint.check_fields("profile", {"content": "night shift"}), "key")


# --- S6 ---------------------------------------------------------------------------------------------------------


def test_check_fields_valid_no_side_effects(dsn, prefix, maint, pool, llm, emb):
    before = pool.checkouts
    out = maint.check_fields("fix", copy.deepcopy(FIX))
    assert out == {"content": FIX_CONTENT, "payload": FIX}
    assert (pool.checkouts, emb.calls, llm.calls) == (before, 0, 0)
    ev = maint.scope(**IDS).add(copy.deepcopy(FIX), type="fix").events[0]
    assert (ev.content, payload_of(dsn, prefix, ev.id)) == (out["content"], out["payload"])


@pytest.mark.parametrize("type_,fields", [
    ("fix", fix(steps=[{"cause": "x"}])),
    ("fix", fix(outcome="not solved")),
    ("machine_fact", {"key": "vibration", "value": "2.1 mm/s"}),
])
def test_check_fields_same_message(type_, fields, maint, mm):
    a = raises(lambda: maint.check_fields(type_, copy.deepcopy(fields)))
    b = raises(lambda: mm.add(copy.deepcopy(fields), type=type_))
    assert a == b


def test_check_fields_unscoped_and_scoped(maint, mm):
    assert maint.check_fields("fix", copy.deepcopy(FIX)) == mm.check_fields("fix", copy.deepcopy(FIX))
