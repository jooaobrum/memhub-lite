# Feedback backfill: memory and research playbooks from rated MLflow traces (simple version)

**Approved**: 2026-12-11 - user: "Aprovado"
**Settled mid-build:** the note key was not given at approval: `run(..., note_key=None)` / `--note-key`; without it the note is the assessment's `rationale`, else the only text value in its metadata (decided by the builder, the open question stays for the real run)
**Proof:** at 2f7336a (proof.md, refreshed after the fix pass)
**Review:** sent at 645420f
**Fix pass:** done - review F1 (traces without a session tag are reported as skipped) and F2 (ratings sorted by time, so a later note is read); contract set to active and its user_id text corrected. The review's notes are not fixed: see the report
**Break the plan:** round 1 - critical: 3, high: 4. Kept: C1 (the answer is never sent; SQL literals are masked), C2 (key-aware redaction; contract regex tested on Postgres: 10 of 10 secret forms caught, 0 of 5 clean texts), H1 (a failed trace's watermark is cleared so it is retried), H3 upgrade case (the verdict is part of the thread id). Dropped on purpose for simplicity (user, 2026-12-11: "Não complexifica, faz o mais simples"): C3/H2's second `Memory` (a team playbook still needs a lead's approval, and the contract rule counts only playbooks with no pass rating); H3's per-rater latest rating (Q3's worst valid rating stays); H4 (the user tag is used as given, see Assumptions)

## Problem

The agent's past sessions sit in MLflow, many rated by their users (`user_feedback`: `1` pass, `0.5`
partial, `0` fail, with a note in the metadata). None of it reaches memory, and
`examples/maintenance/backfill_mlflow.py` ignores the ratings and the tool calls. Every question
explores from zero, and the users' corrections are never used.

When this ships, one script backfills the experiment. Personal facts and preferences go to each user.
Team knowledge (`definition`, `research_playbook` from pass traces, `dead_end`) waits for a lead's
approval, then the agent's `search()` returns the path instead of the exploration. A switch turns the
feedback off, so you can backfill both ways into two test prefixes and compare before deciding.

## Must never

| Must never | Mechanism | Check |
| --- | --- | --- |
| "Data rows/secrets in memory" (Q8) | tool outputs, error texts and answers are never sent; tool inputs: secret-named keys → `[redacted]`, SQL string literals → `'?'`, numbers of 3+ digits → `?`; every message is text-redacted (emails, Bearer/Basic, `key=v` / `"key": "v"`, `sk-…`, `user:pass@` URLs, signed-URL queries) | `test_never_sent` (a canary in every output and answer), `test_redact`; contract `feedback_backfill.no_secrets` |

## Source behavior

| Behavior relied on | Verified by | Evidence |
| --- | --- | --- |
| Ratings are `user_feedback` = `1` / `0.5` / `0` | owner | "To precise: pass 1, partial 0.5 and fail 0" |
| The note is in the assessment's metadata | owner | "feedback notes on metadata". **Key name unknown**: blocks, see Open questions |
| Assessments in `trace.info.assessments`, TOOL spans with `inputs`, tags `mlflow.trace.session` / `mlflow.trace.user`, request as in `backfill_mlflow.py` | assumed | blocks: `queries/profile_traces.py` (read-only, prints shapes, not values), or one sample trace |

## Lineage

Reuses `add(infer=True)`, grounding, reconcile, review and the watermark. No change in `src/` (AD-050).
New: `examples/research/backfill_feedback.py` and `examples/research/memory.md`.

1. MLflow traces + `user_feedback` (exists)
2. `backfill_feedback.py` (new): per trace: verdict, messages, redaction
3. `Memory.add(messages, infer=True, thread_id="<session>/<trace_id>/<verdict or all>")` (exists)
4. `{p}_memory`, `{p}_runs` (exist, unchanged)
5. lead `queue()` / `approve()`, agent `search()` (exist)

```mermaid
flowchart LR
    A["1. MLflow traces + ratings"] --> B["2. backfill_feedback.py"] --> C["3. Memory.add"] --> D["4. memhub tables"] --> E["5. review, search"]
```

**Tables written**

| Table | Write mode | New / changed | Contract |
| --- | --- | --- | --- |
| `{p}_memory`, `{p}_runs` | memhub's (versions; watermark per thread) | existing, unchanged shape | `examples/research/feedback_backfill.odcs.yaml` |

**Changes underneath:** none. `src/`, `examples/maintenance/` and existing data are untouched.

## One-way doors

| Door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Thread per trace | `thread_id = f"{session}/{trace_id}/{verdict}"` (`.../all` with feedback off), `run_id = session`, `user_id = mlflow.trace.user` | per session: a trace rated later would never be read |
| 2. Types | `examples/research/memory.md`: `fact`, `preference` (user, no review); `definition {term, meaning, source}`, `research_playbook {question_pattern, steps: list[{tool, action, detail}], outcome}` (`require: {outcome: solved}`), `dead_end {attempt, why_failed}` (team, `review: true`) | adding them to the maintenance `memory.md` (other domain; tests read it) |
| 3. Messages | `user` request; `tool` per TOOL span, only on pass: `"<name> (ok\|error) <masked inputs, ≤2,000 chars>"`; `user` per note: `"Feedback (<verdict>): <note>"` | sending answers or outputs (C1) |
| 4. Switch | `run(mem, client, experiment, *, workspace_id, feedback=True)`; CLI `--no-feedback`. Off: every trace with a user is sent as a pass trace without a note; evidence `mlflow_trace` only | a second script |

## Criteria

### S1: Feedback on (P1)

1. WHEN a trace has a valid `user_feedback` (`1`, `0.5`, `0`, as a number or text; not overridden or invalid) and a user THEN it SHALL be sent once, with verdict = the lowest valid rating, all their notes, and evidence `[mlflow_trace, mlflow_assessment {id, value, score}]`
   - `[1, 0]` → fail, 2 notes; `" 0.5 "` → partial; `0.7` / no rating / no user → skipped and reported
   - check: `test_verdict`; contract `cites_trace_and_rating`
2. Messages SHALL follow door 3 per verdict, and a note SHALL be sent on every verdict (Q1)
   - pass → request, tool steps, note; partial and fail → request, note
   - check: `test_messages`
3. WHEN a trace is rated or re-rated after a run THEN the next run SHALL read it
   - t1 unrated, t2 pass → run 1 reads t2; t1 rated `0` → run 2 reads t1; t1 re-rated `1` → run 3 reads it as pass
   - check: `test_late_and_rerated`
4. IF an `add` returns `bad_output` or raises THEN the trace SHALL be reported `failed` and its `{p}_runs` row deleted, so the next run retries it
   - check: `test_failed_retried`

### S2: Types, review, secrets (P1)

5. Team types SHALL wait for review; user types SHALL be active at once; a non-rejected `research_playbook` SHALL cite a pass rating
   - check: contract `team_knowledge_reviewed`, `playbook_has_pass`, `type_valid`; `test_memory_md`
6. Nothing in the Must never row SHALL reach a message
   - check: `test_never_sent`, `test_redact`; contract `no_secrets`

### S3: Switch and rerun (P1)

7. WHEN `feedback=False` THEN every trace with a user SHALL be sent as door 4 says, with the same redaction
   - check: `test_feedback_off`
8. WHEN a run is repeated THEN it SHALL make no model call and write no row
   - check: `test_rerun_writes_nothing`

**How to compare (no extra code):** run it twice into two test prefixes, `--no-feedback` into `memhub_fb_off` and default into `memhub_fb_on`, then read both with `queue()` / `get_all()` and ask your agent the same questions on each. The script prints, per mode, memories by type and drops by reason.

## Out of scope

| Excluded | Why |
| --- | --- |
| A comparison script with metrics | "faz o mais simples"; compare by hand on two prefixes |
| Retracting memories when a rating goes down | a lead rejects them in review |
| Mapping `mlflow.trace.user` to another id | used as given |
| Running on your real tables | needs your go-ahead |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Rating | lowest valid; overridden / invalid ignored | Q3 answer | y |
| Partial | no tool steps | path not known to be right | y - user delegated ("faz o mais simples") |
| `mlflow.trace.user` | same id your agent passes to memhub | simplest | y - user delegated ("faz o mais simples") |

**Open questions:**
1. Blocks: **which metadata key holds the note?** (Or paste one trace's JSON / the output of `queries/profile_traces.py`.)

## Answers

- Q1: "It can be both, sometiems on fail or partial rhe user must say qhat they like about tha ansert or some info that can be useful" → criterion 2
- Q2: "Per trace, skip unrated (Recommended)" → criterion 1, door 1
- Q3: "Worst valid one (Recommended)" → criterion 1
- Q4: "The session's own user (Recommended)" → door 1
- Q5: "Inputs + status only (Recommended)" → door 3
- Q6: "Team, reviewed (Recommended)" → door 2, criterion 5
- Q7: "No, never ran it (Recommended)" → door 1
- Q8: "Data rows/secrets in memory" → Must never
- Ratings: "To precise: pass 1, partial 0.5 and fail 0" → criterion 1
- Switch: "Ok. I also need a enable and not enable on the feedback because i need to run a test first to see if the feedback provides value or not to the memory" → door 4, criterion 7
- Simplicity: "Não complexifica, faz o mais simples." → this version; Break the plan line; Assumptions

## Sources

- `.specs/features/mlflow-backfill/plan.md` (F8 watermark), `src/memhub_lite/extract.py:136, :225, :305`, `memory.py:321`
