"""A variant: the general part of memhub under test, read from `evals/variants/<name>.yaml`.

What a variant may change (everything else is memhub as shipped):
- `config`: memhub settings (`extraction`, `reconcile`, `search`, ...), merged over the harness defaults.
- `memory`: the memory.md the benchmark runs with (default `evals/memory/general.md`).
- `extract_instructions`: the sentence of memhub's extraction prompt that tells the model what to return
  (`extract.prompt`); null keeps memhub's own.
- `show_dates`: put each message's timestamp in the extraction prompt (memhub shows none today).
- `plain_types`: list each type as `fields {"name": "str"}` instead of memhub's JSON Schema properties
  (`{"name": {"title": "Name", "type": "string"}}`), which some models copy back as the field's value.
- `judge_instructions`: the reconcile judge's instructions (`reconcile.ask`); null keeps memhub's own.
- `top_k`: hits handed to the answering model.
- `answer_style`: `short` (answer at once) or `reason` (think, then answer) - the harness's answerer, not memhub.
- `models`: `chat` (extraction and reconcile judge), `answer` (default: `chat`), `embed`, `embedding_dim`.

A variant that changes no prompt runs memhub's code untouched: nothing is patched.
"""
from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from memhub_lite import extract, reconcile

EVALS = Path(__file__).resolve().parents[1]
# memhub's own text, mirrored so a variant can swap it; `test_variant.py` fails if memhub's changes.
# memhub's own instruction sentence (`extract.INSTRUCTIONS` since AD-045; the inline text before it).
DEFAULT_INSTRUCTIONS = getattr(extract, "INSTRUCTIONS", (
    "Propose memories as candidates. Each has a `type`, its `fields`, `quotes` copied verbatim from the messages with "
    "their `message_id`, the `entities` it is about and an `area` when one applies."))
DEFAULT_JUDGE = ("Two memory statements of the same type about the same subjects. Answer `same` if they say the same "
                 "thing, `updates` if the new one replaces the stored one as a later state of the same thing, "
                 "`unrelated` otherwise.")
BASE_CONFIG: dict[str, Any] = {"review": "none"}
MODELS = {"chat": "gpt-4o-mini", "embed": "text-embedding-3-small", "embedding_dim": 1536}


@dataclass
class Variant:
    name: str
    memory: Path = EVALS / "memory" / "general.md"
    config: dict[str, Any] = field(default_factory=dict)
    extract_instructions: str | None = None
    show_dates: bool = False
    plain_types: bool = False
    judge_instructions: str | None = None
    top_k: int = 10
    answer_style: str = "short"
    models: dict[str, Any] = field(default_factory=lambda: dict(MODELS))

    def settings(self, prefix: str) -> dict[str, Any]:
        cfg = _merge(copy.deepcopy(BASE_CONFIG), self.config)
        return {**cfg, "table_prefix": prefix, "memory": str(self.memory), "embedding_dim": self.models["embedding_dim"]}

    def describe(self) -> dict[str, Any]:
        return {"name": self.name, "memory": str(self.memory.relative_to(EVALS) if self.memory.is_relative_to(EVALS)
                                                 else self.memory),
                "config": self.config, "extract_instructions": self.extract_instructions,
                "show_dates": self.show_dates, "plain_types": self.plain_types, "judge_instructions": self.judge_instructions,
                "top_k": self.top_k, "answer_style": self.answer_style, "models": self.models}


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        base[k] = _merge(base.get(k, {}), v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return base


def load(name_or_path: str) -> Variant:
    path = Path(name_or_path)
    if not path.exists():
        path = EVALS / "variants" / f"{name_or_path}.yaml"
    raw = yaml.safe_load(path.read_text()) or {}
    unknown = set(raw) - {"name", "memory", "config", "extract_instructions", "show_dates", "plain_types",
                          "judge_instructions",
                          "top_k", "answer_style", "models", "notes"}
    if unknown:
        raise ValueError(f"{path}: unknown keys {sorted(unknown)}")
    memory = raw.get("memory")
    return Variant(name=raw.get("name", path.stem),
                   memory=(path.parent / memory).resolve() if memory else EVALS / "memory" / "general.md",
                   config=raw.get("config") or {}, extract_instructions=raw.get("extract_instructions"),
                   show_dates=bool(raw.get("show_dates", False)),
                   plain_types=bool(raw.get("plain_types", False)), judge_instructions=raw.get("judge_instructions"),
                   top_k=int(raw.get("top_k", 10)), answer_style=raw.get("answer_style", "short"),
                   models={**MODELS, **(raw.get("models") or {})})


def _lines(part: list[extract.Message], show_dates: bool) -> str:
    if not show_dates:
        return extract._lines(part)
    return "\n".join(f"[{m.id}] ({m.timestamp:%Y-%m-%d %H:%M}) {m.role}: {m.content}" if m.timestamp
                     else f"[{m.id}] {m.role}: {m.content}" for m in part)


def _kind(prop: Any) -> Any:
    """A JSON Schema property without its titles; a plain string is `"str"`."""
    if isinstance(prop, dict):
        prop = {k: _kind(v) for k, v in prop.items() if k != "title"}
        return "str" if prop == {"type": "string"} else prop
    return [_kind(v) for v in prop] if isinstance(prop, list) else prop


def _plain_types(project: Any) -> list[str]:
    out = []
    for name, spec in project.types.items():
        props = spec.model.model_json_schema(by_alias=True)["properties"]
        fields = {k: _kind(p) for k, p in props.items()}
        keys = f" keys: {', '.join(spec.keys)}." if spec.keyed else ""
        req = f" require: {json.dumps(spec.require)}." if spec.require else ""
        out.append(f"- {name}: fields {json.dumps(fields)}.{keys}{req}")
    return out


def build_prompt(project: Any, part: list[extract.Message], instructions: str = DEFAULT_INSTRUCTIONS,
                 show_dates: bool = False, plain_types: bool = False) -> str:
    """memhub's `extract.prompt` with its instruction sentence, type list and message lines swappable."""
    types = _plain_types(project) if plain_types else extract._types(project, project.types)
    return (f"{project.prompt}\n\n{instructions.strip()}\nTypes:\n" + "\n".join(types)
            + f"\nEntity types: {', '.join(project.entities) or 'none'}."
            + f"\nAreas: {', '.join(project.areas) or 'none'}.\n\nMessages:\n{_lines(part, show_dates)}")


def _ask(instructions: str):
    def ask(judge: Any, row: Any, new: Any) -> str | None:
        prompt = f"{instructions.strip()}\nStored: {row['content']}\nNew: {new.content}"
        try:
            out = judge.with_structured_output(reconcile.Verdict).invoke([("human", prompt)])
            return (out if isinstance(out, reconcile.Verdict) else reconcile.Verdict.model_validate(out)).verdict
        except Exception:  # noqa: BLE001 - as memhub: an unreadable verdict writes a new memory
            return None
    return ask


@contextmanager
def applied(v: Variant) -> Iterator[None]:
    """memhub's prompt functions swapped for the variant's, for the length of a run (process-wide)."""
    saved = extract.prompt, reconcile.ask
    try:
        if v.extract_instructions is not None or v.show_dates or v.plain_types:
            text = v.extract_instructions or DEFAULT_INSTRUCTIONS
            extract.prompt = lambda project, part: build_prompt(project, part, text, v.show_dates, v.plain_types)
        if v.judge_instructions is not None:
            reconcile.ask = _ask(v.judge_instructions)
        yield
    finally:
        extract.prompt, reconcile.ask = saved
