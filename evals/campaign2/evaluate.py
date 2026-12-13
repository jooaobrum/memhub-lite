"""Campaign 2 evaluator: one stored run x one answer variant -> `eval-<label>.json` in the run folder.

    uv run python campaign2/evaluate.py --run runs/<dir> --answer <variant> [--label x] [--adv 20]

Asks the run's own questions (categories 1-4, the ones in its answers.jsonl) plus up to `--adv` unanswerable ones per
conversation (LoCoMo category 5, gold "not mentioned": CORRECT only when the answer declines). The store is read, never
changed. The grader and memhub's code are the harness's own. Also checks scope isolation: every hit of every search is
one of the caller's own memories, and another user in the same workspace sees nothing.
"""
from __future__ import annotations

import argparse, dataclasses, json, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVALS = HERE.parent
sys.path.insert(0, str(EVALS))
import run as R  # noqa: E402
from memeval import data, harness, variant  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--run", required=True)
    p.add_argument("--answer", default="final", help="variant: top_k, answer_style, models")
    p.add_argument("--label")
    p.add_argument("--adv", type=int, default=20)
    p.add_argument("--workers", type=int, default=8)
    a = p.parse_args()
    R.dotenv()
    out = Path(a.run)
    man = json.loads((out / "manifest.json").read_text())
    store_v = variant.load(man["variant"]["name"])
    av = variant.load(a.answer)
    v = dataclasses.replace(store_v, top_k=av.top_k, answer_style=av.answer_style, models=av.models)
    label = a.label or a.answer
    std = {json.loads(l)["question"] for l in (out / "answers.jsonl").open()}
    if man["dataset"] == "longmemeval":  # its unanswerable questions (`_abs`) are already among the run's questions
        convs = [c for c in data.load("longmemeval", seed=man["seed"]) if c.id in set(man["conversations"])]
        for c in convs:
            c.questions = [q for q in c.questions if q.id in std]
    else:
        convs = [c for c in data.load("locomo", seed=man["seed"], adversarial=True) if c.id in set(man["conversations"])]
        for c in convs:
            adv = [q for q in c.questions if q.abstain][: a.adv]
            c.questions = [q for q in c.questions if q.id in std] + adv
    stack = R.Stack(v, man["prefix"], harness.postgres(None), a.workers, man["salt"])
    try:
        with variant.applied(dataclasses.replace(v, extract_instructions=None, show_dates=False, plain_types=False,
                                                 judge_instructions=None)):
            rows = R._ask_all(stack, convs, v, argparse.Namespace(ks="1,5,10,20", workers=a.workers), False)
        leaks, checked = 0, 0
        for c in convs:
            m = stack.mem.scope(workspace_id=c.id, user_id=harness.USER, run_id=harness.RUN)
            own = {r.id for r in m.get_all(status=None)}
            for q in c.questions[:25]:
                for h in m.search(q.text, top_k=20):
                    checked += 1
                    leaks += h.id not in own
        stranger = stack.mem.scope(workspace_id=convs[0].id, user_id="someone-else", run_id=harness.RUN)
        other_user = len(stranger.search(convs[0].questions[0].text, top_k=20))
    finally:
        stack.close()
    by = defaultdict(list)
    for r in rows:
        by[r["category"]].append(r)
    acc = lambda rs: round(100 * sum(r["correct"] for r in rs) / max(len(rs), 1), 1)
    rec = lambda rs: round(100 * sum(1 for r in rs if r.get("recall@20") == 1.0)
                           / max(1, sum(1 for r in rs if r.get("recall@20") is not None)), 1)
    stdrows = [r for r in rows if not r["abstain"]]
    absrows = [r for r in rows if r["abstain"]]
    res = {"run": out.name, "answer_variant": a.answer, "label": label, "n_std": len(stdrows),
           "accuracy": acc(stdrows), "recall@20": rec(stdrows), "coverage": round(100 * sum(r["coverage"] or 0 for r in stdrows) / max(len(stdrows), 1), 1),
           "by_category": {k: {"n": len(v_), "accuracy": acc(v_)} for k, v_ in sorted(by.items())},
           "abstention_n": len(absrows), "abstention": acc(absrows),
           "declined_on_answerable": sum(r["grade"] == "declined" for r in stdrows),
           "ctx_tokens": round(sum(r["context_tokens"] for r in stdrows) / max(len(stdrows), 1), 1),
           "scope": {"hits_checked": checked, "cross_scope_hits": leaks, "other_user_hits": other_user}}
    (out / f"eval-{label}.json").write_text(json.dumps(res, indent=1))
    (out / f"eval-{label}.rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(json.dumps(res))


if __name__ == "__main__":
    main()
