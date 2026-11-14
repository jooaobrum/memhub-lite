# F2: Project-defined memory - checks

Mutations: 3
Build: `uv run ruff check src tests`; `uv run python -m compileall -q src`
Plan: `.specs/features/project-defined-memory/plan.md`

37 checks in 7 slices · 5 one-way doors · 0 open

## Checks

### S1 - The project's memory.md loads

**C1** - `Memory(...)` on `examples/maintenance/memory.md` holds types `fix`, `machine_fact`, `profile`; entities `machine` and `model` isolated and `part` a tag; areas `pumps` and `compressors` with their descriptions; `strict == True`; and a prompt that starts with `Maintenance assistant.` and contains no `---` (AC 1)
Proof: `uv run pytest tests/test_project.py -k "maintenance_file_loads"`

**C2** - A relative `memory:` set in a memhub.yaml in a temp folder `cfg` loads `cfg/memory.md` while the cwd is elsewhere, and `config={"memory": "m.md"}` loads `m.md` from the cwd (AC 2)
Proof: `uv run pytest tests/test_project.py -k "memory_path_resolution"`

**C3** - A missing memory file makes `Memory(...)` raise `ConfigError` naming the resolved absolute path, with 0 pool checkouts (AC 3)
Proof: `uv run pytest tests/test_project.py -k "missing_memory_file"`

**C4** - `types: {}`, `types:` with no value, and a file with only a body each raise `ConfigError` naming the file and saying it declares no types (AC 4)
Proof: `uv run pytest tests/test_project.py -k "no_types_refused"`

**C5** - Frontmatter keys `db` and `type` each raise `ConfigError` naming the key and listing `types, areas, entities, strict, review` (AC 5)
Proof: `uv run pytest tests/test_project.py -k "unknown_frontmatter_key"`

**C6** - An unclosed frontmatter, invalid YAML and a frontmatter that is a list each raise `ConfigError` naming the file (AC 6)
Proof: `uv run pytest tests/test_project.py -k "broken_frontmatter"`

**C7** - `review` in both memhub.yaml and memory.md raises `ConfigError` naming both files; in memory.md only it sets `settings.review`; `MEMHUB_REVIEW` and `config={"review": ...}` each override it (AC 7)
Proof: `uv run pytest tests/test_project.py -k "review_from_memory_file"`

**C8** - `entities: {machine: isolated}` raises `ConfigError` naming `entities.machine`; an area whose description is a number, `strict: "yes"` and `review: sometimes` each raise naming the key; `part: tag` and `{isolate: false, require_filter: true}` are accepted (AC 8)
Proof: `uv run pytest tests/test_project.py -k "frontmatter_value_rules"`

### S2 - A type is a template or a long form

**C9** - `sighting: "Saw {species}[ ({count:int?})]"`: `{species: "hawk", count: 3}` renders `Saw hawk (3)`, `{species: "hawk"}` renders `Saw hawk`, `count: "x"` raises `ValidationError` naming `count`, `{}` raises naming `species` (AC 9)
Proof: `uv run pytest tests/test_project.py -k "template_type"`

**C10** - A long form's fields are exactly its `fields:` (a key only in the template is refused at check time as undeclared), and a template placeholder missing from `fields:` raises `ConfigError` naming the placeholder and the type (AC 10)
Proof: `uv run pytest tests/test_project.py -k "long_form_fields_and_template"`

**C11** - `note: {review: false}` has the single field `content`: `check_fields("note", {"content": "x"})` returns `{"content": "x", "payload": {"content": "x"}}`, and any other field is refused (AC 11)
Proof: `uv run pytest tests/test_project.py -k "content_only_type"`

**C12** - `{fields: {part: str}}` with no template raises `ConfigError` naming the type and `content_template`; `{fields: {content: str, part: "str?"}}` is accepted and its content is the `content` field (AC 12)
Proof: `uv run pytest tests/test_project.py -k "fields_without_template"`

**C13** - Long-form options `class`, `ttl` and `strict_keys` each raise `ConfigError` naming the option and the type (AC 13)
Proof: `uv run pytest tests/test_project.py -k "unknown_type_option"`

**C14** - Field types `dict`, `list[list[str]]` and `list[{a: dict}]` each raise `ConfigError` naming the field, the type and the allowed types; `list[{a, b: int?}]` is accepted (AC 14)
Proof: `uv run pytest tests/test_project.py -k "unknown_field_type"`

**C15** - `review: "yes"`, `scopes: []`, `scopes: [team]`, `area: maybe` and `keyed: "yes"` each raise `ConfigError` naming `<type>.<option>` (AC 15)
Proof: `uv run pytest tests/test_project.py -k "option_value_rules"`

### S3 - Direct add of a fix with steps

