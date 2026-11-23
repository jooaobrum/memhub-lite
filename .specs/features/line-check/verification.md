# Line check verification

**Verdict**: FAIL
**Mutations**: 5 - probed C2, C4, C9, C11, C13
**Proofs**: `proofs.md` at fc41b4d (code at 6ef9e53; fc41b4d changes only `.specs`)
**Verifier**: independent sub-agent (author != verifier)

## Findings

| Finding | Evidence | Fix | Closed |
| --- | --- | --- | --- |
| AC 1 "case and spacing ignored" is proved by no test: `_cite` can match raw text and every F10 test stays green | extra mutation `_cite`: `q in _norm(m.content)` -> `quote in m.content` (raw, case- and spacing-sensitive) survives the whole `tests/test_line_check.py`; every quote in C1/C2 is copied exactly from the message | add a C1/C2 case whose quote differs from the user message in case and spacing (e.g. `"THE  Seal is a\nJOHN crane 2100"`) and assert it is kept citing the user message id; the verifier's throwaway example passes at HEAD | c59f495 - C1 `test_said_by_user_becomes_memory_ignoring_case_and_spacing`; mutation killed |
| C3 asserts each offered type's `- <name>: fields ` prefix, not its fields (AC 2 fixes "each offered type with its fields") | `tests/test_line_check.py` `test_one_call_and_prompt` - `f"\n- {name}: fields " in text`; dropping the field schema from `_types` would stay green | assert a field name per offered type in the prompt (e.g. `"symptom"` and `"steps"` for `fix`, `"content"` for `fact`) | c59f495 - C3 `test_one_call_and_prompt` asserts each type's field names |
