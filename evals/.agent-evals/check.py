"""Round checks for the cluster campaign (read-only on memhub and the grader).

  uv run python .agent-evals/check.py <run dir> <answers file> [--sentinel]

Cluster = the 7 dev questions with coverage 1 and recall@20 0 on the incumbent (runs/baseline). Reports cluster hits,
control-slice accuracy, declined/ungrounded/cost; with --sentinel also scope isolation and abstention on the run's store.
"""
import json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
base = [json.loads(l) for l in open(HERE / "runs/baseline/answers-final.jsonl")]
CLUSTER = {r["question"] for r in base if r["coverage"] == 1.0 and r.get("recall@20") == 0.0}

def table(rows):
    cl = [r for r in rows if r["question"] in CLUSTER]
    ctl = [r for r in rows if r["question"] not in CLUSTER]
    acc = lambda rs: round(100 * sum(r["correct"] for r in rs) / max(len(rs), 1), 1)
    rec = lambda rs: sum(1 for r in rs if r.get("recall@20") == 1.0)
    return {"n": len(rows), "accuracy": acc(rows), "recall@20": round(100 * rec([r for r in rows if r.get("recall@20") is not None]) / max(1, len([r for r in rows if r.get("recall@20") is not None])), 1),
            "cluster_n": len(cl), "cluster_recall@20_hits": rec(cl), "cluster_accuracy": acc(cl),
            "control_n": len(ctl), "control_accuracy": acc(ctl), "control_recall@20": round(100 * rec(ctl) / max(len(ctl), 1), 1),
            "declined": sum(r["grade"] == "declined" for r in rows),
            "coverage": round(100 * sum(r["coverage"] or 0 for r in rows) / len(rows), 1),
            "ctx_tokens": round(sum(r["context_tokens"] for r in rows) / len(rows), 1)}

def sentinel(run):
    sys.path.insert(0, str(HERE.parent))
    import run as R
    from memeval import data, harness, variant
    R.dotenv()
    man = json.load(open(Path(run) / "manifest.json"))
    v = variant.load("final")
    convs = [c for c in data.load("locomo", seed=0, adversarial=True) if c.id in man["conversations"]]
    stack = R.Stack(v, man["prefix"], harness.postgres(None), 4, man["salt"])
    leaks, searched = 0, 0
    for c in convs:
        other = [o for o in convs if o.id != c.id]
        m = stack.mem.scope(workspace_id=c.id, user_id="user", run_id="eval")
        own = {r.id for r in m.get_all(status=None)}
        for q in c.questions[:40] + [x for o in other for x in o.questions[:15]]:
            for h in m.search(q.text, top_k=20):
                searched += 1
                leaks += h.id not in own or getattr(h, "workspace_id", c.id) != c.id
    # a user that owns nothing in the workspace must see nothing
    stranger = stack.mem.scope(workspace_id=convs[0].id, user_id="someone-else", run_id="eval")
    stranger_hits = len(stranger.search(convs[0].questions[0].text, top_k=20))
    abst = []
    ids = {c.id: harness.refs(c) for c in convs}
    for c in convs:
        for q in [q for q in c.questions if q.abstain][:25]:
            r = harness.ask(stack.mem, c, q, ks=[20], top_k=20, answerer=stack.answerer, grader=stack.grader, ids=ids[c.id])
            abst.append(r["correct"])
    stack.close()
    return {"hits_checked": searched, "cross_scope_hits": leaks, "other_user_hits": stranger_hits,
            "abstention_n": len(abst), "abstention_correct_pct": round(100 * sum(abst) / max(len(abst), 1), 1)}

if __name__ == "__main__":
    run, f = sys.argv[1], sys.argv[2]
    rows = [json.loads(l) for l in open(Path(run) / f)]
    out = {"answers": f, **table(rows), "cluster_questions": {r["question"]: r.get("recall@20") for r in rows if r["question"] in CLUSTER}}
    ing = json.load(open(Path(run) / "ingest.json"))
    out["write"] = {"memories": sum(i["memories"] for i in ing), "sessions": sum(i["sessions"] for i in ing),
                    "dropped": {k: sum(i["dropped"].get(k, 0) for i in ing) for k in {k for i in ing for k in i["dropped"]}},
                    "events": {k: sum(i["events"].get(k, 0) for i in ing) for k in {k for i in ing for k in i["events"]}}}
    if "--sentinel" in sys.argv:
        out["sentinel"] = sentinel(run)
    print(json.dumps(out, indent=1))
