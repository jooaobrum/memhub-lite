# Request (verbatim)

Make a pull oirgin main.
we are fine tuning the memory on the "general" part. Still need to adapt for domain the future.
Cluster: search misses: the evidence is stored (coverage = 1) but not in the top 20 (recall@20 = 0).
Goal: raise recall@20 on this cluster without widening what a caller can see
      (workspace_id / user_id scope unchanged) and without hurting the rest.
Allowed levers: memory.md (entity declarations), extraction instructions, and how the evaluator
      calls search (query, filters, top_k up to 20). Not src/memhub_lite/, the grader or the models.
Run: targeted suite (the cluster on dev) + safety sentinels (scope isolation, abstention, grounding
      drops, cost) + control sample (the rest of dev).
Deliver: one candidate, evaluator receipt, tagged failures, ledger update, next hypothesis.

Context: evals/README.md (harness, metrics, tuning history). The incumbent is
evals/variants/final.yaml (dev 77, held-out LoCoMo 60.0 with recall@20 80.0). Dev is LoCoMo
conversations 1-2 x 50 questions; held-out is --skip 2 --conversations 3 --questions 30, plus
LongMemEval 60. Decide on dev; touch held-out once, to confirm. Noise is about ±4 points at n=100.
Log each decision in evals/LEDGER.md.
