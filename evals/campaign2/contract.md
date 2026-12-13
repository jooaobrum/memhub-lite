# Contract - campaign 2: abstention, short statements, list answers, preferences
Job: raise accuracy and abstention of the general memory config without hurting recall or scope. Domain `memory.md` still comes later.
Incumbent: `variants/final.yaml` (campaign 1 left it unchanged).
Allowed (approved by the user, 2026-11-24): the harness's answer prompt and answer styles (not the grader), extraction instructions,
`memory.md`, the evaluator's search call, the LoCoMo conversations 6-10 as new dev2 / holdout2.
Forbidden: `src/memhub_lite/` (so H5, the dream/profile memory), the grader, the models, the labels and data, scope arguments.
Gates (all two-salt means against the incumbent on the same dev2 stores):
- scope: cross-scope hits = 0 and other-user hits = 0 (hard);
- accuracy on categories 1-4 not below the incumbent's mean by more than 2 points (hard);
- recall@20 not below the incumbent's by more than 2 points (hard);
- answerable questions declined: not more than +3 over the incumbent (hard);
- ctx tokens and write tokens: reported; more than +20% needs a matching gain.
Target: abstention (LoCoMo category 5, answered correctly only by declining) >= 70, from about 50-55, with the gates met.
Keep the best (carried over): without the target, promote the best candidate that meets every gate; otherwise the incumbent stays.
Promotion: holdout2 (conversations 9-10), touched once per finalist, plus the old held-out (conversations 3-5, LongMemEval) once.
Authority to change gates: the user.
