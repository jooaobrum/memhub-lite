# Feedback-gated backfill: memory and research playbooks from rated MLflow traces

**Approved**: <not yet>
**Settled mid-build:** none
**Proof:** <not yet>
**Review:** <not yet>
**Fix pass:** <not yet>
**Break the plan:** round 1 - critical: 3, high: 4. All 7 confirmed in the code; each changed the plan:
C1 data values reach memory through the answer text and SQL literals → the answer is never sent, and literals in tool inputs are masked (door 3, criteria 6-7).
C2 secrets in JSON inputs pass the redaction and the contract regex → key-aware redaction on parsed inputs; the contract regex covers JSON, headers and DSNs (criterion 7, `no_secrets`).
C3 the reject guard rejects a good playbook when a non-pass trace MERGEs into it (`memory.py:321-325`) → no reject: non-pass traces are extracted with a project that has no `research_playbook` type (door 4).
H1 a failed model call (`extract.py:225-232`) still moves the watermark, so the trace is lost for good → the backfill deletes that thread's watermark and reports it; the next run retries (criterion 13).
H2 the guard did not survive a crash → the structural guard of door 4 needs no step after `add`; every run ends by running the contract's SQL rules on its own prefix (criterion 14).
H3 a re-rating by the same user is either outvoted (worst-wins) or never re-read (`extract.py:136`) → the latest rating per rater counts (criterion 3, open question 1); the verdict is part of the thread id, so a changed verdict is read again (door 1).
H4 `mlflow.trace.user` was never checked against the agent's `user_id` → blocks question in Source behavior; traces with no user tag are skipped (criterion 2).

## Problem

The research agent's past sessions sit in MLflow, many of them rated by the people who used them
(`user_feedback` assessments: `1` pass, `0.5` partial, `0` fail, with a note in the assessment's
metadata). None of it reaches memory. `examples/maintenance/backfill_mlflow.py` reads every session the
same way: it ignores the ratings, so a failed answer counts as much as an accepted one. It also reads
only the user message and the final answer, so the path that found an accepted answer (which table,
which query, which tool) is lost. Every new question repeats the exploration, the same as on the first
day. And the notes ("wrong table, use X", "the totals were right but the date filter was off") are the
most direct corrections anyone gave the agent, and nothing uses them.

When this ships, a team runs one backfill over its experiment. Each user's preferences and facts land
in their own memory. Team knowledge waits in the review queue for a lead: what a term means and where
it lives (`definition`), the steps that answered a kind of question (`research_playbook`, only from
answers rated pass), and paths that failed and why (`dead_end`). Once approved, the agent's `search()`
before answering hands it the path instead of the exploration. Unrated traces wait. Rerunning the
backfill writes nothing new; a trace rated later, or re-rated, is read on the next run.

## Must never

| Must never | Mechanism | Check |
| --- | --- | --- |
| "Data rows/secrets in memory" (Q8) | (1) tool span **outputs are never read**; (2) the **answer text is never sent** (it is where result values sit, C1); (3) tool inputs: every key that names a secret (`*key*`, `*token*`, `*secret*`, `*password*`, `authorization`, `*cookie*`, `*credential*`, `dsn`, `connection*`) has its value replaced by `[redacted]` on the parsed inputs, and inside SQL text every string literal becomes `'?'` and every number of 3+ digits becomes `?`; (4) every message is then text-redacted (emails, `Bearer`/`Basic` values, `key=`/`"key": "…"` forms, `sk-…`, `scheme://user:pass@`, signed-URL query strings); (5) team types wait for a lead's review | unit tests `test_tool_output_never_sent`, `test_answer_never_sent`, `test_redact` (each form in criterion 7), `test_sql_literals_masked`; contract `feedback_backfill.no_secrets`, which also runs at the end of every real run (criterion 14). The contract cannot see a data value that looks like plain words; that is what (1)-(3) and the review are for |

The other harms offered (unreviewed team memory, a rerun writing twice, a failed path stored as a
playbook) were not picked as must-never. Criteria still cover them: 10, 11 and 9.

## Source behavior

