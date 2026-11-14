# Project-defined memory verification

**Verdict**: FAIL
**Mutations**: 4 - probed C16, C17, C26, C9 (3 killed, 1 not)
**Proofs**: `proofs.md` at 61c5b27 (probe re-run at 91dfa6a: 38 pass, 0 fail)
**Verifier**: independent sub-agent (author != verifier)

## Findings

| Finding | Evidence | Fix | Closed |
| --- | --- | --- | --- |
| AC 17 "the type's only scope, else user" is proven only for types with 0 or 1 scope; picking the first listed scope for a two-scope type passes every test | mutation `len(spec.scopes) == 1` dropped (`memory.py` `_add`) not killed by `test_default_scope` | in C17 add a type with `scopes: [workspace, user]` and assert `add` with no `scope` writes `user` / `ADD` | `7d930fc` - C17 (`test_default_scope_two_scopes`); mutation killed at `a76bed7` |
| A `require` value whose YAML type differs from the field's type loads, then refuses every write | own example at HEAD: `fields: {code: str}`, `require: {code: 123}` -> `check_fields({"code": "123"})` raises `code must be 123 (got '123')`; `require: {ok: yes}` (YAML bool) on `ok: str` -> `"yes"` refused `must be True (got 'yes')` | in `schema.build_type` validate each `require` value against its field's type (coerce through the field model, or raise `ConfigError` naming `<type>.require.<field>`); add the case to C28 | `7d930fc` - C37 (appended): `ConfigError` naming `<type>.require.<field>` |
| C19 does not hold AC 19's item position for a wrong-typed item value | `test_types.py:79` - `([{"cause": "x", "action": 5}], ("steps",))` asserts only `steps`; the message is `steps.0.action: ...` but losing `0` would stay green | assert `steps`, `0` and `action` for the `action: 5` case | `7d930fc` - C19 asserts `steps.0.action` |

## Mutations injected

| Mutation | Proof | Killed |
| --- | --- | --- |
| C26 require match equality -> containment | `uv run pytest tests/test_types.py -k "require_match"` | yes |
| C17 default scope: only scope -> first listed scope | `uv run pytest tests/test_types.py -k "default_scope"` | no |
| C9 `[...]` section dropped when one field empty -> only when all empty | `uv run pytest tests/test_project.py -k "template_type"` | yes |
| C16 object item rendered in declared order -> reversed | `uv run pytest tests/test_types.py -k "direct_add_fix"` | yes |

## Own examples (all at HEAD, throwaway test deleted)

- AC 9: `"Saw {species}[ ({count:int?} at {place?})]"` with `count` only -> `Saw hawk`; with both -> `Saw hawk (3 at dam)`. Holds.
- AC 19: a bad second item -> `steps.1.action: Field required`; a blank item value -> `steps.1.cause: must not be empty`. Holds.
- AC 21: optional `list[int]?` given `[]` accepted and its section left out; required `list[int]` `[]` refused. Holds.
- AC 29: `"SEAL\t"` -> stored `seal`; `""` -> refused listing the keys. Holds.
- AC 17: `scopes: [workspace, user]` with no `scope` -> `user`. Holds at HEAD, but no test pins it (finding 1).
- AC 26: type-mismatched `require` values (finding 2).
