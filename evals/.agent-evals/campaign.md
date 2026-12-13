mission: raise recall@20 on the stored-but-missed cluster (dev) without hurting the rest
incumbent: runs/baseline (variants/final.yaml)
budget: {rounds: 3, official_eval_runs: 2 dev + 1 held-out confirm, cost: one dev re-ingest per write-side candidate}
allowed_levers: [memory.md entity declarations, extraction instructions, evaluator search call (query, filters, top_k<=20)]
forbidden_levers: [src/memhub_lite/, grader, models, labels/data, scope args]
search_policy: {after_two_same_family_failures: switch_lever, after_four_total_failures: fresh_diagnosis}
evaluation_policy: round = cluster + sentinels + control (the whole of dev, since n=100 is already the round suite)
stop: [gate met, budget spent, levers cannot address the evidence]