Nothing below could be profiled from here, because this session has no access to your MLflow. Every
row marked `assumed` is a **blocks** question, settled by running
`queries/profile_traces.py` (read-only: it prints counts and shapes, never values) and pasting the output.

| Behavior relied on | Verified by | Evidence |
| --- | --- | --- |
| People rate with `user_feedback`, stored as a number: `1` = pass, `0.5` = partial, `0` = fail | owner | user, 2026-12-11: "To precise: pass 1, partial 0.5 and fail 0". Number or text (`"1"`): profile `user_feedback_values` |
| The note sits in the assessment's metadata | owner | user, 2026-12-10: "+ feedback notes on metadata". **Which metadata key** is not known (blocks: profile `user_feedback_metadata_keys`) |
| The rater is the session's own user | owner | Q4: "The session's own user (Recommended)". Profile `rater_source_type_and_identity` confirms it |
| A user re-rating a trace adds a new assessment, or overrides or updates the old one | assumed | blocks: profile `ratings_by_same_rater_on_one_trace`, `user_feedback_overriding_another` |
| `mlflow.trace.user` is a real person, and **the same id your agent passes as `user_id` to memhub** | assumed | blocks (H4): profile `distinct_users`, `traces_without_user`, plus your answer to open question 2 |
| `search_traces` returns each trace's assessments in `trace.info.assessments`, with `overrides` / `valid` | assumed (MLflow 3 docs from memory) | blocks: profile `user_feedback_per_trace` |
| Tool calls are spans with `span_type == "TOOL"`, JSON-able `inputs`, and `status.status_code` | assumed | blocks: profile `span_types`, `tool_span_shape` |
| The request shape matches `backfill_mlflow.py` (`request.messages[-1].content`) | assumed | blocks: profile `request_shape` |
| Sessions are tagged `mlflow.trace.session` | assumed | blocks: profile `trace_tags` |

## Lineage

This reuses everything memhub already has: `add(infer=True)` extraction, grounding (assistant-only quotes
dropped, guesses kept out of team memory), reconcile, review routing and the per-thread watermark. It
changes **no line in `src/`**: the size budget (AD-050) has 10 lines left. The new code is one example
script and one `memory.md`, next to the existing maintenance example.

1. MLflow experiment (exists): traces, their spans, and `user_feedback` assessments
2. `examples/research/backfill_feedback.py` (new): groups traces by session, counts ratings, builds each rated trace's messages by its verdict, masks and redacts them, and skips traces with no counted rating or no user (doors 1, 3)
3. `Memory.add(messages, infer=True, thread_id="<session>/<trace_id>/<verdict>", evidence=[trace, ratings])` (exists), on one of two `Memory` objects over the same tables: **pass** traces use `examples/research/memory.md`; **partial and fail** use the same file without `research_playbook`, derived at run time (door 4)
4. `{p}_memory`, `{p}_runs` (exist, unchanged shape): the rows and the per-thread watermark. A thread whose extraction failed gets its watermark row deleted so the next run retries it (criterion 13)
5. End-of-run check (new): the contract's SQL rules run on the prefix just written, and the counts are printed (criterion 14)
6. A lead's `queue()` / `approve()` (exists), then the agent's `search()` before answering (exists)

```mermaid
flowchart LR
    A["1. MLflow traces + user_feedback"] --> B["2. backfill_feedback.py<br/>rate, build, mask, redact"]
    B -->|pass| C1["3. Memory: all types"]
    B -->|partial / fail| C2["3. Memory: no research_playbook"]
    C1 --> D["4. {p}_memory, {p}_runs"]
    C2 --> D
    D --> E["5. contract SQL rules"]
    D --> F["6. lead queue/approve, agent search"]
```

**Tables written**

| Table | Write mode | New / changed | Contract |
| --- | --- | --- | --- |
| `{p}_memory` (rows whose evidence holds `mlflow_assessment`) | append-only versions (memhub) | existing table, shape unchanged; new rows only | `examples/research/feedback_backfill.odcs.yaml` |
| `{p}_runs` (threads `<session>/<trace_id>/<verdict>`) | upsert per thread (memhub); the backfill deletes the row of a thread whose extraction failed | existing table, shape unchanged | same file |

