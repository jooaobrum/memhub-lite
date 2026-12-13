"""Ingest a benchmark into memhub, then ask its questions, and score each stage on its own:

- write:  `evidence_coverage` - share of questions with at least one evidence turn cited by a stored memory
          (the most retrieval and answering can reach), memories per session, events and drop reasons.
- read:   `recall@k` - share of questions whose top-k hits cite an evidence turn; `context_tokens`.
- answer: `accuracy` - an LLM grader says CORRECT against the gold answer (LoCoMo / Mem0 "J" style); `f1` tokens.

One memhub table prefix per run; one workspace per conversation, so conversations never see each other.
"""
from __future__ import annotations

import re
import string
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel

from memhub_lite import Memory
from memhub_lite import extract as mx

from .data import Conversation, Question

USER, RUN = "user", "eval"
PG_CONTAINER, PG_IMAGE = "memhub-eval-pg", "pgvector/pgvector:pg17"

ANSWER_PROMPT = """You answer a question about a person's past conversations using only the memories below.
Each memory starts with the date it was observed; resolve relative dates ("last week", "yesterday") against it.
Combine memories when the answer needs several, and when they point to an answer without stating it, give your
best inference. Reply exactly "I don't know" only when no memory is relevant to the question.
Reply with the shortest phrase that answers the question - no explanation.

Question date: {date}
Memories:
{memories}

Question: {question}
Answer:"""

FULL_PROMPT = """You answer a question about a person's past conversations using only the transcript below.
Combine turns when the answer needs several, and when they point to an answer without stating it, give your
best inference. Reply exactly "I don't know" only when nothing in the transcript is relevant to the question.
Reply with the shortest phrase that answers the question - no explanation.

Question date: {date}
Transcript:
{memories}

Question: {question}
Answer:"""

REASON_PROMPT = """You answer a question about a person's past conversations using only the memories below.
Each memory starts with the date it was observed. Think step by step first:
1. List the memories that bear on the question, with their dates.
2. For a "when" question, work out the date from the memory's date and any relative phrase in it ("last week" in a
   memory dated 2023-05-08 means the week before 2023-05-08); answer in the same terms (e.g. "the week before
   8 May 2023") when the exact day is not known.
3. For a question asking for several things, collect every matching item across all memories.
4. When the memories point to an answer without stating it, give your best inference.
Then write the final line as "Answer: <shortest phrase that answers the question>". Write "Answer: I don't know"
only when no memory is relevant.

Question date: {date}
Memories:
{memories}

Question: {question}"""


# Campaign 2 answerer styles (the harness's answerer, not memhub). Each names what it adds to the incumbent's wording.
GROUNDED_PROMPT = """You answer a question about a person's past conversations using only the memories below.
Each memory starts with the date it was observed; resolve relative dates ("last week", "yesterday") against it.
Combine memories when the answer needs several, and when they point to an answer without stating it, give your
best inference. Check whom each memory is about: use a memory only when it is about the person, thing or event the
question asks about, and do not give one person's memory as another's. When the question assumes something the
memories do not state (an event, a plan, a detail nobody mentioned), do not supply it. In both cases, and when no
memory is relevant, reply exactly "I don't know".
Reply with the shortest phrase that answers the question - no explanation.

Question date: {date}
Memories:
{memories}

Question: {question}
Answer:"""

ADAPTIVE_PROMPT = """You answer a question about a person's past conversations using only the memories below.
Each memory starts with the date it was observed; resolve relative dates ("last week", "yesterday") against it.
If the question asks for several things (activities, items, events, places) or for a duration or the gap between
two dates, first list every memory that bears on it, one line each with its date, and work the result out from the
list. Otherwise answer at once. When the memories point to an answer without stating it, give your best inference.
Write the final line as "Answer: <shortest phrase that answers the question>". Write "Answer: I don't know" only
when no memory is relevant.

Question date: {date}
Memories:
{memories}

Question: {question}"""

