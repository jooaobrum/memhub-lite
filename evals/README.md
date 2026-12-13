# memhub-lite on public memory benchmarks

A harness to tune the **general** part of memhub-lite: the parts of extraction, reconciliation and search that don't
depend on a domain. Domain policy (a project's own `memory.md`) needs its own golden set. These benchmarks only check
that the general machinery keeps the right things, finds them again, and doesn't waste tokens doing it.

| Dataset | What it is | What it stresses |
|---|---|---|
| `locomo` | [LoCoMo](https://github.com/snap-research/locomo): 10 long two-person chats (~19 dated sessions, ~590 turns each), 1,540 questions (+446 unanswerable with `--adversarial`) | coverage over long histories, multi-hop, temporal |
| `longmemeval` | [LongMemEval](https://github.com/xiaowu0162/LongMemEval) oracle split (cleaned): 500 user/assistant histories holding only the evidence sessions | knowledge updates, temporal reasoning, abstention (`_abs`), preferences |

Both files download to `evals/data/` the first time they're used. The LoCoMo speakers are both people, so every turn
goes in as a `user` message prefixed with the speaker's name. LongMemEval keeps its own roles, so its
`single-session-assistant` questions measure memhub's rule that a fact said only by the assistant is not kept
(`assistant_only`). Low scores there are by design.

## Run

Needs `OPENAI_API_KEY` (from the environment or the repo's `.env`) and Docker. The harness starts a `memhub-eval-pg`
pgvector container and keeps it across runs. To use your own database instead, set `MEMHUB_EVAL_DSN` or pass `--dsn`.

```bash
uv run pytest evals/tests                       # the harness itself, offline

# quick: 1 conversation, 20 questions (about 7 minutes; sessions are ingested in order)
uv run python evals/run.py run --variant baseline --dataset locomo --conversations 1 --questions 20
# full LoCoMo (conversations ingest in parallel), LongMemEval sample
uv run python evals/run.py run --variant grounded --dataset locomo
uv run python evals/run.py run --variant grounded --dataset longmemeval --questions 120

# reference points: an answer from the whole transcript (no memory)
uv run python evals/run.py run --full-context --dataset locomo --conversations 1 --questions 20

# read-side tuning: re-ask over a run's stored memories with other search settings (no re-extraction)
uv run python evals/run.py qa --run evals/runs/<dir> --variant search_wide

uv run python evals/run.py compare evals/runs/*
uv run python evals/run.py drop --run evals/runs/<dir>   # free its tables
```

Each run writes `evals/runs/<stamp>-<dataset>-<variant>/` with `manifest.json`, `ingest.json` (events, drop reasons
and examples per conversation), `answers.jsonl` (one row per question, with the grader's reasoning), and
`summary.json` / `summary.md`.

## Metrics: each stage scored on its own

| Metric | Stage | Meaning |
|---|---|---|
| `coverage` | write | Share of questions where at least one evidence turn is cited (as quote evidence) by a stored memory. The ceiling for everything after it. |
| `memories/session`, `events`, `dropped` | write | How much is kept, how it was reconciled (ADD / MERGE / UPDATE), and why the rest was dropped, by reason code |
| `recall@k` | read | Share of questions whose top-k search hits cite an evidence turn |
| `accuracy` | answer | An LLM grader (gpt-4o-mini, kept the same for every variant) says CORRECT against the gold answer (LoCoMo / Mem0 "J" style). A plain "I don't know" to an answerable question is always WRONG. |
| `f1` | answer | Token F1 against the gold answer (strict; reported for comparison with papers) |
| `ctx tokens`, `write tokens` | cost | Memory text given to the answerer per question; extraction and reconcile tokens per run |

When `coverage` is low, the problem is extraction. When coverage is high but `recall@k` is low, it's search. When
recall is high but accuracy is low, look at the memory's wording (dates, names) or the answerer.

## Variants: what may change

A variant is a YAML file in `evals/variants/`. See `memeval/variant.py`. A variant that changes no prompt runs memhub
as shipped, with nothing patched.

| Key | Changes |
|---|---|
| `config` | Any memhub setting: `extraction.segment_max_user_turns`, `reconcile.duplicate` / `judge_band`, `search.min_similarity` / `hybrid` / `stopwords` |
| `extract_instructions` | The instruction sentence in `extract.prompt` |
| `plain_types` | Lists types as `fields {"content": "str"}` instead of JSON Schema properties |
| `show_dates` | Shows each message's timestamp in the extraction prompt |
| `judge_instructions` | The reconcile judge's instructions (`reconcile.ask`) |
| `top_k`, `models`, `memory` | Hits given to the answerer, chat and embedding models, and the memory.md (`memory/general.md` by default) |

The shipped variants build on each other: `baseline` → `plain_types` → `dated` → `grounded` (instructions) →
`slices_4`. `search_wide` is read-side only, for use with `qa`.

When a variant wins, copy the change into `src/memhub_lite/extract.py` or `reconcile.py`. Then update the mirrored
defaults in `memeval/variant.py`; `test_default_prompt_is_memhubs_own` fails until you do.

## Tuning without fooling yourself

- **Hold out data.** Tune on LoCoMo conversations 1-5 (`--conversations 5`), then confirm on the full set and on
  LongMemEval. A prompt tuned to one benchmark's phrasing won't carry over.
- **Noise.** Model calls are cached by (model, schema, prompt, `--salt`). Rerun a variant with `--salt 1`, `--salt 2`
  to resample extraction. Treat differences smaller than the spread between salts as noise. The answerer and grader
  are cached across variants on purpose, so they never add noise.
- **Cost.** One LoCoMo conversation is about 50 extraction calls (around 55k tokens with gpt-4o-mini). Read-side
  changes (`qa`) cost only answering and grading.
- **The benchmark is not the goal.** Both datasets reward remembering everything. Watch `memories/session` and
  `ctx tokens` next to accuracy. A variant that wins by storing everything is not better for a real domain.

## First results (2026-11-23, gpt-4o-mini + text-embedding-3-small)

LoCoMo: 2 conversations, 50 questions. LongMemEval: 60 questions (10 per type). Each variant was run twice; the two
runs differed by up to 4 points, so smaller differences are noise.

| Variant | LoCoMo acc | coverage | recall@10 | mem/session | LongMemEval acc | coverage | recall@10 |
|---|---|---|---|---|---|---|---|
| full context (no memory) | 54 | - | - | - | 68 | - | - |
| `baseline` (memhub as shipped) | **0** | 0 | 0 | 0 | **3** | 0 | 0 |
| `plain_types` | 20-24 | 49 | 43 | 4.8 | 37 | 59 | 53 |
| `dated` | 26-28 | 65-67 | 55 | 5.0 | 30-32 | 52-53 | 48-50 |
| `grounded` | **48-52** | 88 | 76-80 | 11.8 | **38** | 79 | 74 |
| `slices_4` | 46-50 | 94 | 76 | 16.2 | 37 | 79-81 | 76-78 |

At about 220 context tokens per question, `grounded` gets close to full context on LoCoMo; full context uses about
17,000. Defects found in memhub's general extraction with gpt-4o-mini:

1. **Types are shown as JSON Schema properties** (`{"content": {"title": "Content", "type": "string"}}`) and the model
   copies that shape back as the field's value, so every candidate becomes `invalid_fields` (0 of 218 kept). Fix:
   `plain_types`.
2. **`quotes` is optional in the `Candidate` schema** (it has a default), so the model leaves it out and memhub drops
   the candidate as `ungrounded` (67 of 121 on a LongMemEval sample). Fix: instructions that require a quote (in
   `grounded`), or make `quotes` required.
3. **Entities are invented when none are declared**: "the `entities` it is about" leads the model to tag `person`
   (96-258 `unknown_entity` drops per conversation). Fix: "only of the entity types listed" (in `grounded`).
4. **No message dates in the prompt**, so "last week" cannot become a date. `show_dates` helps on LoCoMo's temporal
   questions and is neutral on LongMemEval.
5. With default `ChatOpenAI`, `with_structured_output` uses strict `json_schema`, which rejects `Extraction`'s open
   `fields` dict (HTTP 400). Apps need `method="function_calling"`, or memhub should pass it.

`slices_4` keeps more (94% coverage) but does not answer better and costs about 1.7× the write tokens: smaller
slices are not worth it.

## Tuning round 2 (2026-11-23): gpt-6-luna, from the 52% `grounded` baseline

The dev set is LoCoMo conversations 1-2 with 50 questions each (n=100); it is the only data the changes were tuned
on. The held-out set is LoCoMo conversations 3-5 (`--skip 2 --conversations 3 --questions 30`, n=90) plus
LongMemEval (n=60). Every run in this round used the same gpt-4o-mini grader.
`uv run python -m memeval.buckets <run>` (run from `evals/`) splits a run's misses into: not stored, stored but not
in the top-k, declined, and wrong.

| Step | Changes | Side | Dev acc (n=100) |
|---|---|---|---|
| baseline `grounded` | gpt-4o-mini, 10 hits | - | 51 |
| `l1_luna` | gpt-6-luna for extraction, judge and answering | model | 68 |
| `l2_specific` | extraction keeps names, objects and numbers, and never leaves a relative date | memhub (write) | 71 |
| `l3_judge` | judge says `updates` only when the new memory makes the old one false | memhub (reconcile) | 68 |
| `l4_k20` on the L3 store | 20 hits instead of 10 | memhub (read) | **77** |
| `l5_reason` on the L3 store | the answerer reasons before answering | answerer | 77 (no gain, not kept) |

The same changes measured on other stores: L1 with 20 hits 73, L1 with 20 hits and reasoning 75, L2 with 20 hits 73.

**Final (`final.yaml` = L3 + 20 hits; every change is memhub-side), held out:**

| Held-out set | baseline `grounded` | `final` | Gain |
|---|---|---|---|
| LoCoMo conv 3-5 (n=90) | 35.6 | **60.0** | +24.4 |
| LongMemEval (n=60) | 43.3 | **70.0** | +26.7 |
| dev (n=100) | 51 | 77 | +26 |

Conversations 3-5 are harder than the dev pair for both setups, so compare each set only with itself. On
LongMemEval, `final` (70) beats gpt-4o-mini given the whole history (68), using 174 context tokens per question
instead of 5,800.

What the changes fixed:
- With gpt-4o-mini, half the misses were questions whose evidence was in the top 10 but whose answer was wrong or
  "I don't know". gpt-6-luna fixes most of them; on LongMemEval, multi-session accuracy goes from 20 to 90.
- The judge rewrote 14% of the baseline's memories into vaguer ones and dropped their dates ("pride parade on June
  26, 2023" became "a pride parade a few weeks ago"). The L3 judge stops that: 4 UPDATEs instead of 111 on the
  held-out set. The extra memories (17.4 per session instead of 13.1) only help when the answerer gets 20 hits.

Cost and what is left:
- On held-out LoCoMo, `final` stores 33% more memories and uses 1.4× the write tokens and 2.3× the context tokens.
- Search is now the main gap: on held-out LoCoMo, 12 of 90 questions have their evidence stored but outside the top
  20 (open-domain recall@20 is 62.5%), and 20 are retrieved but answered wrong.

Models: gpt-6-luna rejects `temperature` (the harness leaves it out for gpt-5/6 and o-series models).
gpt-5.6-luna refuses function tools on /v1/chat/completions unless `reasoning_effort` is `none`, so memhub cannot
use it through `ChatOpenAI` as is.

## Tuning round 3 (2026-11-24): the answerer, abstention (campaign 2)
LoCoMo's unanswerable questions (category 5, "not mentioned") swap a person or a detail; the incumbent answers them 30-55% correctly. `campaign2/evaluate.py` scores a stored run
with any answer variant (`answer_style` in a variant: `short`, `reason`, `grounded`, `adaptive`, `adaptive_grounded`, `person`, `adaptive_person`, `adaptive_premise`).
`variants/final_c2.yaml` (`adaptive_person`) lifts abstention to 77-82 on four sets with accuracy within the noise and no more declined answerable questions; see LEDGER.md.
