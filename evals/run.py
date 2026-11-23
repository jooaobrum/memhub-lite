"""memhub-lite on public memory benchmarks. See evals/README.md.

    uv run python evals/run.py run --variant baseline --dataset locomo --conversations 2 --questions 30
    uv run python evals/run.py qa --run evals/runs/<dir> --variant search_wide   # re-ask, same memories
    uv run python evals/run.py compare evals/runs/*
    uv run python evals/run.py drop --run evals/runs/<dir>                       # free its tables
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from memeval import data, harness, models, variant

RUNS = HERE / "runs"
STAGES = ("extract", "reconcile", "answer", "grade", "embed")


def dotenv() -> None:
    env = HERE.parent / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))


class Stack:
    """The models, cache, usage counter and memhub client of one run."""

    def __init__(self, v: variant.Variant, prefix: str, dsn: str, workers: int, salt: str, need_memory: bool = True):
        from psycopg_pool import ConnectionPool

        self.cache, self.usage = models.Cache(), models.Usage()
        chat, embed = models.openai(v.models["chat"], v.models["embed"])
        answer, _ = models.openai(v.models.get("answer") or v.models["chat"], v.models["embed"])
        grader, _ = models.openai("gpt-4o-mini", v.models["embed"])  # the grader stays fixed across variants
        self.answerer = models.CachedChat(answer, self.cache, self.usage, "answer")
        self.grader = models.CachedChat(grader, self.cache, self.usage, "grade")
        self.pool = None
        self.mem = None
        if need_memory:
            from memhub_lite import Memory

            self.pool = ConnectionPool(dsn, min_size=1, max_size=workers + 2, open=True)
            self.mem = Memory(db=self.pool, llm=models.CachedChat(chat, self.cache, self.usage, "extract", salt),
                              judge=models.CachedChat(chat, self.cache, self.usage, "reconcile", salt),
                              embedder=models.CachedEmbeddings(embed, self.cache, self.usage),
                              config=v.settings(prefix))

    def close(self) -> None:
        if self.pool:
            self.pool.close()


def _load(args: argparse.Namespace) -> list[data.Conversation]:
    return data.load(args.dataset, conversations=args.conversations, questions=args.questions, seed=args.seed,
                     adversarial=args.adversarial, skip=args.skip)


def _ask_all(stack: Stack, convs: list[data.Conversation], v: variant.Variant, args: argparse.Namespace,
             full: bool) -> list[dict[str, Any]]:
    ks = [int(k) for k in args.ks.split(",")]
    jobs = []
    for c in convs:
        ids = harness.refs(c)
        cov = {} if full else harness.coverage(stack.mem, c, ids)
        jobs += [(c, q, ids, cov.get(q.id)) for q in c.questions]

    def one(job):
        c, q, ids, cov = job
        row = harness.ask(stack.mem, c, q, ks=[] if full else ks, top_k=v.top_k, style=v.answer_style, answerer=stack.answerer,
                          grader=stack.grader, ids=ids, full_context=full)
        return {**row, "coverage": cov}
    return harness.parallel(one, jobs, args.workers)


def _write(out: Path, manifest: dict, ingested: list, rows: list, usage: dict, tag: str = "") -> dict:
    summary = harness.summarize(rows, ingested)
    summary["usage"] = usage
    out.mkdir(parents=True, exist_ok=True)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    if ingested:
        (out / "ingest.json").write_text(json.dumps(ingested, indent=1))
    (out / f"answers{tag}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (out / f"summary{tag}.json").write_text(json.dumps(summary, indent=1))
    (out / f"summary{tag}.md").write_text(report(manifest, summary))
    return summary


def cmd_run(args: argparse.Namespace) -> None:
    v = variant.load(args.variant)
    convs = _load(args)
    full = args.full_context
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}-{args.dataset}-{'full_context' if full else harness.safe_name(v.name)}"
    prefix = f"ev_{uuid.uuid4().hex[:10]}"
    dsn = None if full else harness.postgres(args.dsn)
    manifest = {"run": name, "dataset": args.dataset, "variant": v.describe(), "prefix": None if full else prefix,
                "full_context": full, "conversations": [c.id for c in convs],
                "questions": sum(len(c.questions) for c in convs), "per_conversation": args.questions, "seed": args.seed, "salt": args.salt,
                "ks": args.ks, "adversarial": args.adversarial, "argv": sys.argv[1:]}
    print(f"{name}: {len(convs)} conversations, {manifest['questions']} questions", flush=True)
    stack = Stack(v, prefix, dsn or "", args.workers, args.salt, need_memory=not full)
    try:
        with variant.applied(v):
            ingested = [] if full else harness.parallel(lambda c: _progress(harness.ingest(stack.mem, c)), convs,
                                                        args.workers)
            rows = _ask_all(stack, convs, v, args, full)
        summary = _write(RUNS / name, manifest, ingested, rows, stack.usage.snapshot())
        print(report(manifest, summary))
        print(f"-> {RUNS / name}")
    finally:
        stack.close()


def _progress(result: dict) -> dict:
    print(f"  ingested {result['conversation']}: {result['memories']} memories, events {result['events']}, "
          f"dropped {result['dropped']} ({result['seconds']}s)", flush=True)
    return result


def cmd_qa(args: argparse.Namespace) -> None:
    """Re-ask a run's questions over its stored memories; `--variant` may change search settings and top_k only."""
    out = Path(args.run)
    manifest = json.loads((out / "manifest.json").read_text())
    if manifest.get("full_context"):
        raise SystemExit("a full-context run has no memories to search")
    base = variant.load(manifest["variant"]["name"]) if not args.variant else variant.load(args.variant)
    for k in ("dataset", "seed", "adversarial"):
        setattr(args, k, manifest[k])
    convs = [c for c in data.load(args.dataset, seed=args.seed, adversarial=args.adversarial)
             if c.id in set(manifest["conversations"])]
    stored = {r["question"] for r in map(json.loads, (out / "answers.jsonl").open())}
    for c in convs:
        c.questions = [q for q in c.questions if q.id in stored]
    stack = Stack(base, manifest["prefix"], harness.postgres(args.dsn), args.workers, manifest["salt"])
    try:
        rows = _ask_all(stack, convs, base, args, False)
        ingested = json.loads((out / "ingest.json").read_text())
        tag = f"-{harness.safe_name(base.name)}"
        manifest = {**manifest, "qa_variant": base.describe()}
        summary = _write(out, manifest, ingested, rows, stack.usage.snapshot(), tag)
        print(report(manifest, summary))
    finally:
        stack.close()


