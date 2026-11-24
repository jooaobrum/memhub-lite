# Ledger - recall@20 on stored-but-missed searches (general config)

Incumbent: `variants/final.yaml`, dev 77.0, recall@20 84.7, cluster 0/7. Receipt: `.agent-evals/runs/baseline/`.
Failure tags: `.agent-evals/failures.md`. Checks: `.agent-evals/check.py`.

| Round | Cluster | Hypothesis | Change | Result | Decision |
|---|---|---|---|---|---|
| 1 | 7 dev questions, coverage 1 and recall@20 0 | The question's form hurts: the vector leg is distracted by question words | Evaluator search call over the incumbent store, no re-extraction: A original, B question words stripped, C RRF(A,B), D vector-only, E RRF(A,D) | recall@20 all-dev A 84.7, B 84.7, C 84.7, D 85.7, E 83.7; cluster hits 0, 0, 0, 2 of 7 (D, from one flipped question), 0 | reject. Two attempts in one family; evidence ranks 31-127, so it is not a query-form problem |
| 2 | same | Memories lack the question's anchor words: the topic a reply reacts to ("after the accident") and the plain word for a preference ("favorite" for "top pick") | `variants/l6_anchor.yaml`: two sentences added to the extraction instructions; dev re-ingested | cluster 3/7 (q147, q40, q60: the predicted ones); recall@20 84.7 to 86.7; **accuracy 77.0 to 72.0** (10 flipped to wrong, 5 to right); control accuracy 79.6 to 73.1; abstention 55.1 to 40.8 (n=49); scope leaks 0; ungrounded 2 to 3; memories/session 18.4 to 18.7; write tokens +25% | **reject** (breaks the gate of dev >= 73 and abstention not worse). Kept as `l6_anchor.yaml` for the record. Held-out not touched |
| 3 | same | The round-2 damage came from one of its two sentences: split them | `l7_vocab.yaml` (plain-word sentence only), `l8_anchor.yaml` (topic-anchor sentence only); dev re-ingested, salt 0 | l7: cluster 3/7, **accuracy 72**, abstention 49.0, declined 6: fails the gate. l8: cluster 4/7, recall@20 89.8, accuracy 78, control 79.6, abstention 51.0, scope leaks 0, ungrounded 3, memories 680, ctx tokens +5% | l7 reject; l8 passes every gate, so resample before deciding |
| 4 | same | The l8 gain is real, not extraction noise | `--salt 1` on both `final` and `l8_anchor` (matched, same dev set) | `final` 77.0 / 72.0 accuracy, recall@20 84.7 / 88.8; `l8_anchor` 78.0 / 75.0, recall@20 89.8 / 85.7. Means: accuracy 74.5 vs 76.5, recall@20 86.8 vs 87.8. The incumbent alone moves 5 points of accuracy and 4 of recall@20 between salts; the difference between variants is smaller than that. Scope leaks 0 in all four runs | **keep the best** (contract): `l8_anchor` is the best candidate that passes every gate on both salts, but its gain is not distinguishable from noise. Held-out confirmation next |

## Next hypothesis
The mechanism works (3 of the 3 fixable cases) but the instruction also rewrites unrelated memories, and the extra
context makes the model answer unanswerable questions. Try it narrower: only the vocabulary sentence ("favorite",
"loves"), or the anchor only when the message begins with a reaction ("that", "it", "after"), and measure abstention in
the same round. Expect 1-2 of the 7. The remaining four are inference and multi-hop questions; they need a
synthesized memory (the dream, a curator) or a larger answerer context, outside the allowed levers. At n=100 one
question is 1 point of recall, so rerun a candidate with `--salt 1` before a decision.

## Next hypothesis (after round 6)
The cluster is mostly inference and multi-hop (4 of 7), which extraction wording cannot reach. The write-side family has failed
three times (l6, l7, l8), so switch families: (1) a read-side step the harness may take within top_k <= 20, such as answering from
a re-ranked 20 chosen by the answerer's own model call, or (2) was the `memory.md` entity lever, now tried and rejected (round 6). What is left inside the allowed levers is little: the
four inference and multi-hop questions need a synthesized memory, which is the dream or a bigger answerer context. Run any new
candidate with two salts from the start; one salt cannot tell a 4-point change from noise at n=100.