ADAPTIVE_GROUNDED_PROMPT = """You answer a question about a person's past conversations using only the memories below.
Each memory starts with the date it was observed; resolve relative dates ("last week", "yesterday") against it.
Check whom each memory is about: use a memory only when it is about the person, thing or event the question asks
about, and do not give one person's memory as another's. When the question assumes something the memories do not
state (an event, a plan, a detail nobody mentioned), do not supply it: answer "I don't know".
If the question asks for several things (activities, items, events, places) or for a duration or the gap between
two dates, first list every memory that bears on it, one line each with its date, and work the result out from the
list. Otherwise answer at once. When the memories point to an answer without stating it, give your best inference.
Write the final line as "Answer: <shortest phrase that answers the question>". Write "Answer: I don't know" when no
memory is relevant.

Question date: {date}
Memories:
{memories}

Question: {question}"""


_HEAD = """You answer a question about a person's past conversations using only the memories below.
Each memory starts with the date it was observed; resolve relative dates ("last week", "yesterday") against it.
"""
_PERSON = """Check whom each memory is about. Use a memory only if it is about the person the question names; a memory about
someone else is not an answer, even when the topic is the same. When the only memories on the topic are about another
person, reply exactly "I don't know". About the right person, combine memories and, when they point to an answer
without stating it, give your best inference.
"""
_PREMISE = """A question for a specific fact (who, what, which, where, when, why) about something no memory mentions for that
person (an event, object, plan, gift or detail they never state) is answered "I don't know". A question that asks whether
someone would, might or is likely to do something is answered by inference from what the memories show about them.
"""
_LIST = """If the question asks for several things (activities, items, events, places) or for a duration or the gap between two
dates, first list every memory that bears on it, one line each with its date, and work the result out from the list.
Otherwise answer at once.
"""
_TAIL_SHORT = """Reply with the shortest phrase that answers the question - no explanation. Reply exactly "I don't know" only
when no memory is relevant.

Question date: {date}
Memories:
{memories}

Question: {question}
Answer:"""
_TAIL_FINAL = """Write the final line as "Answer: <shortest phrase that answers the question>". Write "Answer: I don't know" only
when no memory is relevant.

Question date: {date}
Memories:
{memories}

Question: {question}"""
PERSON_PROMPT = _HEAD + _PERSON + _TAIL_SHORT
ADAPTIVE_PERSON_PROMPT = _HEAD + _PERSON + _LIST + _TAIL_FINAL
ADAPTIVE_PREMISE_PROMPT = _HEAD + _PERSON + _PREMISE + _LIST + _TAIL_FINAL

# style -> (template, whether the reply ends in an "Answer:" line)
STYLES = {"short": (ANSWER_PROMPT, False), "reason": (REASON_PROMPT, True), "grounded": (GROUNDED_PROMPT, False),
          "adaptive": (ADAPTIVE_PROMPT, True), "adaptive_grounded": (ADAPTIVE_GROUNDED_PROMPT, True),
          "person": (PERSON_PROMPT, False), "adaptive_person": (ADAPTIVE_PERSON_PROMPT, True),
          "adaptive_premise": (ADAPTIVE_PREMISE_PROMPT, True)}


GRADE_PROMPT = """Grade a generated answer against the gold answer to a question about a past conversation.
Be generous with form: the same meaning, the same date in another format, or a gold answer contained in a longer
generated answer is CORRECT. A different fact, a missing key part, or a wrong date is WRONG.
If the gold answer says the information is not available, the generated answer is CORRECT only when it declines.

Question: {question}
Gold answer: {gold}
Generated answer: {answer}"""


class Grade(BaseModel):
    reasoning: str
    label: Literal["CORRECT", "WRONG"]


# --- postgres ------------------------------------------------------------------------------------------------------

