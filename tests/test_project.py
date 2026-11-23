"""memory.md: loading the file and declaring types (checks C1-C15, C28, C31, C36)."""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest
import yaml
from conftest import MAINTENANCE

from memhub_lite import ConfigError, Memory, ValidationError

ROOT = Path(__file__).resolve().parents[1]


def md(tmp_path, front: str, body: str = "Prompt.", name: str = "memory.md") -> Path:
    path = tmp_path / name
    path.write_text(f"---\n{textwrap.dedent(front).strip()}\n---\n{body}\n", encoding="utf-8")
    return path


@pytest.fixture
def build(pool, llm, emb, cfg):
    def make(path, **extra):
        return Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": str(path), **extra})
    return make


def refused(build, path, *named, **extra):
    with pytest.raises(ConfigError) as err:
        build(path, **extra)
    msg = str(err.value)
    for n in named:
        assert n in msg, (n, msg)
    return msg


def types(tmp_path, spec: str) -> Path:
    return md(tmp_path, "types:\n" + textwrap.indent(textwrap.dedent(spec).strip(), "  "))


# --- S1 ---------------------------------------------------------------------------------------------------------


def test_maintenance_file_loads(build):
    p = build(MAINTENANCE).project
    # #13: page-section order, no areas
    assert list(p.types) == ["safety", "machine_fact", "known_issue", "fault_code", "fix", "profile", "note"]
    assert p.entities == {"machine": {"isolate": True, "require_filter": False},
                          "model": {"isolate": True, "require_filter": False},
                          "line": {"isolate": False, "require_filter": False},
                          "part": {"isolate": False, "require_filter": False}}
    assert p.areas == {}
    assert p.prompt.startswith("Maintenance assistant.") and "---" not in p.prompt and "types:" not in p.prompt
    for mode in ("leak", "vibration/noise", "overheating", "won't start/trips", "low output", "alarm", "other"):
        assert mode in p.prompt


def test_memory_path_resolution(tmp_path, monkeypatch, pool, llm, emb, cfg):
    monkeypatch.delenv("MEMHUB_MEMORY")
    folder = tmp_path / "cfg"
    folder.mkdir()
    md(folder, 'types:\n  in_cfg: "{content}"')
    (folder / "memhub.yaml").write_text("memory: ./memory.md\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    md(elsewhere, 'types:\n  in_cwd: "{content}"')
    md(elsewhere, 'types:\n  from_code: "{content}"', name="m.md")
    monkeypatch.chdir(elsewhere)
    from_yaml = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "config_file": str(folder / "memhub.yaml")})
    assert set(from_yaml.project.types) == {"in_cfg"}
    from_code = Memory(db=pool, llm=llm, embedder=emb, config={**cfg, "memory": "m.md"})
    assert set(from_code.project.types) == {"from_code"}
    assert Memory(db=pool, llm=llm, embedder=emb, config=cfg).project.types.keys() == {"in_cwd"}  # default ./memory.md


def test_missing_memory_file(tmp_path, pool, build):
    before = pool.checkouts
    refused(build, tmp_path / "nope.md", str((tmp_path / "nope.md").resolve()))
    assert pool.checkouts == before


@pytest.mark.parametrize("text", ["---\ntypes: {}\n---\nbody\n", "---\ntypes:\n---\nbody\n", "Only a body.\n"])
def test_no_types_refused(text, tmp_path, build):
    path = tmp_path / "memory.md"
    path.write_text(text)
    refused(build, path, str(path), "declares no types")


@pytest.mark.parametrize("key", ["db", "type"])
def test_unknown_frontmatter_key(key, tmp_path, build):
    path = md(tmp_path, f'types:\n  fact: "{{content}}"\n{key}: x')
    refused(build, path, repr(key), "types, areas, entities, strict, review")


@pytest.mark.parametrize("text", ["---\ntypes:\n  fact: x\nno end\n", "---\ntypes: [unclosed\n---\n", "---\n- a\n- b\n---\n"])
def test_broken_frontmatter(text, tmp_path, build):
    path = tmp_path / "memory.md"
    path.write_text(text)
    refused(build, path, str(path))


def test_review_from_memory_file(tmp_path, monkeypatch, build):
    path = md(tmp_path, 'review: all\ntypes:\n  fact: "{content}"')
    assert build(path).settings.review == "all"
    yaml_file = tmp_path / "memhub.yaml"
    yaml_file.write_text("review: none\n")
    refused(build, path, "memhub.yaml", "memory.md", config_file=str(yaml_file))
    assert build(path, review="none").settings.review == "none"
    monkeypatch.setenv("MEMHUB_REVIEW", "workspace")
    assert build(path).settings.review == "workspace"


@pytest.mark.parametrize("front,named", [
    ("entities: {machine: isolated}", "entities.machine"),
    ("areas: {pumps: 3}", "areas.pumps"),
    ('strict: "yes"', "strict"),
    ("review: sometimes", "review"),
])
def test_frontmatter_value_rules_refused(front, named, tmp_path, build):
    refused(build, md(tmp_path, f'types:\n  fact: "{{content}}"\n{front}'), named)


def test_frontmatter_value_rules_accepted(tmp_path, build):
    p = build(md(tmp_path, 'types:\n  fact: "{content}"\nentities:\n  part: tag\n'
                           "  patient: {isolate: false, require_filter: true}")).project
    assert p.entities == {"part": {"isolate": False, "require_filter": False},
                          "patient": {"isolate": False, "require_filter": True}}


# --- S2 ---------------------------------------------------------------------------------------------------------


