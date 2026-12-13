| Claim | Proof | Artifact | Pass |
|---|---|---|---|
| cluster recall@20 up | cluster.py on candidate answers.jsonl vs baseline | runs/<id>/cluster.json | more cluster questions with recall@20 = 1 than 0/7, beyond resample noise |
| rest not hurt | official summary.json | runs/<id>/summary.json | dev accuracy >= 73 and control-slice accuracy within ±4 |
| scope isolation | sentinel.py: each conversation's search never returns another's memories | runs/<id>/sentinel.json | 0 cross-scope hits |
| abstention / grounding / cost | summary.json + ingest.json | same | declined not up; ungrounded not up; cost ratios reported |