def postgres(dsn: str | None) -> str:
    """`dsn` if given, else a pgvector container kept across runs (`memhub-eval-pg`), started when needed."""
    if dsn:
        return dsn
    def sh(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    state = sh("inspect", "-f", "{{.State.Running}}", PG_CONTAINER)
    if state.returncode != 0:
        sh("run", "-d", "--name", PG_CONTAINER, "-e", "POSTGRES_PASSWORD=memhub", "-p", "127.0.0.1::5432", PG_IMAGE
           ).check_returncode()
    elif state.stdout.strip() != "true":
        sh("start", PG_CONTAINER).check_returncode()
    port = sh("port", PG_CONTAINER, "5432/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1]
    dsn = f"postgresql://postgres:memhub@127.0.0.1:{port}/postgres"
    import psycopg
    for _ in range(120):
        try:
            psycopg.connect(dsn, connect_timeout=2).close()
            return dsn
        except psycopg.OperationalError:
            time.sleep(0.5)
    raise RuntimeError(f"{PG_CONTAINER} did not accept connections")


# --- ingest --------------------------------------------------------------------------------------------------------

def session_messages(conv: Conversation) -> list[tuple[str, list[dict[str, Any]]]]:
    """Each session as memhub messages; a session's turns get its date plus one second each, to keep their order."""
    out = []
    for s in conv.sessions:
        msgs = []
        for i, t in enumerate(s.turns):
            m: dict[str, Any] = {"role": t.role, "content": t.content}
            if s.date:
                m["timestamp"] = (s.date + timedelta(seconds=i)).isoformat(timespec="seconds")
            msgs.append(m)
        out.append((s.id, msgs))
    return out


def refs(conv: Conversation) -> dict[str, str]:
    """memhub's message id (content hash) -> the benchmark's turn id."""
    out = {}
    for (_, msgs), s in zip(session_messages(conv), conv.sessions, strict=True):
        for m, t in zip(mx.messages(msgs), s.turns, strict=True):
            out[m.id] = t.ref
    return out


def cited(record: Any, ids: dict[str, str]) -> set[str]:
    return {ids[e["id"]] for e in record.evidence if isinstance(e, dict) and e.get("kind") == "message"
            and e.get("id") in ids}


def ingest(mem: Memory, conv: Conversation) -> dict[str, Any]:
    m = mem.scope(workspace_id=conv.id, user_id=USER, run_id=RUN)
    events: Counter = Counter()
    drops: Counter = Counter()
    examples: list[dict[str, str]] = []
    started = time.time()
    for sid, msgs in session_messages(conv):
        if not msgs:
            continue
        res = m.add(msgs, infer=True, thread_id=sid)
        events.update(e.event for e in res.events)
        for d in res.dropped:
            code = d.reason.split(":", 1)[0]
            drops[code] += 1
            if len(examples) < 5:
                examples.append({"reason": d.reason[:200], "content": (d.content or "")[:200]})
    stored = m.get_all(status="active")
    return {"conversation": conv.id, "sessions": len(conv.sessions), "turns": sum(len(s.turns) for s in conv.sessions),
            "memories": len(stored), "events": dict(events), "dropped": dict(drops), "drop_examples": examples,
            "seconds": round(time.time() - started, 1)}


# --- questions -----------------------------------------------------------------------------------------------------

def _norm(text: str) -> list[str]:
    text = text.lower().translate(str.maketrans("", "", string.punctuation))
    return [w for w in text.split() if w not in {"a", "an", "the", "and"}]


def f1(pred: str, gold: str) -> float:
    p, g = _norm(pred), _norm(gold)
    common = sum((Counter(p) & Counter(g)).values())
    if not p or not g or not common:
        return float(p == g)
    precision, recall = common / len(p), common / len(g)
    return 2 * precision * recall / (precision + recall)


def declined(answer: str) -> bool:
    return re.sub(r"[^a-z' ]", "", answer.lower()).strip() in {"i dont know", "i don't know", "unknown"}


def _when(d: datetime | None) -> str:
    return f"{d:%Y-%m-%d}" if d else "unknown"


def transcript(conv: Conversation) -> str:
    return "\n".join(f"[{_when(s.date)}] {t.role}: {t.content}" for s in conv.sessions for t in s.turns)


def final(text: str) -> str:
    """The text after the last "Answer:" line of a reasoned reply (the whole reply if there is none)."""
    hits = re.findall(r"(?im)^\W*answer\W*:\s*(.+)$", text)
    return (hits[-1] if hits else text).strip().strip("*").strip()


def ask(mem: Memory, conv: Conversation, q: Question, *, ks: list[int], top_k: int, answerer: Any, grader: Any,
        ids: dict[str, str], full_context: bool = False, style: str = "short") -> dict[str, Any]:
    out: dict[str, Any] = {"question": q.id, "category": q.category, "abstain": q.abstain}
    if full_context:
        context = transcript(conv)
        prompt = FULL_PROMPT.format(date=_when(q.date), memories=context, question=q.text)
    else:
        m = mem.scope(workspace_id=conv.id, user_id=USER, run_id=RUN)
        hits = m.search(q.text, top_k=max([*ks, top_k]))
        for k in ks:
            got = set().union(*(cited(h, ids) for h in hits[:k])) if hits else set()
            out[f"recall@{k}"] = None if not q.evidence else float(bool(got & q.evidence))
        shown = hits[:top_k]
        context = "\n".join(f"- ({_when(h.observed_at)}) {h.content}" for h in shown) or "(none)"
        template = STYLES[style][0]
        prompt = template.format(date=_when(q.date), memories=context, question=q.text)
    reply = answerer.invoke([("human", prompt)]).strip()
    answer = final(reply) if STYLES[style][1] else reply
    if declined(answer) and not q.abstain:  # a model grader sometimes passes "I don't know"; it never answers
        correct, why = 0.0, "declined"
    else:
        grade = grader.with_structured_output(Grade).invoke(
            [("human", GRADE_PROMPT.format(question=q.text, gold=q.answer, answer=answer))])
        correct, why = float(grade.label == "CORRECT"), grade.reasoning
    out.update(answer=answer, gold=q.answer, correct=correct, grade=why, f1=round(f1(answer, q.answer), 3),
               context_tokens=len(context) // 4)
    return out


def coverage(mem: Memory, conv: Conversation, ids: dict[str, str]) -> dict[str, float | None]:
    """Per question: 1.0 when some stored memory cites one of its evidence turns (None without evidence)."""
    m = mem.scope(workspace_id=conv.id, user_id=USER, run_id=RUN)
    seen = set().union(*(cited(r, ids) for r in m.get_all(status="active"))) if conv.questions else set()
    return {q.id: (float(bool(seen & q.evidence)) if q.evidence else None) for q in conv.questions}


# --- summary -------------------------------------------------------------------------------------------------------

def _mean(xs: list[float | None]) -> float | None:
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def summarize(rows: list[dict[str, Any]], ingested: list[dict[str, Any]]) -> dict[str, Any]:
    metrics = sorted({k for r in rows for k in r if k.startswith("recall@")}, key=lambda k: int(k.split("@")[1]))
    metrics = ["coverage", *metrics, "correct", "f1", "context_tokens"]
    by: dict[str, list] = defaultdict(list)
    for r in rows:
        by[r["category"]].append(r)
    table = {cat: {"n": len(rs), **{k: _mean([r.get(k) for r in rs]) for k in metrics}} for cat, rs in sorted(by.items())}
    overall = {"n": len(rows), **{k: _mean([r.get(k) for r in rows]) for k in metrics}}
    events: Counter = Counter()
    drops: Counter = Counter()
    for i in ingested:
        events.update(i["events"])
        drops.update(i["dropped"])
    sessions = sum(i["sessions"] for i in ingested) or 1
    write = {"conversations": len(ingested), "sessions": sessions, "turns": sum(i["turns"] for i in ingested),
             "memories": sum(i["memories"] for i in ingested),
             "memories_per_session": round(sum(i["memories"] for i in ingested) / sessions, 2),
             "events": dict(events), "dropped": dict(drops)}
    return {"overall": overall, "by_category": table, "write": write}


def parallel(fn, items: list, workers: int) -> list:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, items))


def safe_name(text: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", text.lower()).strip("_")
