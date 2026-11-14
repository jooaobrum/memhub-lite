# F2: Project-defined memory (memory.md)

**Approved**: 2026-11-14 - user: "approve the plan and implement. Push to main once it's done"

## Problem

After F1, memhub-lite stores exactly one kind of memory: a free-text `fact`. A maintenance app
cannot say that a fix is a symptom plus a list of cause/action steps plus an outcome, so a work
order's fix is either flattened into a sentence or not stored. Nothing rejects a fix that did not
work, a malformed step, or a reading such as "vibration 2.1 mm/s" filed as a machine fact. The
evidence is the PRD's maintenance case: L7, L8 and L15, the direct-add example from WO_123 /
WO_124, and Simulation gap S2 C8, where a momentary reading gets through because no rule stops it.

When this ships, a project writes one `memory.md` holding its types, subjects, areas and extraction
prompt. memhub-lite loads it once at `Memory(...)`. `add({...}, type="fix")` checks every field, step
and `require:` rule before anything is embedded or written, and stores content composed from the
type's template. `check_fields(type, fields)` gives an app or an agent the same verdict without
saving anything. A wrong or empty `memory.md` stops `Memory(...)` with a message that names the file
and the key.

## Shape

This reuses full memhub's `memory_file.split` / `read_memory_file`, `types.model_from_fields`,
`parse_template`, `render_template` and the entity-spec parser. It drops type classes, registries and
per-class `schema_version` (lean cut #12), and adds object lists and `require`. Every rule that
changes an outcome runs in `config.py` (file, frontmatter, options) or `schema.py` (field models,
templates, keys, require, rendering). pytest reaches both directly with no database, and reaches the
add path through `memory.py` on the real Postgres fixture.

1. app -> `Memory.__init__` (exists) - after `config.resolve`, calls `config.load_project` with
   `settings.memory`. A relative path resolves against the directory of the `memhub.yaml` that set it,
   else against the working directory
2. `config.load_project` (exists, `config.py`) - splits the frontmatter from the body. It refuses a
   missing file, an unclosed frontmatter, an unknown key, `review` set in both memhub.yaml and
   memory.md, and a file with no types. It parses `entities`, `areas`, `strict` and `review`, and
   hands each type to `schema.py` (door 1)
3. `schema.build_type` (new, `schema.py`) - turns a template or a long form into one `TypeSpec`: a
   pydantic model for the fields (doors 2, 4), the template, the options and `require`. A bad spec
   raises `ConfigError`. Out: a `Project` (types, areas, entities, strict, review, prompt) held on
   `Memory`
4. app -> `Memory.add` (exists) or `Memory.check_fields` (new, door 5) -> `schema.check` - validates the fields, the key and `require`, then renders the
   content (door 3). Out: `{"content", "payload"}`. `check_fields` stops here: no embedding, no SQL
5. `Memory._add` (exists) - resolves the scope (AD-006), refuses a scope the type does not list, calls
   `embed_query` once, then `Store.insert` (exists) writes the `type` and `payload`. Out:
   `WriteResult` (exists)

```mermaid
sequenceDiagram
    participant App
    participant M as Memory (memory.py)
    participant C as config.py
    participant S as schema.py
    participant St as Store (store.py)
    App->>M: 1. Memory(db, llm, embedder, config)
    M->>C: 2. load_project(settings.memory)
    C->>S: 3. build_type(name, spec) per type
    S-->>C: 3. TypeSpec (model, template, options, require)
    C-->>M: 3. Project
    App->>M: 4. check_fields(type, fields)
    M->>S: 4. check(spec, fields)
    S-->>App: 4. {"content", "payload"} or ValidationError
    App->>M: 4. add(fields, type, scope)
    M->>S: 4. check(spec, fields)
    M->>M: 5. scope from AD-006, embed_query once
    M->>St: 5. insert(type, payload, content)
    M-->>App: 5. WriteResult
```

**Changes underneath**

| Front | What changes |
| --- | --- |
| domain | `fact` was the package's one built-in type. It is now a project type that memory.md must declare (AD-004). `Memory._add` branches on `TEXT_TYPE` today |
| domain | `add(scope=)` defaulted to `"user"`. It defaults to `None`, meaning the type's only scope, else `"user"` (AD-006). This changes F1 door 7 |
| domain | `Memory(...)` read no project file. It now requires memory.md, so every F1 test that builds `Memory` gets a fixture memory.md declaring `fact: "{content}"` (the conftest default) |
| stored data | nothing to migrate: no column changes. `payload` now holds typed fields. F1 rows `{content}` stay valid under `fact: "{content}"`. Nothing is validated on read |
| readers | F3 `types` filter, F4 entity modes and keyed slots, F5 extraction prompt / ground / dropped reasons, F6 review rule. Each is in `Out of scope` |

```mermaid
erDiagram
    MEMORY_FILE ||--|{ TYPE : "declares"
    MEMORY_FILE ||--o{ ENTITY_KIND : "declares"
    MEMORY_FILE ||--o{ AREA : "declares"
    TYPE ||--o{ MEMORY_VERSION : "validates payload and composes content of"
```

New: nothing in the database. memory.md is a project file read once per `Memory`. `{p}_memory.type`,
`.payload` and `.content` are written as before.

## Surface

None - no HTTP route or webhook. The Python API change (`add` scope default, `check_fields`) is
consumed outside, so it is pinned as Landing door 5.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. memory.md format | YAML frontmatter between `---` lines with only `types`, `areas`, `entities`, `strict`, `review`; the Markdown body is the extraction prompt. A type is a template string (short form) or a mapping with only `fields`, `content_template`, `review`, `scopes`, `keyed`, `keys`, `area`, `require` (AD-007). `entities: {name: isolate \| tag \| {isolate: bool, require_filter: bool}}`; `areas: {id: "description"}`; `strict: bool`; `review: none \| workspace \| all` | `template:` as the long-form key (L8's wording): a project could no longer move between lite and full without rewriting its file (D5) |
| 2. Field type grammar | `str`, `int`, `float`, `bool`, `list[str]`, `list[int]`, a trailing `?` = optional; `list[{cause: str, action: str}]` = a list of objects whose item fields are scalars (`?` allowed), and `list[{cause, action}]` means all `str`. A long-form field may be `{type, description, default}`. Template placeholders: `{name}`, `{name?}`, `{name:type}`, `{name:type?}`, optional `[ ... ]` sections, `{{` `[[` for literals. Object lists are declared in `fields:` only | JSON Schema in memory.md: verbose for a project author, and not full memhub's format |
| 3. Content rendering (stored and embedded) | placeholders are filled with `str(value)`; `list[str]` / `list[int]` items are joined by `", "`; a list of objects renders each item's values in declared item order joined by `" -> "`, and items are joined by `"; "`. An optional `[...]` section is left out when one of its fields is absent or empty. `"{symptom} -> {steps}"` gives `"XXX -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ"` | Python repr / JSON of the list: brackets and quotes in what is embedded and shown to the agent |
| 4. Keyed types | a reserved required field `key` (str), whose value must be one of `keys` (trimmed, case-folded match, stored in the declared spelling). A keyed type with no fields is `{key: str, content: str}` (AD-008). `keyed: true` requires `keys`; `keys` without `keyed: true` is refused | the first template placeholder as the key: the key would depend on template order |
| 5. Public API | `add(data, *, type=None, scope=None, ...)`: `data` is a text (shorthand for `{"content": text}`) or a fields dict; `type=None` means `"fact"`; `scope=None` follows AD-006. `check_fields(type, fields) -> {"content": str, "payload": dict}` on `Memory` and `ScopedMemory`, takes no ids, runs no SQL and calls no model. Field errors raise `ValidationError`, memory.md errors raise `ConfigError` (both from F1 door 5) | a `CheckResult` model: full memhub returns this dict, and agent tools pass it straight on |

- Nothing else in this change is hard to reverse

## Criteria

### S1: The project's memory.md loads (P0)

`Memory(...)` reads the project's file once and refuses a wrong one with a message naming the file
and the key.

**Acceptance Criteria**

1. WHEN `Memory(...)` is built with `memory` pointing at `examples/maintenance/memory.md` THEN the system SHALL load the types `fix`, `machine_fact` and `profile`; entities `{machine: isolate, model: isolate, part: tag}`; areas `pumps` and `compressors` with their descriptions; `strict == True`; and, as the prompt, the body without its frontmatter (it starts with `Maintenance assistant.`)
2. WHEN `memory:` is a relative path set in a memhub.yaml THEN it SHALL resolve against that yaml's directory; WHEN it is set by env, by code or by default THEN it SHALL resolve against the working directory
   - a memhub.yaml in a temp folder `cfg` with `memory: ./memory.md`, cwd elsewhere → the memory.md inside `cfg` is loaded; `config={"memory": "m.md"}` → `m.md` in the cwd
3. IF the memory file does not exist THEN `Memory(...)` SHALL raise `ConfigError` naming the resolved path, before any SQL
4. IF memory.md declares no types THEN `Memory(...)` SHALL raise `ConfigError` whose message names the file and says it declares no types
   - `types: {}` → error; a file with only a body and no frontmatter → error (strong case: no frontmatter is not "use defaults"); `types:` with no value → error
5. IF the frontmatter has a key other than `types`, `areas`, `entities`, `strict`, `review` THEN `Memory(...)` SHALL raise `ConfigError` naming the key and listing the five
   - `db:` → error; `type:` (singular) → error
6. IF the frontmatter is opened with `---` and never closed, is not valid YAML, or is not a mapping THEN `Memory(...)` SHALL raise `ConfigError` naming the file
7. IF `review` is set in both memhub.yaml and memory.md THEN `Memory(...)` SHALL raise `ConfigError` naming both files; WHEN only memory.md sets it THEN `settings.review` SHALL take that value, and a `MEMHUB_REVIEW` env or a `config={"review": ...}` SHALL still override it
8. IF an entity mode is not `isolate`, `tag` or a mapping of `isolate` / `require_filter` booleans, an area's description is not text, `strict` is not a boolean, or `review` is not `none` / `workspace` / `all` THEN `Memory(...)` SHALL raise `ConfigError` naming the key
   - `machine: isolated` → error naming `entities.machine`; `part: tag` → accepted; `strict: "yes"` → error

### S2: A type is a template or a long form (P0)

A project declares a type in one line or with full options. Anything memhub-lite cannot honour is
refused at load.

**Acceptance Criteria**

9. WHEN a type is a template string THEN each placeholder SHALL declare a field (`str` by default, the given type after `:`, optional with `?`), and the content SHALL be rendered from that template
   - `sighting: "Saw {species}[ ({count:int?})]"`: `{species: "hawk", count: 3}` → `"Saw hawk (3)"`; `{species: "hawk"}` → `"Saw hawk"`; `{species: "hawk", count: "x"}` → `ValidationError` naming `count`; `{}` → `ValidationError` naming `species`
10. WHEN a long-form type has `fields:` and `content_template` THEN its fields SHALL be exactly those in `fields:`, and IF the template uses a placeholder not in `fields:` THEN `Memory(...)` SHALL raise `ConfigError` naming the placeholder and the type
11. WHEN a type has neither `fields` nor a template THEN it SHALL have the single field `content: str`, and the content SHALL be that field (AD-010)
    - `note: {review: false}` → `check_fields("note", {"content": "x"})` → `{"content": "x", "payload": {"content": "x"}}`
12. IF a long-form type has `fields:` without `content_template` and has no `content` field THEN `Memory(...)` SHALL raise `ConfigError` naming the type and `content_template` (AD-010)
    - `{fields: {part: str}}` → error; `{fields: {content: str, part: "str?"}}` → accepted, and the content is the `content` field
13. IF a long-form type has an option other than `fields`, `content_template`, `review`, `scopes`, `keyed`, `keys`, `area`, `require` THEN `Memory(...)` SHALL raise `ConfigError` naming the option and the type
    - `class: "pkg:Cls"` → error (no Python type classes); `ttl: 30d` → error; `strict_keys: false` → error (lean cut #5)
14. IF a field type is not in door 2's grammar THEN `Memory(...)` SHALL raise `ConfigError` naming the field, the type and the allowed types
    - `dict` → error; `list[list[str]]` → error; `list[{a: dict}]` → error; `list[{a, b: int?}]` → accepted
15. IF `review` is not a boolean, `scopes` is empty or holds anything but `user` / `workspace`, `area` is not `required` / `optional`, or `keyed` is not a boolean THEN `Memory(...)` SHALL raise `ConfigError` naming `<type>.<option>`

### S3: Direct add of a fix with steps (P0)

A confirmed fix from work orders is written without a chat model call, with every step checked.

**Acceptance Criteria**

16. WHEN a client scoped to `plant-a` / `tech-42` / `import-11-14` calls `add({"symptom": "XXX", "steps": [{"cause": "DSQPODPO", "action": "IODSQOIDIQ"}, {"cause": "BBBBBB", "action": "9DSIQJDIJ"}], "outcome": "solved"}, type="fix", scope="workspace")` against the maintenance memory.md THEN it SHALL return one event `PENDING` / `candidate` / type `fix` / scope `workspace` / content `"XXX -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ"`, and the row's `payload` SHALL equal the input dict, with the steps in their given order
17. WHEN `add` is called with no `scope` THEN the scope SHALL be the type's only scope when `scopes` lists one, else `"user"` (AD-006)
    - the fix above with no `scope` → `workspace`, `PENDING`; a `profile` → `user`, `ADD` / `active`; a `fact` with no `scopes` → `user`
18. IF `scope` is not one of the type's `scopes` THEN `add` SHALL raise `ValidationError` naming the scope and the type, before any embedding or SQL
    - the fix with `scope="user"` → error
19. IF a `list[{...}]` field is not a list, or an item lacks an item field, has an extra key, or holds a value of the wrong type THEN `add` SHALL raise `ValidationError` naming the field and the item's position
    - `steps: [{"cause": "x"}]` → names `steps`, `0` and `action`; `steps: [{"cause": "x", "action": "y", "note": "z"}]` → names `note`; `steps: "x"` → error; `steps: [{"cause": "x", "action": 5}]` → error
20. WHEN a `list[str]` field holds strings THEN it SHALL be stored as a list and rendered joined by `", "`; IF it holds a non-string or is a bare string THEN `add` SHALL raise `ValidationError` naming it
    - `["E47", "6205"]` → content shows `E47, 6205`; `["E47", 3]` → error; `"E47"` → error (strong case: a string is not split into a list)
21. IF a required `str` field is empty or whitespace only, or a required list is empty, THEN `add` SHALL raise `ValidationError` naming the field
    - `symptom: "  "` → error; `steps: []` → error; an optional `str?` given `""` → accepted, and its `[...]` section is left out
22. IF the fields hold a key the type does not declare THEN `add` SHALL raise `ValidationError` naming that key
23. IF `type` is not declared in memory.md THEN `add` SHALL raise `ValidationError` naming the type and listing the declared types
    - `add("text")` against the maintenance memory.md (no `fact`) → error naming `fact` and listing `fix, machine_fact, profile` (AD-004)
24. WHEN memory.md declares `fact: "{content}"` THEN `add("text")` and `add({"content": "text"})` SHALL behave as in F1: one `ADD` / `active` event, type `fact`, `payload == {"content": "text"}`
25. WHEN `add` raises any `ValidationError` of S3, S4 or S5 THEN the system SHALL have made no `embed_query` call and executed no SQL statement (embedder and `db` spies)

### S4: A fix that did not solve the issue is refused (P1)

`require:` keeps only what the project says is worth keeping.

**Acceptance Criteria**

26. IF a field named in the type's `require` does not match its required value THEN `add` SHALL raise `ValidationError` naming the field, the required value and the given value (AD-009)
    - `outcome: "not solved"` → error naming `outcome`, `solved` and `not solved`; `"Solved"` → accepted; `" solved "` → accepted; `"solved?"` → error (strong case: a containment match would let it through)
27. IF a `require`d field is optional and absent THEN `add` SHALL raise `ValidationError` naming it
28. IF `require` names a field the type does not declare THEN `Memory(...)` SHALL raise `ConfigError` naming the field and the type
37. IF a `require` value's type does not fit its field (text for `str`, a boolean for `bool`, a number for `int` / `float`, none for a list) THEN `Memory(...)` SHALL raise `ConfigError` naming `<type>.require.<field>` (appended after the Verifier's finding 2)
    - `require: {code: 123}` on `code: str` → error; `require: {ok: yes}` (a YAML boolean) on `ok: str` → error; `require: {code: "123"}` → accepted

### S5: machine_fact is keyed, so an unknown key is refused (P1)

A momentary reading cannot be filed as a machine fact.

**Acceptance Criteria**

29. WHEN `add({"key": "seal", "value": "John Crane T21"}, type="machine_fact")` runs against the maintenance memory.md THEN it SHALL return one `PENDING` event with content `"seal: John Crane T21"`, and the payload SHALL hold `key == "seal"`
    - `"key": " Seal "` → accepted, stored as `"seal"` (AD-008)
30. IF a keyed type's `key` is missing or not one of its `keys` THEN `add` SHALL raise `ValidationError` naming the key and listing the allowed keys
    - `{"key": "vibration", "value": "2.1 mm/s"}` → error (Simulation S2 C8); no `key` → error
31. IF `keyed: true` has no `keys`, `keys` is given without `keyed: true`, or a keyed type declares `key` as a type other than `str` THEN `Memory(...)` SHALL raise `ConfigError` naming the type
32. WHEN a keyed type has no fields and no template THEN its fields SHALL be `key` and `content`, and its content SHALL be the `content` field
    - `profile`: `{"key": "shift", "content": "night shift"}` → content `"night shift"`; `{"content": "night shift"}` → `ValidationError` naming `key`

### S6: check_fields validates without saving (P1)

An app or an agent tool learns whether fields would be accepted before it writes.

**Acceptance Criteria**

33. WHEN `check_fields(type, fields)` is given valid fields THEN it SHALL return `{"content": <rendered>, "payload": <validated fields>}`, the same content and payload `add` would store, and SHALL make no SQL statement, no `embed_query` call and no chat model call
    - the S3 fix → `content == "XXX -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ"`
34. IF the fields are invalid THEN `check_fields` SHALL raise the same `ValidationError` message that `add` raises for them
    - proven on three inputs: a missing `action`, `outcome: "not solved"`, `key: "vibration"`
35. WHEN `check_fields` is called on `Memory` with no ids, or through `scope()`, THEN both SHALL return the same result

### S7: The maintenance example ships (P0)

**Acceptance Criteria**

36. The repository SHALL contain `examples/maintenance/memory.md`: the PRD's maintenance file, with `machine_fact` keyed (`content_template: "{key}: {value}"`, `keys` `model`, `seal`, `bearing`, `coupling`, `motor`, `location`, `scopes: [workspace]`). The tests of criteria 1, 16, 23, 29 and 30 SHALL load that file and not a copy

## Out of scope

| Excluded | Why |
| --- | --- |
| Applying `review` (project and per type) to route active / candidate, and `reviewed_by: "auto"` | F6 (L11). F2 keeps F1's routing: user scope active, workspace scope candidate |
| One active memory per keyed slot: UPDATE, CONFLICT, a slot set by a person | F4 (reconcile). F2 only validates the key |
| `entities=` and `evidence=` on `add`, entity modes in reconcile and search | F4 (L9) and F5 (L10). F2 parses and validates the modes |
| `strict` areas, `area: required`, areas on a memory | F5 ground. `add` has no area argument (PRD Public API) |
| Unknown key or failed `require` dropped with a reason during extraction | F5 ground calls the same `schema.check` and turns its `ValidationError` into a `Dropped` |
| Extraction prompt and types as a JSON schema for the model | F5. F2 keeps the prompt text and the field models it needs |
| Injection scan on fields | F5 (`extract.py` per the Lean review) |
| `propose` | F7 (L16) |
| `types` filter in `search` / `get_all` | F3 |
| Loading full memhub's own memory.md files in a test (PRD risk row) | F9. lite adds `require`, so the check runs one way: a full-format file loads in lite |
| Re-reading memory.md while a `Memory` lives | PRD Architecture: read once |
| Validating stored rows when a type changes | no per-type `schema_version` (lean cut #12). Rows are validated when they are written |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Omitted `scope` | the type's only scope, else `"user"` | user delegated nothing; answered: "Type's only scope (Recommended)" - AD-006 | y |
| `require` match | trim + case-fold for text, equality otherwise; absent fails | answered: "Trim + ignore case (Recommended)" - AD-009 | y |
| `fields:` without template | refused unless a `content` field exists | answered: "Refuse at load (Recommended)" - AD-010 | y |
| Where a keyed type's key lives | reserved `key` field | answered: "Reserved `key` field (Recommended)" - AD-008 | y |
| Long-form template key | `content_template` | PRD D5 and the PRD maintenance file - AD-007 | n |
| A missing memory.md | `ConfigError` at `Memory(...)` | AD-004 already makes `fact` depend on the project's file; issue #2 "a config with no types fails" | n |
| Relative `memory:` path | against the setting yaml's directory, else the cwd | full memhub `settings.py` behaviour; a yaml and its memory.md travel together | n |
| `review` in both files | `ConfigError` | full memhub refuses the clash; one place decides the project rule | n |
| Empty required values | a required `str` must be non-blank, a required list non-empty | a fix with a blank symptom or no steps is not a fix; an optional field may be empty | n |
| Coercion | pydantic lax mode: `"3"` → `3` for `int`, but `5` is refused for `str` | pydantic v2 default; work order importers send numbers as text | n |
| Absent optional fields in `payload` | left out (not stored as `null`) | the payload equals what was given (criterion 16) | n |
| `machine_fact` keys | `model`, `seal`, `bearing`, `coupling`, `motor`, `location` | Simulation lists `model`, `seal`, `bearing`, `location`, "..."; `coupling` and `motor` come from the scenario chats. Edit before approving | n |
| `check_fields` ids | none required, unscoped or scoped | it touches no row and no model; L16 and the Public API table list `check_fields(type, fields)` | n |
| Object lists | declared in `fields:` only, with scalar item fields | the maintenance file needs one level; a template placeholder `{steps:list[{...}]}` would complicate the template grammar | n |
| Entity mode grammar | copied from full memhub: `isolate`, `tag`, or `{isolate, require_filter}` | PRD scope row "isolate / tag / require_filter"; D5 | n |

**Open questions:** none - all resolved or logged above.

## Differences from the source

None - no capture or design binds this feature; the binding sources are issue #2 and the PRD/TDD
text. One deliberate change to the PRD's sample: `machine_fact` becomes keyed, which the issue
itself asks for ("Settle here").

## Sources

- [Issue #2 F2: Project-defined memory (memory.md)](https://github.com/jooaobrum/memhub-lite/issues/2) - binding - scope, "Done when", lean rules, the keyed `machine_fact` gap
- [memhub-lite PRD / TDD](https://claude.ai/artifact/FriPxfq4hFmFYrQUfWtrwH) (read 2026-11-14) - binding - L7, L8, L15, L16, D5, the maintenance memory.md, "Direct add from work orders", the Simulation tab (S1 #4, S2 C8) and the Lean review (type options, cuts #5 and #12)
- full memhub `main` (`src/memhub/memory_file.py`, `types.py`, `config.py` `TypeConfig` / entity spec, `service.py` `check_fields`) - non-binding - code to copy and cut down
- `.specs/STATE.md` AD-004, AD-006 to AD-010 - binding - decisions this plan conforms to