def cmd_compare(args: argparse.Namespace) -> None:
    rows = []
    for d in args.runs:
        for s in sorted(Path(d).glob("summary*.json")):
            summary = json.loads(s.read_text())
            o = summary["overall"]
            label = Path(d).name + s.stem.removeprefix("summary")
            ks = sorted([k for k in o if k.startswith("recall@")], key=lambda k: int(k.split("@")[1]))
            rows.append((label, o, summary["write"], ks, summary.get("usage", {})))
    if not rows:
        raise SystemExit("no summary*.json found")
    ks = sorted({k for r in rows for k in r[3]}, key=lambda k: int(k.split("@")[1]))
    head = ["run", "n", "accuracy", "f1", "coverage", *ks, "mem/session", "ctx tokens", "write tokens"]
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    for label, o, w, _, usage in rows:
        write_tokens = sum(usage.get(s, {}).get("input_tokens", 0) + usage.get(s, {}).get("output_tokens", 0)
                           for s in ("extract", "reconcile"))
        cells = [label, o["n"], _pct(o["correct"]), o["f1"], _pct(o["coverage"]), *[_pct(o.get(k)) for k in ks],
                 w["memories_per_session"], o["context_tokens"], write_tokens]
        print("| " + " | ".join(str(c) for c in cells) + " |")


