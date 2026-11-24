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

## Hypothesis backlog (diagnosis only, no runs; incumbent `final`, dev store `ev_85b31cd181`)
Buckets, dev n=100: correct 77, not stored 5, stored-not-in-top-20 4, declined 2, in top-20 but wrong 12. Held-out LoCoMo n=90: correct 54,
not stored 1, stored-not-in-top-20 12 (8 open-domain), declined 3, wrong 20. LongMemEval n=60: not stored 8 (all single-session-assistant, by
design), preference wrong 4 of 10. Memories: median 79 chars, 84% with no digit, 0% with a relative date left, 1 duplicate; 42-45% of
turns are cited by no memory, and those turns are short (median 88-96 chars against 165-206 for cited ones).

| # | Cluster | Evidence | Hypothesis | Lever (allowed?) | Predicted effect |
|---|---|---|---|---|---|
| H1 | Abstention: wrong-person questions answered (dev: 22 of 49 wrong; "Melanie's adoption" answered from Caroline's memories) | answers repeat the memory's content and ignore that it names another person | the answer prompt invites inference ("best inference", "decline only when none is relevant"); adding "the memories must be about the person asked about, else I don't know" lifts abstention without losing answerable questions | answerer prompt in harness: **not on the allowed list, needs approval** | abstention 55 to 70+, accuracy neutral; measure both |
| H2 | Not stored: short reactions, status updates and bare answers ("The store's doing great!", "It's Shia Labeouf!", praise with advice) | 5 dev misses; evidence turns are short; the extraction rule keeps only "durable facts" and skips small talk | extraction drops status updates and answers whose meaning sits in the previous turn; keep a status or answer as a fact when it states how something is going or answers a question, with the question's subject in the sentence | extraction instructions (allowed). Rounds 2-4 touched context and failed on noise, so this one must be tested on two salts and on abstention | coverage +3-4, accuracy +2-3 if abstention holds |
| H3 | Multi-hop/list questions answered partly ("what activities...": 7 of 12 wrong-in-top-20) | gold lists 3 items, the answer names 2; one date-difference answered 4.5 months for 6 | the answerer, not search, loses these; `reason` style fixed 2 multi-hop (7 to 5 wrong) but broke 3 temporal | answer_style per question category (harness, not on the allowed list) | multi-hop +8 on dev, temporal neutral if reasoning is limited to list and multi-hop questions |
| H4 | Held-out stored-not-in-top-20 (12 of 90, open-domain 8) is 3x the dev cluster | dev has 4-7 such questions, so any dev gain is 1-2 questions | the campaign needs a larger cluster to see an effect: use LoCoMo conversations 6-10, untouched so far, as a second dev and a clean held-out | evaluation split (needs approval, since the held-out role changes) | detection power, not accuracy |
| H5 | Open-domain "would X..." questions (dev q42, q69; held-out 8) | evidence is spread over several memories with no shared words | store a synthesized profile memory per person (interests, traits, plans) that the dream could write | the dream/curator is in `src/`: **outside the levers** | open-domain recall@20 +10 |
| H6 | LongMemEval preference (4 of 10 wrong) | answers are right in substance, wrong against a preference rubric | extraction keeps stated preferences as "X prefers/dislikes Y because Z" | extraction instructions (allowed) | preference +2-3 of 10 |

Protocol note: the incumbent alone scored 77 and 72 on two extraction salts, so a candidate needs two salts and a gain above that spread.

# Campaign 2 (worktree `campaign-2`, branch `jooaobrum/campaign-2`)
Contract and charter: `campaign2/`. Evaluator: `campaign2/evaluate.py` (reads a stored run; asks the run's questions plus 20-25 unanswerable
ones per conversation). Splits: dev1 (conv 1-2, stores kept), dev2 (conv 6-8, 120 questions + 60 unanswerable, 2 salts), holdout2 (conv 9-10, untouched).
Incumbent on dev2: accuracy 67.5 / 68.3, abstention 36.7 / 45.0, declined 15 / 11, recall@20 85.8 / 88.3. On dev1: 77.0 / 72.0, 55.1 / 49.0.

| Round | Cluster | Hypothesis | Change | Result (salt 0 / salt 1) | Decision |
|---|---|---|---|---|---|
| A1 | abstention (H1) | a decline rule on person and premise fixes wrong-person answers | `a1_grounded`: use memories only about the person asked, do not supply an assumed detail | dev1 accuracy 66 / 64, abstention 91.8 / 89.8, answerable declined 13 / 15 | reject: over-declines (accuracy -8 to -11) |
| A2 | list and duration answers (H3) | list matching memories first, answer at once otherwise | `a2_adaptive` | dev1 accuracy 78 / 76 (incumbent 77 / 72), abstention 51 / 57; dev2 67.5 / 71.7 (67.5 / 68.3), abstention 41.7 / 46.7 | pass, small gain (+2.5 dev1, +1.7 dev2), kept as a component |
| A3 | both | the two prompts together | `a3_both` | dev1 accuracy 72 / 65, abstention 89.8 / 85.7 | reject: inherits a1's over-declining |
| A4 | abstention, narrower | the damage came from the premise clause; keep only the person check | `a4_person` | dev1 72 / 71, abstention 83.7 / 73.5; dev2 65.0 / 65.8, abstention 75.0 / 80.0 | reject: accuracy -2.5 on dev2 mean |
| A5 | abstention + lists | person check plus list-first, inference kept | `a5_person_list` | dev1 79 / 67, abstention 75.5 / 77.6, declined 6 / 6; dev2 65.0 / 68.3, abstention 81.7 / 81.7, declined 14 / 13 | **pass every gate**; dev2 mean accuracy -1.25, abstention +40.9; answer-side candidate |
| A6 | abstention, stronger | add a premise rule that keeps would/likely questions inferable | `a6_premise` | dev1 74 / 70, abstention 87.8 / 89.8; dev2 65.8 / 66.7, abstention 88.3 / 91.7, declined 20 / 19 | reject: declined +6.5 over the incumbent on dev2 (gate +3) |

Scope isolation: 0 cross-scope and 0 other-user hits in all 20 evaluations. Note: the dev1 styles were chosen on dev1 and checked on dev2; dev2 was not looked at
during design. Harness change outside the answer prompts: a 90 s HTTP timeout on the OpenAI clients (two runs stalled for over an hour; the cache keys do not change).
| B1 | not stored (H2) | keeping status updates and short answers as facts recovers the dev "not stored" misses | `x1_status` ingested on dev2, salt 0, scored with `final` and `a5_person_list` | accuracy 66.7 (incumbent 67.5), abstention 30.0 (36.7), recall@20 84.2 (85.8); with a5: 65.0 / 78.3 (65.0 / 81.7); memories/session 21.4 (17.7, +21%) | reject: no gain, +21% memories |
| B2 | preferences (H6) | a prefers/likes/dislikes form with the reason helps preference-style questions | `x2_pref` ingested on dev2, two salts | salt 0 accuracy 69.2 (67.5), recall@20 84.2 (85.8); salt 1 65.8 (68.3), recall@20 84.2 (88.3), ungrounded 7 (2). Mean -0.4 | reject: inside noise, recall lower |
| C | confirm the answer-side candidate, once per set | `a5_person_list` on the unchanged extraction keeps its gain outside dev | `campaign2/evaluate.py` on the incumbent's stores of holdout2 (conv 9-10), the old held-out conv 3-5, and LongMemEval 60 | holdout2: accuracy 69.0 to 71.0, abstention 30.0 to 77.5 (n=40), declined 5 to 5; conv 3-5: 60.0 to 57.8, abstention 46.7 to 81.7 (n=60), declined 8 to 8; LongMemEval: 69.0 to 70.7, abstention n=2 so uninformative, declined 10 to 8; recall@20 unchanged (same stores); scope leaks 0 | **promote** `variants/final_c2.yaml` |

## Campaign 2: final state
Target met: abstention 36.7-45.0 to 81.7 (dev2), 30.0 to 77.5 (holdout2), 46.7 to 81.7 (conv 3-5), and 55.1 / 49.0 to 75.5 / 77.6 (dev1), against a target of 70.
Gates: scope hits 0; accuracy change on categories 1-4 is -1.25 (dev2 mean), -1.5 (dev1 mean), +2.0 (holdout2), -2.2 (conv 3-5): all inside the incumbent's own salt-to-salt spread (5 points);
answerable questions declined unchanged (13.5 against 13 on dev2, 5 against 5, 8 against 8); recall@20 unchanged by construction (the store and the search are the incumbent's).
What the change is: the harness's answer prompt (`answer_style: adaptive_person`), not memhub. Memhub's extraction, reconcile and search are final.yaml's. A product that answers
from memhub's hits needs the same two instructions in its own answer prompt: use a memory only if it is about the person asked, and list the matching memories before answering list and duration questions.
Not tried: H5 (a profile memory written by the dream), which needs `src/`. Not solved: the dev1 cluster of stored-but-not-found questions (the first campaign), and the 4 inference questions.
Cost: no write cost; answering uses the same 20 hits, about +90 output tokens per question for the list-first step.
Next hypothesis: abstention is now 78-82 and the remaining wrong cases are questions that swap a detail rather than a person; a 'detail names must match' check, tested against the 13 declined answerable questions so it does not trade them back.
