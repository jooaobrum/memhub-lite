# Eval spec
official_evaluation:
  command: uv run python evals/run.py run|qa --variant <name> --dataset locomo --conversations 2 --questions 50   # dev
  evaluator_code: evals/run.py + evals/memeval/{harness,data}.py (read-only for grading; git 59f16b4)
  grader: gpt-4o-mini, fixed (harness.GRADE_PROMPT)
  dataset: evals/data/locomo10.json sha256:79fa87e90f04081343b8c8debecb80a9a6842b76a7aa537dc9fdf651ea698ff4
  required_environment: OPENAI_API_KEY (.env), Docker (memhub-eval-pg)
  output: runs/<stamp>-<dataset>-<variant>/{manifest.json,answers.jsonl,summary.json}
splits:
  dev: LoCoMo conv-26, conv-30 x 50 questions (n=100), builder-visible
  heldout: --skip 2 --conversations 3 --questions 30 (n=90) + LongMemEval 60; touched once, to confirm
metrics: {accuracy: higher, recall@20: higher, coverage: not_lower, ctx_tokens: watch, dropped: watch, cross_scope_hits: must_equal_zero}
noise: "±4 points accuracy at n=100; recall@20 moves in 1-point steps (1 question)"
cluster: "coverage = 1 and recall@20 = 0 on the incumbent dev run: 7 questions"