**Changes underneath**

| Front | What changes |
| --- | --- |
| tables | none in shape. memhub-lite owns `{p}_memory` / `{p}_runs`; the contract covers only the backfill's rows. Deleting a `{p}_runs` row from outside `src/` is new: it only makes memhub read that thread again |
| existing data | nothing. The plain backfill was never run on real tables (Q7: "No, never ran it"). The real backfill run is a go-ahead step, not part of this build |
| shared code | none. `src/` is untouched; `examples/maintenance/backfill_mlflow.py` and its `memory.md` are untouched (AD-040: tests read them) |

## One-way doors

| Door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. One thread per rated trace and verdict | `thread_id = f"{session}/{trace_id}/{verdict}"`, `run_id = session`, `user_id = tags["mlflow.trace.user"]`. One `add` per rated trace | thread per session (as `backfill_mlflow.py` does): a trace rated after a later trace was read would never be extracted. Thread per trace without the verdict: an upgrade from fail to pass sends the same last message (the note), so `unseen` returns nothing (H3, `extract.py:136`). Cost: a trace is extracted without the earlier turns as context (F8 Out of scope); a changed verdict extracts the trace again, and reconcile MERGEs what repeats |
| 2. Research memory types | `examples/research/memory.md`: `fact` and `preference` (user scope, `review: false`); `definition {term, meaning, source}`, `research_playbook {question_pattern, steps: list[{tool, action, detail}], outcome}` with `require: {outcome: solved}`, and `dead_end {attempt, why_failed}` (workspace scope, `review: true`) | adding them to `examples/maintenance/memory.md`. That's a different domain, and tests read that file (AD-040) |
| 3. Message shape per rated trace | in order: `user`: the request text; `tool` (pass only): `"<tool name> (ok)"` or `"<tool name> (error)"` followed by the masked, redacted JSON inputs, at most 2,000 chars, one per TOOL span in start order; `user`, one per note: `"Feedback (<verdict>) on this answer: <note>"` at the rating's time. **No answer text, no tool output, no error text** (an error message can quote data, C1). Timestamps are the trace's request time | sending the answer (C1: result values land in fields grounded by the user's quote). Sending tool outputs (Q5: "Inputs + status only") |
| 4. Playbooks only from pass, by construction | two `Memory` objects on the same db and `table_prefix`: `pass_mem` with `memory.md`, and `rated_mem` with a copy written to a temp directory at run time, whose frontmatter has no `research_playbook` and whose prompt line about playbooks is removed. Evidence: `[{"kind": "mlflow_trace", "id": trace_id}] + [{"kind": "mlflow_assessment", "id": a.assessment_id, "value": "pass" \| "partial" \| "fail", "score": 1 \| 0.5 \| 0} per counted rating]` | rejecting playbook candidates after `add` (C3: a MERGE into a good playbook returns that playbook's id, so it was rejected; H2: lost on a crash). Prompt text alone: the model can still propose one |

| 5. Feedback switch | `run(..., feedback=True)`, CLI `--feedback` / `--no-feedback`, env `BACKFILL_FEEDBACK=1\|0`; **no default in `main()`**: it refuses to start until one is given. `feedback=False`: every trace with a user is sent the way a pass trace is (request + masked, redacted tool steps; never the answer or outputs), on `pass_mem`, with no notes, evidence `[mlflow_trace]` only, thread `<session>/<trace_id>/all`, and nothing skipped for its rating. Same redaction, same types, same review in both modes, so the comparison measures only the feedback | a switch that also changes redaction or types: the test would no longer isolate the feedback. A silent default: a run on the real prefix in the wrong mode is not undone (both modes' threads differ, so switching later extracts everything again and reconcile MERGEs) |

- Nothing else in this change is hard to reverse: it writes only on a test prefix until you give the go-ahead.

## Criteria

### S1: One rated trace, end to end (P1)

1. WHEN a trace has a counted `user_feedback` rating and a user tag THEN the backfill SHALL call `add(infer=True)` once for it, with door 1's ids and door 4's evidence
   - session s1, trace t1 rated `1`, user ana → one `add` on `pass_mem`, thread `s1/t1/pass`; evidence `[mlflow_trace t1, mlflow_assessment a1 pass 1]`
   - check: `test_one_rated_trace`; contract `feedback_backfill.cites_trace_and_rating`, `feedback_backfill.rated_trace_read`
2. IF a trace has no counted rating, or no `mlflow.trace.user` tag THEN it SHALL not be sent and SHALL be reported as skipped (`unrated`, `no user`); WHEN it is rated before a later run THEN that run SHALL extract it
   - s1: t1 unrated, t2 `1` → run 1 sends only t2. Rate t1 `0` → run 2 sends only t1 (strong case: the trace before t2's watermark). t3 rated but untagged → `skipped: no user`
   - check: `test_late_rating_is_read`, `test_report`
3. A rating SHALL count when its name is `user_feedback`, it is not overridden by another, it is not marked invalid, and its value is exactly `1`, `0.5` or `0`, as a number or as trimmed text (a bool is not a number here). The value SHALL map to a verdict: `1` → `pass`, `0.5` → `partial`, `0` → `fail`. Per rater (assessment source id), only the **latest** counted rating SHALL count; across raters, the trace's verdict SHALL be the lowest; the notes of all ratings that count SHALL be sent
   - `[1, 0]` from two raters → fail, two notes; ana rates `0`, then later `1` → pass, only the later note (strong case for H3); `[1 overridden by 0.5]` → partial; `1.0` → pass; `" 0.5 "` → partial; `0.7`, `True`, `None` → not counted, reported `skipped: unknown value ...`
   - check: `test_verdict` (each branch, per L-004 and L-007)
4. WHEN a trace's verdict changes between runs THEN the next run SHALL extract it again under the new verdict's thread
   - t1 `0` → run 1 on `rated_mem`, thread `s1/t1/fail`; re-rated `1` → run 2 on `pass_mem`, thread `s1/t1/pass`, with its tool steps
   - check: `test_rerating_is_read`

### S2: What each verdict sends (P1)

5. The backfill SHALL build each rated trace's messages as door 3 says
   - pass with 2 TOOL spans (one error) and a note → user, tool `run_sql (ok) {...}`, tool `search_docs (error) {...}`, user note; partial and fail → user, note
   - check: `test_messages_per_verdict`
6. IF a note is empty or missing THEN no note message SHALL be sent; WHEN a note is present on any verdict THEN it SHALL be sent, so what the user liked on a partial or failed answer can be kept (Q1)
   - fail with note "the region filter was right, but use sales.orders_v2" → the note is sent and can ground a `definition` and a `dead_end`
   - check: `test_messages_per_verdict`
7. The backfill SHALL never send a TOOL span's outputs, its error text, or the trace's answer; it SHALL mask SQL literals and redact secrets as the Must never row says, and cut a tool input at 2,000 chars
   - every output and every answer holds `"CANARY-1"` → no message contains it, on all three verdicts
   - `SELECT * FROM sales.orders WHERE customer = 'ACME Corp' AND amount > 125000` → `... WHERE customer = '?' AND amount > ?`
   - `{"api_key": "XYZ123456", "headers": {"Authorization": "Basic dXNlcjpwdw=="}, "dsn": "postgresql://u:pw@h/db"}` → each value `[redacted]`, the keys kept
   - in text: `ana@corp.com`, `Bearer abc.def.ghi12`, `"password": "hunter2xx"`, `token=abc123456`, `https://x/y?sig=abcd1234&se=1`, `postgresql://u:pw@h/db` → `[redacted]`; a 5,000-char input → 2,000 chars
   - check: `test_tool_output_never_sent`, `test_answer_never_sent`, `test_sql_literals_masked`, `test_redact`; contract `feedback_backfill.no_secrets`

### S3: Research memory types and review (P1)

8. `examples/research/memory.md` SHALL declare door 2's types, and its prompt SHALL say: a `research_playbook` comes only from tool steps, with `outcome: solved`; a `dead_end` comes from a note or a tool error that says a path failed; what a note praises or states is kept on any verdict; values (names, amounts, ids) are never kept, only tables, columns, tools and steps
   - check: `test_research_memory_md` (loads it; one fake-model extraction per type is grounded and kept)
9. `rated_mem` SHALL have no `research_playbook` type, so a partial or fail trace SHALL never write one, not even by MERGE into an existing one
   - fail trace, fake model proposes a playbook → dropped `invalid_fields: unknown type 'research_playbook'`; a pass playbook already stored is untouched
   - check: `test_no_playbook_from_rated`; contract `feedback_backfill.playbook_only_from_pass`
10. `definition`, `research_playbook` and `dead_end` SHALL be workspace memories that wait for review; `fact` and `preference` SHALL be the session user's, active at once
    - check: contract `feedback_backfill.team_knowledge_reviewed`, `feedback_backfill.type_valid`; `test_research_memory_md`

### S4: Rerun, failure and report (P1)

11. WHEN the backfill runs again over the same traces and ratings THEN it SHALL make no model call and write no memory version
    - check: contract `feedback_backfill.rerun_writes_nothing`
12. `run(pass_mem, rated_mem, client, experiment, *, workspace_id)` SHALL return per trace: `verdict`, `events`, `dropped`, or `skipped` / `failed` with its reason, so the copy-prefix dry run shows what would be written
    - check: `test_report`
13. IF an `add` returns a `bad_output` drop, or raises THEN the backfill SHALL delete that thread's `{p}_runs` row, report the trace as `failed`, and go on; the next run SHALL extract it again
    - fake model fails both tries on t1 → `failed`; next run with a working model → t1's memories written; a trace that worked is not read again
    - check: `test_failed_trace_retried`; contract `feedback_backfill.no_failed_left`
14. WHEN a run ends THEN the backfill SHALL run the contract's SQL rules on its prefix and print each rule id with its count; a non-zero count SHALL make `main()` exit non-zero
    - check: `test_end_of_run_check` (a seeded bad row makes `playbook_only_from_pass` count 1)

### S5: Does the feedback add value? Switch and comparison (P1)

15. WHEN `feedback=False` THEN the backfill SHALL send every trace with a user as door 5 says, and `rated_trace_read` / `playbook_only_from_pass` SHALL not apply to its rows (they cite no rating); every other rule SHALL pass
    - same fake experiment in both modes: on → t1 (`0`) sends user + note on `rated_mem`; off → t1 sends user + tool steps on `pass_mem`, no note; the unrated t2 is skipped on, sent off
    - check: `test_feedback_switch`; contract `feedback_backfill.no_secrets`, `team_knowledge_reviewed`, `type_valid` in both modes
16. IF `main()` is given neither `--feedback` nor `--no-feedback` (nor the env) THEN it SHALL exit with a message naming them, before any read or write
    - check: `test_main_needs_mode`
17. `examples/research/compare_feedback.py` SHALL, for a cutoff date, backfill the traces before it twice, into `<prefix>_fb_on` and `<prefix>_fb_off`, approve every waiting candidate in both copies (as a test lead, copies only), and score both on the **held-out traces after the cutoff rated pass**:
    - `hit@5`: share of held-out requests whose `search(request, top_k=5)` returns at least one memory
    - `tool_recall@5`: share of a held-out trace's tool names that appear in its 5 hits, averaged over traces
    - `bad_share`: share of stored memories whose evidence cites only traces rated fail (off mode can store them; on mode only through notes)
    - size and cost: memories by type, drops by reason, extraction calls
    - a blind sample: 30 memories from each copy, shuffled, written to `compare_sample.csv` with a hidden column for the mode, for a person to mark useful or not
    and print one table with both modes side by side
    - fake experiment: 10 sessions before the cutoff, 4 rated-pass traces after → both copies built, every metric printed, the real prefix untouched
    - check: `test_compare` (fake models, dev Postgres)

## Out of scope

| Excluded | Why |
| --- | --- |
| Retracting memories when a rating goes down after extraction (pass → fail) | the new verdict is read again (criterion 4), but the playbook from the pass stays until a lead rejects it. Needs a decision (open question 3) |
| Earlier turns of the session as context for a trace | F8 Out of scope, unchanged; door 1 trades it for late ratings |
| Any change in `src/` (for example, quote lookup in `tool` messages, or a watermark that stays put on `bad_output`) | size budget AD-050. `_cite` falls back only to user and assistant messages, so a playbook whose quote cites a wrong message id is dropped as `ungrounded` rather than re-found; criterion 13 covers the watermark from outside |
| Running on your real tables | needs your go-ahead (Guardrails: Cost) |
| Promoting a user memory to the team when several users repeat it | the dream already does this; unchanged |
| Ratings from people other than the session user | Q4: raters are the session's own users |
| Choosing the winner automatically | the numbers and the blind sample go to you; whether feedback earns its place is your call |
| Scoring answer quality with a model judge | needs a golden set for your domain; the metrics above need none. Possible next step |
| Detecting data values in prose | no rule can tell "ACME Corp" from a table name; prevented upstream (Must never 1-3) and by the lead's review |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Tool steps on partial ratings | not sent | a partial answer's path is not known to be right; its note still goes in | n (open question 4) |
| Redaction keys and patterns | the lists in Must never and criterion 7 | cover what Q8 named and the break round's cases; your tools may name secrets differently | n |
| SQL literal masking | strings and numbers of 3+ digits | keeps `LIMIT 10`, `> 0`, dates as `'?'`; playbooks need tables and columns, not values | n |

**Open questions** (asked when the plan is presented):
1. Q3 answered "worst valid one". The break round showed that, with raters being the session's own users (Q4), worst-wins keeps a rating the user later changed. Recommended: the latest rating per rater counts, and the lowest across raters (criterion 3). Keep worst-of-all instead?
2. Blocks (H4): is `mlflow.trace.user` the same id your agent passes as `user_id` to memhub (for example, both emails)? If not, what maps one to the other?
3. If a rating goes down after extraction (pass → fail), should the old playbook be flagged for the lead? Recommended: not now, Out of scope.
4. On a partial rating, send the tool steps too (as context for `definition` / `dead_end`; still never a playbook)? Recommended: no.
5. Blocks: the profile output from `queries/profile_traces.py`.
6. Comparison (criterion 17): are `hit@5`, `tool_recall@5`, `bad_share` and a blind sample of 30 per mode the right evidence for "the feedback provides value"? And which cutoff: recommended, the date that leaves the last 20% of rated-pass traces held out.

## Answers

- Q1 What each verdict lets in: "It can be both, sometiems on fail or partial rhe user must say qhat they like about tha ansert or some info that can be useful" → criteria 6, 8 (a note is sent and can be kept on every verdict); open question 4
- Q2 Granularity: "Per trace, skip unrated (Recommended)" → criteria 1, 2; door 1
- Q3 Many ratings: "Worst valid one (Recommended)" → criterion 3, refined per rater after the break round (open question 1)
- Q4 Rater: "The session's own user (Recommended)" → Source behavior; Out of scope
- Q5 Tool spans: "Inputs + status only (Recommended)" → door 3; criterion 7 (the error text is also left out after C1)
- Q6 Scope and review: "Team, reviewed (Recommended)" → door 2; criterion 10
- Q7 Prior run: "No, never ran it (Recommended)" → Changes underneath (thread ids need no namespace)
- Q8 Must never: "Data rows/secrets in memory" → Must never
- Rating values: "To precise: pass 1, partial 0.5 and fail 0" → Source behavior; criterion 3; door 4 evidence
- Switch: "Ok. I also need a enable and not enable on the feedback because i need to run a test first to see if the feedback provides value or not to the memory" → door 5; criteria 15-17; open question 6. ("Ok" is not read as approval: open questions 1-6 stand)

## Sources

- user messages, 2026-12-10/11, in this session: the request, Genie-style speedup ("speedup as genie ontology does")
- `.specs/features/mlflow-backfill/plan.md`: F8 doors 3-4 (watermark, example shape), binding
- `src/memhub_lite/extract.py:136` (`unseen`), `:225` (`extract` returns None on any error), `:305` (assistant-only drop); `src/memhub_lite/memory.py:321` (MERGE event), `:346-374` (`_learn` advances after `bad_output`)
- `.specs/STATE.md` AD-023, AD-040, AD-047, AD-050
