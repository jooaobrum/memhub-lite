# R1: Slim `memory.py` (refactor, no behaviour change)

**Status**: approved and built - user: "yes it should" (question 1: keep the ids in every `Memory` signature) and "chose the best" (question 2: `pages.py`, see Decisions)

## Problem

`memory.py` is 1,076 of the package's ~3,500 lines (31%), the largest and most complex file. Three things make it big,
and none of them is behaviour:

| What | Lines | Why it is there |
| --- | --- | --- |
| Public method + private twin (`add`/`_add`, `search`/`_search`, … 16 pairs) | ~110 | each public method repeats the five id kwargs, a docstring and `CallContext.of(...)`, then calls its twin |
| `ScopedMemory` | ~60 | one forwarding method per call, re-typing every signature |
| "Version n+1 of this memory" built by hand | ~70 over 5 sites | `_write` (merge / update), `_update`, `_correct`, `_approve(fields=)`, `_PageWriter._version` each copy the row, bump the version, set status / reviewed_by / created_by and choose what to archive |
| `_PageWriter` (F12) | ~300 | write_page planning; lives in `memory.py` because `pages.py` cannot import `Memory` |

## Shape

Public API, results, SQL and stored rows stay exactly as they are. The proof is the whole suite (583 tests) and
every feature's `proofs.md` re-run unchanged. The only diffs allowed in `tests/` are imports of moved private names.

1. **One call path.** `ScopedMemory` holds the logic (methods take `self.ctx`). Each `Memory` method becomes one line,
   `return self._as(ids).add(data, ...)`, through a small `_as(**ids) -> ScopedMemory` that runs `CallContext.of`
   (still before any SQL). Saves ~120 lines and the 16 private twins. Docstrings live once, on `ScopedMemory`.
2. **One version helper.** `versions.next(current, *, last, status, by, reviewed_by, **changes) -> (row, archive)`
   (a function in `memory.py`) used by all five sites, covering n+1, its status, author, reviewer and the rows it
   archives (AD-017, AD-018, AD-026, AD-036). Saves ~50 lines, and puts the review / archive rules in one place.
3. **`_PageWriter` → `pages.py`** behind a 5-method port the writer needs from `Memory` (`check`, `embed`,
   `rejected`, `versions`, `waits`), so `pages.py` still never imports `memory.py`. This moves ~300 lines out of
   `memory.py` (package size unchanged) and matches issue #12's "Ships: diff + write_page in pages.py".
4. **Small cuts.** `Record.of` / `Hit` construction once; the four `isinstance(fields, str) → {"content": …}` copies
   → one `_fields(value, verb)`; `_requires_review` / `_sees` / `_may_review` kept (they are the rules).

Expected: `memory.py` ~1,076 → ~600 lines, the package ~3,500 → ~3,330 (steps 1, 2, 4; step 3 only moves lines).

**Actual** (`f0c7830`): `memory.py` 1,076 → 730 lines; `pages.py` 430 → 734; the package 3,484 → 3,458 (−26).
Short of the estimate because question 1 kept the five id kwargs in every `Memory` signature (~80 lines that `**ids`
would have saved), and the page writer moved rather than shrank. What did go: the 16 private twins, `ScopedMemory`'s
forwarding layer, five hand-built n+1 rows (now `reconcile.successor`), four text-or-fields copies (`_fields`) and two
key-change checks (`_same_key`).

## Order (each step its own commit, suite green between)

1. Version helper (step 2): the riskiest. Its proofs are F4 / F6 / F7 / F12, whose mutations target exactly these
   rules
2. One call path (step 1)
3. Move `_PageWriter` (step 3)
4. Small cuts (step 4); then `test_size_budget` tightened to the new size

Deviation: built as one commit (`f0c7830`), the suite run after the whole change rather than between steps; the
budget test was left at AD-041 (the package is 3,458 lines, still under its 3,500).

## Proof

- `uv run pytest` - 583 passed, 3 skipped, no test changed except private imports
- every `.specs/features/*/proofs.md` re-run with its mutations (the mutation `old` strings move with the code; each
  mutation must still be killed at its new location)
- `inspect.signature` of every public `Memory` / `ScopedMemory` method compared before and after (a new test)

## Out of scope

Behaviour changes, new features, other modules (`store.py` 420 lines is next in size, but is mostly SQL).

## Decisions

1. Public signatures: kept (`yes it should`); pinned by `tests/test_api_signatures.py` (every `Memory` call ends with
   the five ids, keyword-only; every `ScopedMemory` call is the same signature without them). A before/after
   `inspect.signature` diff of all 35 public methods showed no difference.
2. Page writer: `pages.py` (`chose the best`). An 11th module needs AD-043's budget, which is another session's
   uncommitted change; `pages.py` is where issue #12 put `write_page`, and it stays within AD-041 (3,458 ≤ 3,500
   lines, 10 modules). `pages.py` reaches `Memory` only through the `ScopedMemory` it is given; it never imports
   `memory.py`.

## Questions asked before step 2

1. **Public signatures.** Today `Memory.add(data, *, type=, …, workspace_id=, user_id=, run_id=, agent_id=, roles=)`
   lists the ids explicitly, so an IDE shows them. Should step 1 keep that (the plan as written: one-line bodies,
   signatures unchanged), or move to `**ids` (fewer lines, the IDE no longer lists them)?
2. **Step 3.** Move `_PageWriter` into `pages.py` (matches the issue; `pages.py` grows to ~720 lines), or into an
   11th module `write.py` (needs AD-043's 11-module budget from the F14 session)?
