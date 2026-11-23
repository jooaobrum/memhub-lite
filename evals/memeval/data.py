"""Public memory benchmarks, loaded into one shape: conversations of dated sessions, and questions whose evidence
names the turns that hold the answer.

- LoCoMo (snap-research/locomo, `locomo10.json`): 10 long two-person chats, ~19 sessions each, ~1,540 questions
  (categories 1-4) plus 446 adversarial ones (5, unanswerable, off unless asked for). Both speakers are people, so
  every turn is fed as a `user` message prefixed with the speaker's name.
- LongMemEval oracle (xiaowu0162/longmemeval-cleaned, `longmemeval_oracle.json`): 500 questions, each with its own
  small user/assistant history holding only the evidence sessions. Tests extraction, updates and temporal reasoning
  without distractors; ids ending in `_abs` must be declined.
"""
from __future__ import annotations

import json
import random
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
SOURCES = {
    "locomo": ("locomo10.json",
               "https://raw.githubusercontent.com/snap-research/locomo/main/data/locomo10.json"),
    "longmemeval": ("longmemeval_oracle.json",
                    ("https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/"
                    "longmemeval_oracle.json")),
}
LOCOMO_CATEGORIES = {1: "multi-hop", 2: "temporal", 3: "open-domain", 4: "single-hop", 5: "adversarial"}


@dataclass
class Turn:
    role: str
    content: str
    ref: str  # the benchmark's own id for this turn (LoCoMo dia_id, LongMemEval session:index)


@dataclass
class Session:
    id: str
    date: datetime | None
    turns: list[Turn]


@dataclass
class Question:
    id: str
    text: str
    answer: str
    category: str
    evidence: frozenset[str]
    date: datetime | None = None
    abstain: bool = False


@dataclass
class Conversation:
    id: str
    sessions: list[Session]
    questions: list[Question] = field(default_factory=list)


def fetch(name: str) -> Path:
    """The dataset file under `evals/data/`, downloaded on first use."""
    filename, url = SOURCES[name]
    path = DATA / filename
    if not path.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as resp, tmp.open("wb") as out:
            out.write(resp.read())
        tmp.rename(path)
    return path


def _date(text: str, *formats: str) -> datetime | None:
    for fmt in formats:
        try:
            return datetime.strptime(text.strip(), fmt)
        except (ValueError, AttributeError):
            continue
    return None


def locomo(path: Path, adversarial: bool = False) -> list[Conversation]:
    out = []
    for sample in json.loads(path.read_text()):
        conv = sample["conversation"]
        n = 1
        sessions = []
        while f"session_{n}" in conv:
            turns = []
            for t in conv[f"session_{n}"]:
                text = f"{t['speaker']}: {t['text']}"
                if t.get("blip_caption"):
                    text += f" [shares a photo: {t['blip_caption']}]"
                turns.append(Turn("user", text, t["dia_id"]))
            date = _date(conv.get(f"session_{n}_date_time", ""), "%I:%M %p on %d %B, %Y")
            sessions.append(Session(f"{sample['sample_id']}-s{n}", date, turns))
            n += 1
        last = max((s.date for s in sessions if s.date), default=None)
        questions = []
        for i, q in enumerate(sample["qa"]):
            cat = q["category"]
            if cat == 5 and not adversarial:
                continue
            answer = q.get("answer", q.get("adversarial_answer", ""))
            questions.append(Question(f"{sample['sample_id']}-q{i}", q["question"],
                                      "Not mentioned in the conversation" if cat == 5 else str(answer),
                                      LOCOMO_CATEGORIES[cat], frozenset(q.get("evidence", [])), last, cat == 5))
        out.append(Conversation(sample["sample_id"], sessions, questions))
    return out


def longmemeval(path: Path) -> list[Conversation]:
    fmt = "%Y/%m/%d (%a) %H:%M"
    out = []
    for item in json.loads(path.read_text()):
        sessions, evidence = [], set()
        for sid, date, turns in zip(item["haystack_session_ids"], item["haystack_dates"], item["haystack_sessions"],
                                    strict=True):
            kept = []
            for i, t in enumerate(turns):
                ref = f"{sid}:{i}"
                if t.get("has_answer"):
                    evidence.add(ref)
                kept.append(Turn(t["role"], t["content"], ref))
            sessions.append(Session(sid, _date(date, fmt), kept))
        sessions.sort(key=lambda s: s.date or datetime.min)
        qid = item["question_id"]
        q = Question(qid, item["question"], str(item["answer"]), item["question_type"], frozenset(evidence),
                     _date(item["question_date"], fmt), qid.endswith("_abs"))
        out.append(Conversation(qid, sessions, [q]))
    return out


def stratified(items: list, key, n: int | None, seed: int = 0) -> list:
    """`n` items spread evenly over `key`'s groups (round robin, shuffled with `seed`); all when `n` is None."""
    if n is None or n >= len(items):
        return list(items)
    groups: dict[str, list] = defaultdict(list)
    for it in items:
        groups[key(it)].append(it)
    rng = random.Random(seed)
    for g in groups.values():
        rng.shuffle(g)
    picked, order = [], sorted(groups)
    while len(picked) < n:
        for g in order:
            if groups[g] and len(picked) < n:
                picked.append(groups[g].pop())
    return picked


def load(name: str, *, conversations: int | None = None, questions: int | None = None, seed: int = 0,
         adversarial: bool = False, skip: int = 0) -> list[Conversation]:
    """LoCoMo: the first `conversations`, `questions` per conversation (stratified by category).
    LongMemEval: `questions` histories stratified by question type (`conversations` is ignored)."""
    path = fetch(name)
    if name == "locomo":
        convs = locomo(path, adversarial)[skip:][:conversations]
        for c in convs:
            c.questions = stratified(c.questions, lambda q: q.category, questions, seed)
        return convs
    convs = longmemeval(path)
    return stratified(convs, lambda c: c.questions[0].category, questions, seed)