def test_template_type(tmp_path, build):
    mem = build(types(tmp_path, 'sighting: "Saw {species}[ ({count:int?})]"'))
    assert mem.check_fields("sighting", {"species": "hawk", "count": 3})["content"] == "Saw hawk (3)"
    assert mem.check_fields("sighting", {"species": "hawk"})["content"] == "Saw hawk"
    with pytest.raises(ValidationError, match="count"):
        mem.check_fields("sighting", {"species": "hawk", "count": "x"})
    with pytest.raises(ValidationError, match="species"):
        mem.check_fields("sighting", {})


def test_long_form_fields_and_template(tmp_path, build):
    mem = build(types(tmp_path, """
        part:
          content_template: "{name}"
          fields: {name: str, torque: "int?"}
    """))
    assert mem.check_fields("part", {"name": "6205", "torque": 45})["payload"] == {"name": "6205", "torque": 45}
    with pytest.raises(ValidationError, match="color"):
        mem.check_fields("part", {"name": "6205", "color": "red"})
    refused(build, types(tmp_path, """
        part:
          content_template: "{name} at {torque}"
          fields: {name: str}
    """), "torque", "part")


def test_content_only_type(tmp_path, build):
    mem = build(types(tmp_path, "note: {review: false}"))
    assert mem.check_fields("note", {"content": "x"}) == {"content": "x", "payload": {"content": "x"}}
    with pytest.raises(ValidationError, match="other"):
        mem.check_fields("note", {"content": "x", "other": "y"})


def test_fields_without_template(tmp_path, build):
    refused(build, types(tmp_path, "part: {fields: {part: str}}"), "part", "content_template")
    mem = build(types(tmp_path, 'part: {fields: {content: str, part: "str?"}}'))
    assert mem.check_fields("part", {"content": "the 6205", "part": "6205"})["content"] == "the 6205"


@pytest.mark.parametrize("option", ['class: "pkg:Cls"', "ttl: 30d", "strict_keys: false"])
def test_unknown_type_option(option, tmp_path, build):
    refused(build, types(tmp_path, f'fix: {{content_template: "{{a}}", {option}}}'), option.split(":")[0], "fix")


@pytest.mark.parametrize("ftype", ["dict", "list[list[str]]", "list[{a: dict}]"])
def test_unknown_field_type_refused(ftype, tmp_path, build):
    refused(build, types(tmp_path, f'rec: {{fields: {{content: str, odd: "{ftype}"}}}}'), "odd", "rec", "list[str]")


def test_unknown_field_type_accepted(tmp_path, build):
    mem = build(types(tmp_path, """
        rec:
          content_template: "{items} / {ratio} / {ok}"
          fields: {items: "list[{a, b: int?}]", ratio: float, ok: bool}
    """))
    out = mem.check_fields("rec", {"items": [{"a": "x", "b": 2}, {"a": "y"}], "ratio": 0.5, "ok": True})
    assert out["content"] == "x -> 2; y / 0.5 / True"
    assert out["payload"]["items"] == [{"a": "x", "b": 2}, {"a": "y"}]


@pytest.mark.parametrize("option,named", [
    ('review: "yes"', "t.review"),
    ("scopes: []", "t.scopes"),
    ("scopes: [team]", "t.scopes"),
    ("area: maybe", "t.area"),
    ('keyed: "yes"', "t.keyed"),
])
def test_option_value_rules(option, named, tmp_path, build):
    refused(build, types(tmp_path, f't: {{content_template: "{{a}}", {option}}}'), named)


# --- S4 / S5 configuration ----------------------------------------------------------------------------------------


def test_require_undeclared_field(tmp_path, build):
    refused(build, types(tmp_path, 'fix: {content_template: "{symptom}", require: {outcome: solved}}'),
            "outcome", "fix")


@pytest.mark.parametrize("fields,require,named", [
    ("{code: str}", "{code: 123}", "t.require.code"),
    ("{ok: str}", "{ok: yes}", "t.require.ok"),
    ("{n: int}", "{n: 1.5}", "t.require.n"),
    ('{tags: "list[str]"}', "{tags: a}", "t.require.tags"),
])
def test_require_value_type_refused(fields, require, named, tmp_path, build):
    refused(build, types(tmp_path, f't: {{content_template: "x", fields: {fields}, require: {require}}}'), named)


def test_require_value_type_accepted(tmp_path, build):
    mem = build(types(tmp_path, """
        t:
          content_template: "{code}"
          fields: {code: str, ok: bool, n: int, r: float}
          require: {code: "123", ok: true, n: 2, r: 1}
    """))
    assert mem.check_fields("t", {"code": "123", "ok": True, "n": 2, "r": 1.0})["content"] == "123"


@pytest.mark.parametrize("spec", [
    'mf: {content_template: "{key}: {value}", keyed: true}',
    'mf: {content_template: "{key}: {value}", keys: {seal: s}}',
    'mf: {fields: {content: str, key: int}, keyed: true, keys: {seal: s}}',
])
def test_keyed_config_rules(spec, tmp_path, build):
    refused(build, types(tmp_path, spec), "mf")


# --- S7 ---------------------------------------------------------------------------------------------------------


def test_maintenance_example_shipped():
    assert MAINTENANCE == ROOT / "examples" / "maintenance" / "memory.md"
    assert MAINTENANCE.is_file()
    front = yaml.safe_load(MAINTENANCE.read_text().split("---")[1])
    mf = front["types"]["machine_fact"]
    assert mf["keyed"] is True and mf["content_template"] == "{key}: {value}"
    assert list(mf["keys"]) == ["model", "seal", "bearing", "coupling", "motor", "lubricant", "location"]
    assert mf["scopes"] == ["workspace"]
