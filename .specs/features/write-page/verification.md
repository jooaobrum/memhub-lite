# Write page verification

**Verdict**: FAIL at `781b58a` → findings closed at `f9508bd`
**Mutations**: 23 probed across F12/F13/F9 by the verifier; F12's survivors listed in finding 7
**Proofs**: `proofs.md` (re-run at the closing commit)
**Verifier**: independent sub-agent (author != verifier)

## Findings

| Finding | Evidence | Fix | Closed |
| --- | --- | --- | --- |
| 1. bug - a whole write after a cut-off read archives every memory past the read window (deepagents' `read_file` default limit is 100 lines; the stamp still matches) | 120 notes on P-101, `read_file` + append + `write_file` → `saved #…` and 32 × `archived #…` | `write_page` refuses a text holding a partial `@@ lines a-b of N @@` window; the #13 backend serves memory pages whole | `f9508bd` - C26 `test_partial_read_refused`, F13 C25; mutations killed |
| 2. bug - an id changed and the text edited archives the memory (issue: "id changed or invented → nothing") | `#deadbeef` + "very hot" → `refused: …` and `archived #7732a802` | while any line is refused for its id, no line is read as removed | `f9508bd` - C19 `invented_and_edited`; mutation killed |
| 3. bug - `· also <words>` inside content read as a suffix: an unchanged line became an edit/flag; `· also the gasket` made subject `THE-GASKET` | `render(...)` written back → `flag: Check seal …`; entities `THE-GASKET` | a suffix holds ids only (no spaces); an id'd line equal to its rendered text + suffix is unchanged before splitting | `f9508bd` - C27; mutation killed |
| 4. bug - an edit and a widen of the same memory (or two widens) in one write collide on version n+1 → false stale error | `ValidationError: page changed since you read it` with no concurrent writer | one change per memory per call: the second is refused `changes twice in one write` | `f9508bd` - C28; mutation killed |
| 5. bug - two new lines with the same checked content make two memories (AC 6 "never a copy") | `saved #bd166e0e`, `saved #d9da1713` | new rows of the call are widen candidates: the second line adds its subjects to the first | `f9508bd` - C29; mutation killed |
| 6. bug - a waiting personal suffix change omits ` (needs review)` | `pending review: qualified LV` | `_subjects` passes the personal flag | `f9508bd` - C34; mutation killed |
| 7. unproven - surviving mutations: repeat-line dedup, `_widen` no-missing → copy, edit vs rejected, edit + suffix entities, flag `memory_id` (and `counts[ln.id] > 1`, `(kind_of, sid) != page`) | 7 mutations survived `tests/test_write_page.py` | tests C30-C33, C4 (`flag.memory_id`); `counts[ln.id] > 1` is now unreachable while a refused id stops removals (finding 2); `(kind_of, sid) != page` only skips re-adding the page subject with its own role (equivalent) | `f9508bd` - mutations killed (see proofs) |
| 8. nit - a new line on a cause page stores the subject as plain | entities `[C-2, P-101]`, no role | rule stated in plan Assumptions; C35 pins it | `f9508bd` |
| 9. nit - a repeated new line with another suffix is dropped silently; widen ids use 8 hex | read from code | kept: a repeat is "no change" (memhub); a widened memory is not on the page it is written from, so no page id collides with its 8 hex | not changed |
