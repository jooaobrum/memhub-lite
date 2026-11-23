"""Where a run loses its points: `uv run python -m memeval.buckets <run dir>...` (from evals/)."""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ORDER = ["correct", "not stored", "stored, not in top-k", "in top-k, declined", "in top-k, wrong"]


def bucket(row: dict, k: int) -> str:
    if row["correct"]:
        return "correct"
    if row.get("coverage") == 0.0:
        return "not stored"
    if row.get(f"recall@{k}") == 0.0:
        return "stored, not in top-k"
    if row.get("grade") == "declined":
        return "in top-k, declined"
    return "in top-k, wrong"


def main(dirs: list[str]) -> None:
    for d in dirs:
        man = json.loads((Path(d) / "manifest.json").read_text())
        k = (man.get("qa_variant") or man["variant"])["top_k"]
        for f in sorted(Path(d).glob("answers*.jsonl")):
            rows = [json.loads(line) for line in f.open()]
            total, by = Counter(), defaultdict(Counter)
            for r in rows:
                b = bucket(r, k)
                total[b] += 1
                by[r["category"]][b] += 1
            print(f"{Path(d).name}/{f.name} (n={len(rows)}, k={k}): "
                  + ", ".join(f"{b} {total[b]}" for b in ORDER))
            for cat, c in sorted(by.items()):
                print(f"    {cat:12} " + ", ".join(f"{b} {c[b]}" for b in ORDER if c[b]))


if __name__ == "__main__":
    main(sys.argv[1:])