**C16** - The PRD fix added with `type="fix", scope="workspace"` returns one event `PENDING` / `candidate` / `fix` / `workspace` with content `XXX -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ`, and the stored payload equals the input dict with the steps in order (AC 16)
Proof: `uv run pytest tests/test_types.py -k "direct_add_fix"`

**C17** - With no `scope`, the fix is written `workspace` / `PENDING`, a `profile` `user` / `ADD` / `active`, a `fact` with no `scopes` `user`, and a type with `scopes: [workspace, user]` `user` / `ADD` (AC 17)
Proof: `uv run pytest tests/test_types.py -k "default_scope"`

**C18** - The fix with `scope="user"` raises `ValidationError` naming `user` and `fix` (AC 18)
Proof: `uv run pytest tests/test_types.py -k "scope_not_allowed"`

**C19** - `steps: [{"cause": "x"}]` raises naming `steps`, `0` and `action`; an extra `note` raises naming `note`; `steps: "x"` raises naming `steps`; an `action` of `5` raises naming `steps.0.action` (AC 19)
Proof: `uv run pytest tests/test_types.py -k "object_list_rule"`

**C20** - A `list[str]` field `["E47", "6205"]` is stored as a list and rendered `E47, 6205`; `["E47", 3]` and `"E47"` each raise naming the field (AC 20)
Proof: `uv run pytest tests/test_types.py -k "str_list_rule"`

**C21** - `symptom: "  "` and `steps: []` each raise naming the field; an optional field given `""` is accepted and its `[...]` section is left out (AC 21)
Proof: `uv run pytest tests/test_types.py -k "empty_required_values"`

**C22** - A field the type does not declare raises `ValidationError` naming it (AC 22)
Proof: `uv run pytest tests/test_types.py -k "undeclared_field"`

**C23** - `add("text")` against the maintenance file raises `ValidationError` naming `fact` and listing `fix, machine_fact, profile`; `type="nope"` names `nope` (AC 23)
Proof: `uv run pytest tests/test_types.py -k "undeclared_type"`

**C24** - With `fact: "{content}"`, `add("text")` and `add({"content": "text"})` each return one `ADD` / `active` event of type `fact` with payload `{"content": "text"}` (AC 24)
Proof: `uv run pytest tests/test_types.py -k "fact_text_add"`

**C25** - Every refusal of S3, S4 and S5 (wrong scope, bad step, empty symptom, extra field, unknown type, `outcome: "not solved"`, `key: "vibration"`) leaves 0 `embed_query` calls and 0 pool checkouts (AC 25)
Proof: `uv run pytest tests/test_types.py -k "refused_add_no_embed_no_sql"`

### S4 - A fix that did not solve the issue is refused

**C26** - `outcome: "not solved"` raises `ValidationError` naming `outcome`, `solved` and `not solved`; `"Solved"` and `" solved "` are accepted; `"solved?"` raises (AC 26)
Proof: `uv run pytest tests/test_types.py -k "require_match"`

**C27** - A `require`d optional field that is absent raises `ValidationError` naming it (AC 27)
Proof: `uv run pytest tests/test_types.py -k "require_absent_optional"`

**C28** - `require` naming a field the type does not declare raises `ConfigError` naming the field and the type (AC 28)
Proof: `uv run pytest tests/test_project.py -k "require_undeclared_field"`

**C37** - A `require` value whose YAML type does not fit its field raises `ConfigError` naming `<type>.require.<field>`: `123` on a `str`, `yes` (a YAML boolean) on a `str`, `1.5` on an `int`, any value on a `list[str]`; `"123"` on `str`, `true` on `bool`, `2` on `int` and `1` on `float` are accepted and match (AC 37, Verifier finding 2)
Proof: `uv run pytest tests/test_project.py -k "require_value_type"`

### S5 - machine_fact is keyed

**C29** - `add({"key": "seal", "value": "John Crane T21"}, type="machine_fact")` returns one `PENDING` event with content `seal: John Crane T21` and payload `key == "seal"`; `"key": " Seal "` is stored as `"seal"` (AC 29)
Proof: `uv run pytest tests/test_types.py -k "keyed_machine_fact"`

**C30** - `key: "vibration"` and a missing `key` each raise `ValidationError` naming the key and listing `model, seal, bearing, coupling, motor, location` (AC 30)
Proof: `uv run pytest tests/test_types.py -k "keyed_unknown_or_missing_key"`

**C31** - `keyed: true` with no `keys`, `keys` without `keyed: true`, and a keyed type declaring `key: int` each raise `ConfigError` naming the type (AC 31)
Proof: `uv run pytest tests/test_project.py -k "keyed_config_rules"`

**C32** - A keyed type with no fields (`profile`) has fields `key` and `content`: `{"key": "shift", "content": "night shift"}` renders `night shift`; `{"content": "night shift"}` raises naming `key` (AC 32)
Proof: `uv run pytest tests/test_types.py -k "keyed_content_type"`

