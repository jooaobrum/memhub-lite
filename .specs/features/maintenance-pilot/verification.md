# Maintenance pilot verification

**Verdict**: FAIL at `781b58a` → closed at `f9508bd`, except finding 12 (open, a product decision) and the Azure runs (not runnable here)
**Proofs**: `proofs.md` (re-run at the closing commit)
**Verifier**: independent sub-agent (author != verifier)

## Findings

| Finding | Evidence | Fix | Closed |
| --- | --- | --- | --- |
| 12. bug (open) - S3 #7/#8 pass only with `entities=[P-101]` on ticket-910; as the PRD wrote it, "I moved to day shift" adds a second `shift` memory. PRD M1's `run_id` also differs | `test_gap_profile_without_machine`; plan Differences 1-2 | a product decision (AD-024: should `entities=` defaults reach user-scope rows? AD-026: which `run_id` does `approve(fields=)` keep?) | **open** - AD-042, flagged in the PR |
| 13. unproven - `build_agent`'s context mapping, `entra_connection` inside a real `ConnectionPool`; the judge band and a keyed same-text merge are not reached by the Simulation; the Azure DB and smoke runs were not run | hard-coded `plant-7` / `anna` survived; judge / keyed-merge mutations survived | C2 now reads with `plant-9` / `bob`; C9 pool test (`psycopg-pool` dev dependency). Judge and keyed merges are F4's checks, not in the PRD's scenarios. Azure runs: out of scope here (no credentials) | `f9508bd` (mapping, pool); judge / Azure: not changed |
| 14. unproven - the revised size budget (AD-041) is not confirmed; another session's AD-043 (F14, uncommitted in this worktree) raises it to 11 modules / 4,000 lines | `wc -l` = 3,427 | `test_size_budget` asserts AD-041 (this branch); F14 updates it with AD-043 | flagged in the PR |
| 15. nit - C5 picked "M11" by list order | `get_all(status="candidate")[0]` | `lead.history(m11)` | `f9508bd` |
