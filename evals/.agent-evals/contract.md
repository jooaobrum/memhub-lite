# Contract - search recall on the general memory config
Job: raise recall@20 for stored-but-not-found evidence, general config only (domain memory.md comes later).
Must not: widen workspace_id/user_id scope; edit src/memhub_lite/, the grader, the models, labels or data.
Gates: scope-isolation hits = 0; abstention not worse; ungrounded drops not up; dev accuracy not below incumbent beyond noise (>= 73);
cost (memories/session, ctx tokens, write tokens) reported, no >15% growth without a matching gain.
Approval: the user's /eval-lean-mvp request (see request.md), 2026-11-23. Authority to change gates: the user.