### S6 - check_fields validates without saving

**C33** - `check_fields("fix", <the PRD fix>)` returns `{"content": "XXX -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ", "payload": <the fix>}` equal to what `add` stores, with 0 pool checkouts, 0 `embed_query` calls and 0 chat calls (AC 33)
Proof: `uv run pytest tests/test_types.py -k "check_fields_valid_no_side_effects"`

**C34** - For a missing `action`, `outcome: "not solved"` and `key: "vibration"`, `check_fields` and `add` raise `ValidationError` with identical messages (AC 34)
Proof: `uv run pytest tests/test_types.py -k "check_fields_same_message"`

**C35** - `Memory.check_fields(type, fields)` with no ids and `scope(...).check_fields(type, fields)` return the same result (AC 35)
Proof: `uv run pytest tests/test_types.py -k "check_fields_unscoped_and_scoped"`

### S7 - The maintenance example ships

**C36** - `examples/maintenance/memory.md` exists; its `machine_fact` is keyed with template `{key}: {value}`, keys `model, seal, bearing, coupling, motor, location` and `scopes: [workspace]`; and the test constant `MAINTENANCE` used by C1, C16, C23, C29, C30 is that path (AC 36)
Proof: `uv run pytest tests/test_project.py -k "maintenance_example_shipped"`

## Coverage

| Set (size) | Member -> proof | Unproven |
| --- | --- | --- |
| Landing doors (5) | 1 memory.md format C1 C5 C13 · 2 field grammar C9 C14 C19 C20 · 3 rendering C9 C16 C20 C21 · 4 keyed C29 C30 C31 C32 · 5 public API C17 C33 C35 | - |
| frontmatter keys (5) | `types` C1 C4 · `areas` C1 C8 · `entities` C1 C8 · `strict` C1 C8 · `review` C7 C8 | - |
| long-form options (8) | `fields` C10 C12 · `content_template` C10 · `review` C15 · `scopes` C15 C17 C18 · `keyed` C15 C31 · `keys` C31 C30 · `area` C15 · `require` C26 C28 C37 | - |
| field types, door 2 (8) | `str` C9 · `int` C9 · `float` C14 · `bool` C14 · `list[str]` C20 · `list[int]` C20 · `list[{...}]` C19 · `list[{a, b}]` shorthand C14 | - |
| entity modes (3) | `isolate` C1 · `tag` C1 C8 · mapping C8 | - |
| memory path origins (3) | yaml-relative C2 · code/cwd C2 · default `./memory.md` via harness env C3 | - |
| `review` sources (4) | memory.md only C7 · both files C7 · env over C7 · code over C7 | - |
| scope resolution, AC 17 (4) | one scope listed C17 · `profile` user C17 · no `scopes` C17 · two scopes C17 | - |
| require examples, AC 26 (4) | `not solved` C26 · `Solved` C26 · ` solved ` C26 · `solved?` C26 | - |
| key examples, AC 29/30 (4) | `seal` C29 · ` Seal ` C29 · `vibration` C30 · missing C30 | - |
| refusals before embed/SQL, C25 (7) | wrong scope C25 · bad step C25 · empty symptom C25 · extra field C25 · unknown type C25 · not solved C25 · unknown key C25 | - |
| `check_fields` paths (2) | unscoped C35 · scoped C35 | - |
| startup config: memory.md for tests (2 assemblies) | conftest autouse `MEMHUB_MEMORY` C24 · packaging subprocess inherits it (F1 C2 still green) | - |

- Claims naming a refusal (C3-C8, C10, C12-C15, C18-C23, C26-C28, C30-C32, C34) assert the error type and each named value
- `float` and `bool` scalars are exercised in C14's accepted grammar test, which validates and renders one value of each

## Swept

- validation: C9, C14, C19, C20, C21, C22, C26, C30
- failure modes: C3, C4, C6, C25
- idempotency: n/a - `check_fields` writes nothing; `add` idempotency is F4 reconcile
- authorization: n/a - roles are F6; `scopes` refusal C18
- concurrency: n/a - memory.md is read once per `Memory` and held read-only
- data lifecycle: C16 (payload stored as given), C24 (F1 rows still valid)
- dependency failure: n/a - no external call added; the embedder is unchanged from F1
- state transitions: C17 (scope decides active / candidate)
- observability: n/a - no logging requirement; errors carry their own messages

## Handoff

- **Settled mid-build:** none
- **Dispatched:** Verifier at `91dfa6a` (2026-11-14), returned: FAIL, 3 findings (1 mutation of 4 not killed); no screens sub-agent - no capture
- **Boundary:** C1-C37 closed at `a76bed7`; `check_proofs.py` 39 pass, 0 fail; mutations 4 killed, 0 not
- **Abandoned:** none
- **Walked:** n/a - no screen
