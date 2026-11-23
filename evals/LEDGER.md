# Ledger - recall@20 on stored-but-missed searches (general config)

Incumbent: `variants/final.yaml`, dev 77.0, recall@20 84.7, cluster 0/7. Receipt: `.agent-evals/runs/baseline/`.
Failure tags: `.agent-evals/failures.md`. Checks: `.agent-evals/check.py`.

| Round | Cluster | Hypothesis | Change | Result | Decision |
|---|---|---|---|---|---|
| 1 | 7 dev questions, coverage 1 and recall@20 0 | The question's form hurts: the vector leg is distracted by question words | Evaluator search call over the incumbent store, no re-extraction: A original, B question words stripped, C RRF(A,B), D vector-only, E RRF(A,D) | recall@20 all-dev A 84.7, B 84.7, C 84.7, D 85.7, E 83.7; cluster hits 0, 0, 0, 2 of 7 (D, from one flipped question), 0 | reject. Two attempts in one family; evidence ranks 31-127, so it is not a query-form problem |
| 2 | same | Memories lack the question's anchor words: the topic a reply reacts to ("after the accident") and the plain word for a preference ("favorite" for "top pick") | `variants/l6_anchor.yaml`: two sentences added to the extraction instructions; dev re-ingested | cluster 3/7 (q147, q40, q60: the predicted ones); recall@20 84.7 to 86.7; **accuracy 77.0 to 72.0** (10 flipped to wrong, 5 to right); control accuracy 79.6 to 73.1; abstention 55.1 to 40.8 (n=49); scope leaks 0; ungrounded 2 to 3; memories/session 18.4 to 18.7; write tokens +25% | **reject** (breaks the gate of dev >= 73 and abstention not worse). Kept as `l6_anchor.yaml` for the record. Held-out not touched |

## Next hypothesis
The mechanism works (3 of the 3 fixable cases) but the instruction also rewrites unrelated memories, and the extra
context makes the model answer unanswerable questions. Try it narrower: only the vocabulary sentence ("favorite",
"loves"), or the anchor only when the message begins with a reaction ("that", "it", "after"), and measure abstention in
the same round. Expect 1-2 of the 7. The remaining four are inference and multi-hop questions; they need a
synthesized memory (the dream, a curator) or a larger answerer context, outside the allowed levers. At n=100 one
question is 1 point of recall, so rerun a candidate with `--salt 1` before a decision.
