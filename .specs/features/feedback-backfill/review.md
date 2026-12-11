# Review - feedback-backfill

Reviewed: 2026-12-11. Scope: every commit after cedfda2 (bbc17c5..fee8424), working tree clean. Dev: local Postgres 16 + pgvector at 127.0.0.1:5498, fake models.

## Verdict

**Ships with fixes.** The contract checks pass and match proof.md exactly. The request, the plan's doors and criteria 1-8, and the Must never row are built as the plan says. Two paths lose rated feedback without saying so:
- a rated trace with no session tag is dropped and never reported;
- a later same-verdict note is never read if MLflow lists it before the note already stored.

Probes ran on `review_` prefixes, which were all dropped afterwards (`pg_tables LIKE 'review_%'` = 0).

## Contract checks vs proof.md

```
$ MEMHUB_TEST_DSN=postgresql://postgres:memhub@127.0.0.1:5498/postgres uv run pytest -s -q tests/test_feedback_backfill.py
contract {"feedback_backfill.cites_trace_and_rating": 0, "feedback_backfill.no_secrets": 0, "feedback_backfill.playbook_has_pass": 0, "feedback_backfill.team_knowledge_reviewed": 0, "feedback_backfill.type_valid": 0}
36 passed in 0.54s
```

This is the same as proof.md: the same 5 rule ids, all 0, and 36 passed. No rule fails.

## Findings

### F1 - A rated trace with no `mlflow.trace.session` is silently lost (rows lost, unreported)

`sessions()` (`examples/research/backfill_feedback.py:59-61`) keeps only traces that have a session tag. A trace with a user and a valid rating but no session tag:
- never reaches `run()`;
- does not appear in its result or in `summary()`;
- is not reported as skipped.

Criterion 1 requires every trace that is not sent to be "skipped and reported", and the plan lists the session tag as *assumed*, not verified. Probe (a run on a fresh `review_` prefix, script `/tmp/claude-0/s/382916871621/scratchpad/probe.py`, P1):
- t1 has user `ana`, a pass rating with a note, and no session tag;
- t2 is in session s2 with a fail rating.

```
P1 results: {"t2": {"verdict": "fail", "events": "[]", "dropped": "[]"}}      # t1 absent
P1 summary: {'traces': {'fail': 1}} model calls: 1
SELECT thread_id FROM review_…_runs  ->  [('s2/t2/fail',)]
```

The same applies with `feedback=False`. Fix: report these traces as `{"skipped": "no session"}`, or fall back to the trace id as the session.

### F2 - A later same-verdict note is never read when MLflow lists it before the stored one (feedback lost, criterion 3)

The notes are sent in the order of `trace.info.assessments` (`messages_of`, `ratings`). They are not sorted by `create_time_ms`. A second rating with the same verdict keeps the same thread `<session>/<trace>/pass`.

memhub's watermark (`extract.unseen`) finds the stored last message at its last position and sends only the messages after it. If the new note comes before the old one in the list, nothing is sent: no model call, and the watermark moves on. Probe (P2, fresh `review_` prefix):
- run 1 has `[a1 pass "use sales.orders_v2"]`;
- run 2 has `[a2 pass "always show totals in BRL" (created 59 min later), a1]`.

```
P2 run 2: {'t1': {'verdict': 'pass', 'events': '[]', 'dropped': '[]'}} model calls: 1   # no call for the new note
P2 messages run 2 would send: ['revenue by region?', 'Feedback (pass): always show totals in BRL', 'Feedback (pass): use sales.orders_v2']
SELECT thread_id, message_count, counts FROM review_…_runs -> [('s1/t1/pass', 2, {'events': 0, 'dropped': 0, 'messages': 2})]
SELECT type, content FROM review_…_memory -> []
control, a2 appended after a1: model calls 2, memory -> [('preference', 'totals in BRL')]
```

This finding depends on how MLflow orders `assessments`, which could not be checked here (mlflow is not installed and there is no server). The code makes no ordering assumption of its own. Fix: sort `kept` by `create_time_ms` (then by id) before building the messages.

## Notes

- The `cites_trace_and_rating` rule only counts rows with a rating but no trace. The code always adds the trace, so the rule cannot fail. It does not check the plan's "one rating of that trace".
- The `no_secrets` rule uses the same regex as `redact()`, so it only shows that the redaction ran, not that secrets are absent. Forms outside the list pass both, e.g. Portuguese `senha: hunter2xx` / `chave=abc123456`, or `password is hunter2xx` (probe P3).
- Masking applies only to strings that contain a SQL keyword. Non-SQL tool inputs reach the model as is (P3: `get_customer (ok) {"customer": "ACME Corp", "customer_id": 4711823, "filter": "amount > 125000 and name = 'Jose Silva'"}`). The plan's "numbers of 3+ digits → ?" was read as SQL-only, and `test_mask` encodes that reading. Worth confirming with the user against the Must never row "Data rows/secrets in memory".
- Nothing in the code stops a `research_playbook` from a fail or partial trace. It relies on the prompt and on review, and `test_playbook_rule_catches` shows the model can still write one (candidate, contract count 1). On a real run, `playbook_has_pass` can fail, which is detection rather than prevention.
- When a rating goes down (pass to fail, or overridden), the memories from the pass thread stay, and their evidence still cites the now-invalid pass assessment. The plan accepts this (out of scope: the lead rejects them), but `playbook_has_pass` then passes on a pass rating that is no longer valid.
- If `add` raises after some writes, or returns `bad_output` for one slice of several, `forget()` deletes the whole watermark. The next run re-extracts what was already written, which gives extra MERGE versions, or duplicates if the model rewords. The summary also drops the events of a `failed` trace that were in fact written.
- `forget()` on a thread that already had a watermark (a new note on a pass thread whose retry failed) makes the next run resend the whole trace, not just the new note.
- The default `note_key=None` sends no note when the metadata holds two or more text values. The trace is still processed and the watermark advances, so a later `--note-key` run reads the notes. The open question (which key) still blocks the real run.
- The contract's `user_id` description says "else 'unknown'", but the code skips traces with no user. The contract text is stale.
- Ratings that are left out (unknown value) are only reported when no valid rating remains. A trace with `[1, 0.7]` silently drops the 0.7.
- The request text gets only `redact()`, not `mask()`. A user who pastes SQL literals in the question sends them; the plan scopes masking to tool inputs.
- Time zones are fine: request and rating times are converted from epoch ms to UTC ISO strings, and memhub treats naive stamps as UTC.
- The plan's "Tables written" points to `examples/research/feedback_backfill.odcs.yaml`, which exists but is unchanged since cedfda2 (`status: draft` although the plan was approved).
