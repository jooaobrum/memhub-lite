# Contract - search recall on the general memory config
Job: raise recall@20 for stored-but-not-found evidence, general config only (domain memory.md comes later).
Must not: widen workspace_id/user_id scope; edit src/memhub_lite/, the grader, the models, labels or data.
Gates: scope-isolation hits = 0; abstention not worse; ungrounded drops not up; dev accuracy not below incumbent beyond noise (>= 73);
cost (memories/session, ctx tokens, write tokens) reported, no >15% growth without a matching gain.
Approval: the user's /eval-lean-mvp request (see request.md), 2026-11-23. Authority to change gates: the user.

## Keep the best (added 2026-11-23, by the user: "we also accept the best improvement in case of not reaching the target")
No target number was set for the cluster. If the campaign ends without a candidate that clears every gate with a clear gain,
promote the best candidate instead of the incumbent: the one with the most cluster questions at recall@20 = 1 that still passes the
hard gates (scope-isolation hits = 0; dev accuracy >= 73; abstention not below the incumbent's 55.1 beyond noise; ungrounded drops
not up). A candidate that fails a hard gate is never "the best". If none passes, the incumbent stays.
