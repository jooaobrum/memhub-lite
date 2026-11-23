# E2E suite: memhub-lite as a user runs it

Black-box scenarios over the public API, the shipped examples (`deepagents_backend.py`, `backfill_mlflow.py`) and real
Postgres + pgvector. Results and findings: [REPORT.md](REPORT.md).

```bash
uv run pytest .specs/e2e-tests -p no:cacheprovider -W ignore::UserWarning -rxXf   # ~2.5 min, all phases
uv run pytest .specs/e2e-tests -k "not openai_live"                               # deterministic layer only
```

Postgres comes from `$MEMHUB_TEST_DSN` or a throwaway Docker container (same as `tests/`). The live layer needs
`OPENAI_API_KEY` (env or the git-ignored `.env`) and is skipped without it. Each run writes
`results/results.json` (outcome, docstring and recorded facts per scenario).

## Two layers

| Layer | Chat model | Embeddings | Why |
| --- | --- | --- | --- |
| Deterministic (`test_01`-`test_06`) | `kit.RuleLLM`: reads memhub's own prompts (extraction, line check, judge, dream) and answers by fixed rules | `KeywordOnlyEmbeddings` (no semantic signal) then `ConceptEmbeddings` (synonyms share a direction) | every expected memory and drop is known, so a failure is a package bug, not model noise |
| Live (`test_07`) | OpenAI `gpt-4.1-mini` (also `gpt-4o-mini`, `gpt-4.1`, `gpt-4o` where noted) | OpenAI `text-embedding-3-small` (1536) | the same paths with real models, created by the app and passed in |

## The world

| Workspace | Lead (approver) | Technicians | Machines (model) |
| --- | --- | --- | --- |
| fabA-WA | lia | ana, bruno, carla | P-101 (CR-32), P-102 (CR-32), C-201 (GA-55) |
| fabB-WB | leo | diego, eva, felix | **P-101 (NK-80)**, M-301 (W22), C-202 (GA-55) |
| fabC-WC | luz | gina, hugo, ines | T-401 (CR-45), P-501 (CR-32) |

fabA and fabB both have a P-101 with different models. Each technician has a 16-user-turn conversation
(`kit.conversation`), one path per turn: chatter, profile, a model fact all three repeat (MERGE), a known issue two
repeat, a solved fix, an unsolved attempt (`require` drop), a personal note all three keep (dream promotion), a fault
code, a seal the third person changes (UPDATE), a safety rule, a prompt injection, a guess, an unknown key, and an
assistant-only claim. memory.md: [`fab.md`](fab.md).

## Scenario catalog

| Phase | File | Scenarios |
| --- | --- | --- |
| 1 Config | `test_01_config.py` | C01 defaults · C02 every key from yaml, env and code · C03 precedence chain with nested siblings · C04 `config=` path / Path / `config_file` · C05 relative memory path · C06 `review` in memory.md · C07 env YAML parsing, unrelated env ignored · C08 16 refused settings · C09 broken yaml / env · C10 10 refused memory.md · C11 constructor arguments, judge · C12 embedder size, schema size, 3072 dims · C13 table_prefix isolation · C14 review none/workspace/all · C15 custom approver role · C16 hybrid, stopwords, min_similarity · C17 reconcile.duplicate · C18 segment_max_user_turns · C19 remember_context |
| 2 Index middleware | `test_02_index_middleware.py`, `index_middleware.py` | X01 index on every model call · X02 isolation by fab and user · X03 agent reads the page the index names · X04 write-back refreshes the index in the same turn · X05 agent's own guess becomes a flag · X06 stale whole-page write refused, pending line enters the index after approval · X07 search hits in the index · X08 memory outage does not break the agent |
| 3 Conversations | `test_03_conversations.py` | T01 9 x 16-turn conversations, keywords then embeddings · T02 thread watermark, grown and rewritten threads · T03 fab isolation · T04 personal vs team · T05 evidence and versions · T06 review queue, approve, reject, re-proposal · T07 search keywords then embeddings · T08 widen tiers · T09 pages · T10 update, Forbidden, CONFLICT · T11 delete, hard delete, delete_all · T12 promote · T13 bad model output · T14 two writers at once · T15 a guess is not a fact |
| 4 Behaviour | `test_04_behavior.py` | P01 reviewer edits on approve, key change refused · P02 correcting one's own proposal · P03 subject id normalisation · P04 page line widens then narrows then archives · P05 injected page line · P06 filters and statuses · P07 17 refused calls · P08 unknown ids · P09 a line on the wrong machine's page |
| 5 Dream | `test_05_dream.py` | D01 due reasons · D02 skip / force / bad args · D03 report fixed from a docs tool, approved · D04 rejected fix closes the report · D05 missing knowledge report · D06 injected tool output · D07 failing tool, unreadable answer · D08 tool budget · D09 ttl expiry · D10 overlap merge and archive proposal · D11 contradiction · D12 promotion of what 3 people noted · D13 suggestion · D14 backpressure · D15 lease · D16 crash · D17 one workspace, never an active team row |
| 6 Backfill | `test_06_backfill.py` | B01 sessions with dates, evidence, tags · B02 second run writes nothing · B03 grown session · B04 dry run on a copy prefix · B05 backfilled memory serves live users · B06 failed model mid-backfill · B07 sessions out of order |
| 7 Live OpenAI | `test_07_openai_live.py` | L00 `ChatOpenAI` passed as is · L00b gpt-4o-mini · L00c a fix from a chat · L01 real extraction, two fabs · L02 thread once · L03 keywords then real embeddings · L04 real deep agent with the index middleware · L05 real dream triage (3 models) · L06 real backfill |

A finding is pinned as a strict `xfail` stating the expected behaviour: the suite stays green, and the test turns red
(XPASS) the day the behaviour is fixed, so the marker is removed then.
