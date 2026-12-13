# Failure register - incumbent `final` on dev (cluster: coverage 1, recall@20 0; 7 of 100)

Rank = position of the first memory citing an evidence turn under top_k=200 (scratchpad diag, same store).

| Case | Tags | Evidence (from the traces) | Fixable by allowed levers? |
|---|---|---|---|
| conv-26-q42 national vs theme park | `inference_gap`, `no_lexical_overlap` | camping memories rank 31 and 127; the question never says "camping" | no |
| conv-26-q69 traits Melanie says Caroline has | `inference_gap`, `diffuse_evidence` | evidence is three compliments in different sessions; rank 108 | no |
| conv-26-q72 when did friend adopt | `label_mismatch` | a memory "buddy adopted in 2022" is rank 1 but cites another turn than D17:3; answer correct | no (metric artifact) |
| conv-26-q147 feeling after the accident | `missing_context_anchor` | memory "Family is super important to Melanie..." lacks "after the accident"; rank 56 | yes: name the topic |
| conv-30-q3 what Jon and Gina share | `multi_hop_synthesis` | four separate memories, ranks 58-111; no memory states the commonality | no |
| conv-30-q40 Jon's favorite dance | `vocabulary_gap` | memory says "top pick"; question says "favorite"; rank 53, vector leg only | yes: plain word |
| conv-30-q60 what dance makes Jon | `crowding` | many "Jon + dance" memories; rank 53 | partly |
