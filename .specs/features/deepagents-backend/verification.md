# deepagents backend verification

**Verdict**: FAIL at `781b58a` → findings closed at `f9508bd`
**Proofs**: `proofs.md` (re-run at the closing commit)
**Verifier**: independent sub-agent (author != verifier)

## Findings

| Finding | Evidence | Fix | Closed |
| --- | --- | --- | --- |
| 1. bug (with F12) - a page longer than `read_file`'s 100 lines, written back whole, archived the unread lines | 120 notes: `@@ lines 1-100 of 132` then 32 × `archived` | `MemhubBackend.read` serves a page whole from `offset`; F12 refuses a partial window | `f9508bd` - C25; mutation killed |
| 10. unproven - grep `path` and `max_count`, read `offset`, the `ai` → `assistant` role mapping, content blocks, an id with `/` | each mutation left the e2e at 22 passed | tests C25-C28, C2 (`anna/x`) | `f9508bd` - mutations killed |
| 11. nit - `edit` always reported `occurrences=1` | `replace_all=True` over 2 matches → 1 | the replacement's own count is reported | `f9508bd` - C29; mutation killed |