def cmd_drop(args: argparse.Namespace) -> None:
    import psycopg

    manifest = json.loads((Path(args.run) / "manifest.json").read_text())
    prefix = manifest.get("prefix")
    if not prefix:
        return
    with psycopg.connect(harness.postgres(args.dsn), autocommit=True) as conn:
        for t in ("memory", "meta", "runs", "dream"):
            conn.execute(f"DROP TABLE IF EXISTS {prefix}_{t}")
    print(f"dropped {prefix}_*")


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{100 * x:.1f}"


def report(manifest: dict, summary: dict) -> str:
    o, w = summary["overall"], summary["write"]
    ks = [k for k in o if k.startswith("recall@")]
    head = ["category", "n", "accuracy", "f1", "coverage", *ks, "ctx tokens"]
    lines = [f"# {manifest['run']}", "",
             f"variant `{(manifest.get('qa_variant') or manifest['variant'])['name']}` on {manifest['dataset']}"
             + (" (full context: no memory)" if manifest.get("full_context") else ""), "",
             "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for cat, r in [*summary["by_category"].items(), ("**overall**", o)]:
        lines.append("| " + " | ".join(str(c) for c in [cat, r["n"], _pct(r["correct"]), r["f1"], _pct(r["coverage"]),
                                                        *[_pct(r.get(k)) for k in ks], r["context_tokens"]]) + " |")
    if not manifest.get("full_context"):
        lines += ["", (f"write: {w['memories']} memories from {w['turns']} turns in {w['sessions']} sessions "
                      f"({w['memories_per_session']}/session); events {w['events']}; dropped {w['dropped']}")]
    usage = summary.get("usage", {})
    lines += ["", "usage: " + "; ".join(f"{s} {u.get('calls', 0)} calls ({u.get('cached', 0)} cached, "
                                        f"{u.get('input_tokens', 0) + u.get('output_tokens', 0)} tokens)"
                                        for s in STAGES if (u := usage.get(s)))]
    return "\n".join(lines) + "\n"


def main() -> None:
    dotenv()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--dsn", default=os.environ.get("MEMHUB_EVAL_DSN"),
                        help="Postgres with pgvector (default: $MEMHUB_EVAL_DSN, else the memhub-eval-pg container)")
        sp.add_argument("--workers", type=int, default=8)
        sp.add_argument("--ks", default="1,5,10,20", help="recall@k cut-offs")

    r = sub.add_parser("run", help="ingest a benchmark with a variant, then ask its questions")
    common(r)
    r.add_argument("--variant", default="baseline", help="name in evals/variants/ or a yaml path")
    r.add_argument("--dataset", choices=sorted(data.SOURCES), default="locomo")
    r.add_argument("--conversations", type=int, help="LoCoMo: first N conversations (default all 10)")
    r.add_argument("--questions", type=int, help="LoCoMo: per conversation; LongMemEval: in all (stratified)")
    r.add_argument("--skip", type=int, default=0, help="LoCoMo: skip the first N conversations (a held-out set)")
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--salt", default="", help="a new salt resamples every cached memhub model call")
    r.add_argument("--adversarial", action="store_true", help="LoCoMo: include category 5 (unanswerable)")
    r.add_argument("--full-context", action="store_true", help="reference: answer from the whole transcript")
    r.set_defaults(fn=cmd_run)

    q = sub.add_parser("qa", help="re-ask a run's questions over its stored memories")
    common(q)
    q.add_argument("--run", required=True)
    q.add_argument("--variant", help="a variant whose search settings and top_k to use (its prompts are ignored)")
    q.set_defaults(fn=cmd_qa)

    c = sub.add_parser("compare", help="one table over several runs")
    c.add_argument("runs", nargs="+")
    c.set_defaults(fn=cmd_compare)

    d = sub.add_parser("drop", help="drop a run's memhub tables")
    d.add_argument("--run", required=True)
    d.add_argument("--dsn", default=os.environ.get("MEMHUB_EVAL_DSN"))
    d.set_defaults(fn=cmd_drop)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
