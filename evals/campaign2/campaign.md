mission: abstention first, then accuracy, on dev2; two salts for every decision
incumbent: variants/final.yaml
splits:
  dev1: LoCoMo conv 1-2 x 50 (campaign 1's dev; stores kept, answer-side tests are free)
  dev2: "--skip 5 --conversations 3 --questions 40" (conv 6-8, n=120) + up to 20 unanswerable per conversation
  holdout2: "--skip 8 --conversations 2 --questions 50" (conv 9-10, n=100) + unanswerable; never looked at until promotion
  old held-out: conv 3-5 and LongMemEval 60, once
budget: {rounds: 8, cost: "one ingest per write-side candidate per salt (about 170k extraction tokens per 2 conversations)"}
rounds:
  A (answer side, no re-extraction): a1_grounded (H1), a2_adaptive (H3), a3_both on dev1 stores (2 salts) and dev2 stores (2 salts)
  B (write side): x1_status (H2), x2_pref (H6), x3_both on dev2 (2 salts each); the best answer style on top
  C (combine and confirm): best write x best answer on dev2, then holdout2 once, old held-out once
search_policy: {after_two_same_family_failures: switch_lever, after_four_total_failures: fresh_diagnosis}
evaluator: "campaign2/evaluate.py (wraps the harness; reads a stored run, never changes it)"
stop: [target met and confirmed on holdout2, budget spent, levers cannot address the evidence]
