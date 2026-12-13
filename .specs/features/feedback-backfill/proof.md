# Proof - feedback-backfill

Run: 2026-12-11 - dev target: local Postgres 16 + pgvector 0.6.0 (`MEMHUB_TEST_DSN`, test prefixes), fake models - commit 2f7336a (after the fix pass)

## Contract checks

```
$ uv run pytest -s -q tests/test_feedback_backfill.py::test_contract
contract {"feedback_backfill.cites_trace_and_rating": 0, "feedback_backfill.no_secrets": 0, "feedback_backfill.playbook_has_pass": 0, "feedback_backfill.team_knowledge_reviewed": 0, "feedback_backfill.type_valid": 0}
1 passed in 0.07s
```

`rerun_writes_nothing` (custom rule): `tests/test_feedback_backfill.py::test_rerun_writes_nothing`, in the logic tests below. The secret regex rule also runs in `test_never_sent`, and `test_playbook_rule_catches` shows `playbook_has_pass` counts a bad row (1).

## Logic tests

```
$ uv run pytest -v tests/test_feedback_backfill.py
tests/test_feedback_backfill.py::test_verdict[rates0-fail-notes0-left0] PASSED
tests/test_feedback_backfill.py::test_verdict[rates1-partial-notes1-left1] PASSED
tests/test_feedback_backfill.py::test_verdict[rates2-pass-notes2-left2] PASSED
tests/test_feedback_backfill.py::test_verdict[rates3-pass-notes3-left3] PASSED
tests/test_feedback_backfill.py::test_verdict[rates4-partial-notes4-left4] PASSED
tests/test_feedback_backfill.py::test_verdict[rates5-pass-notes5-left5] PASSED
tests/test_feedback_backfill.py::test_verdict[rates6-None-notes6-left6] PASSED
tests/test_feedback_backfill.py::test_verdict[rates7-None-notes7-left7] PASSED
tests/test_feedback_backfill.py::test_verdict[rates8-None-notes8-left8] PASSED
tests/test_feedback_backfill.py::test_verdict[rates9-None-notes9-left9] PASSED
tests/test_feedback_backfill.py::test_note_key_and_rationale PASSED
tests/test_feedback_backfill.py::test_messages PASSED
tests/test_feedback_backfill.py::test_one_rated_trace PASSED
tests/test_feedback_backfill.py::test_skipped PASSED
tests/test_feedback_backfill.py::test_late_and_rerated PASSED
tests/test_feedback_backfill.py::test_memory_md PASSED
tests/test_feedback_backfill.py::test_redact[mail ana@corp.com now-mail [redacted] now] PASSED
tests/test_feedback_backfill.py::test_redact[Authorization: Bearer abc.def.ghi12-Authorization: Bearer [redacted]] PASSED
tests/test_feedback_backfill.py::test_redact[{"password": "hunter2xx"}-{"password": "[redacted]"}] PASSED
tests/test_feedback_backfill.py::test_redact[token=abc123456&x=1-token=[redacted]&x=1] PASSED
tests/test_feedback_backfill.py::test_redact[https://x/y?sig=abcd1234&se=1-https://x/y?sig=[redacted]&se=1] PASSED
tests/test_feedback_backfill.py::test_redact[postgresql://u:pw@h/db-postgresql://[redacted]@h/db] PASSED
tests/test_feedback_backfill.py::test_redact[key sk-abcdefghijklmnop1234-key [redacted]] PASSED
tests/test_feedback_backfill.py::test_redact[Authorization: Basic dXNlcjpwdw==-Authorization: Basic [redacted]] PASSED
tests/test_feedback_backfill.py::test_redact[use sales.orders_v2 for revenue-use sales.orders_v2 for revenue] PASSED
tests/test_feedback_backfill.py::test_mask PASSED
tests/test_feedback_backfill.py::test_never_sent PASSED
tests/test_feedback_backfill.py::test_feedback_off PASSED
tests/test_feedback_backfill.py::test_feedback_off_evidence PASSED
tests/test_feedback_backfill.py::test_failed_retried[failure0] PASSED
tests/test_feedback_backfill.py::test_failed_retried[failure1] PASSED
tests/test_feedback_backfill.py::test_add_raises PASSED
tests/test_feedback_backfill.py::test_rerun_writes_nothing PASSED
tests/test_feedback_backfill.py::test_summary PASSED
tests/test_feedback_backfill.py::test_contract PASSED
tests/test_feedback_backfill.py::test_playbook_rule_catches PASSED
tests/test_feedback_backfill.py::test_no_session_is_reported PASSED
tests/test_feedback_backfill.py::test_later_note_listed_first_is_read PASSED
============================== 38 passed in 0.61s ==============================
```

## Whole repository

```
$ uv run ruff check .
All checks passed!
$ uv run pytest -q
664 passed, 3 skipped in 25.81s
$ wc -l src/memhub_lite/*.py | tail -1   # size budget AD-050: unchanged
  4190 total
```

## Notes

- No existing table changes shape and no `src/` line changed, so there is no diff against a current version.
- 3 tests in `tests/test_example_memory.py` fail on `main` too when the test DSN has no password (`KeyError: 'password'`); the DSN above has one and they pass. Not caused by this change.
- Not run: a real backfill against MLflow and Azure OpenAI (no access from here; needs the go-ahead and the note key).
