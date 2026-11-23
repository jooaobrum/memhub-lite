"""The harness itself, offline: `uv run pytest evals/tests`."""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from memeval import data, harness, variant

from memhub_lite import extract, reconcile
from memhub_lite.config import load


@pytest.fixture
def project():
    return load({"memory": str(variant.EVALS / "memory" / "general.md")})[1]


def part():
    return extract.messages([{"role": "user", "content": "Mel: I ran a charity race last Saturday.",
                              "timestamp": "2023-05-08T13:56:00"},
                             {"role": "assistant", "content": "Nice!", "timestamp": "2023-05-08T13:56:01"}])


def test_default_prompt_is_memhubs_own(project):
    """If memhub's extraction prompt changes, the mirrored default must follow it."""
    assert variant.build_prompt(project, part()) == extract.prompt(project, part())


def test_baseline_patches_nothing():
    saved = extract.prompt, reconcile.ask
    with variant.applied(variant.load("baseline")):
        assert (extract.prompt, reconcile.ask) == saved


def test_variant_prompt_is_applied_then_restored(project):
    v = variant.Variant(name="x", extract_instructions="Say only true things.", show_dates=True,
                        judge_instructions="Judge.")
    saved = extract.prompt, reconcile.ask
    with variant.applied(v):
        text = extract.prompt(project, part())
        assert "Say only true things." in text and variant.DEFAULT_INSTRUCTIONS not in text
        assert "(2023-05-08 13:56) user: Mel: I ran" in text
        assert reconcile.ask is not saved[1]
    assert (extract.prompt, reconcile.ask) == saved


def test_every_shipped_variant_loads():
    for path in (variant.EVALS / "variants").glob("*.yaml"):
        v = variant.load(str(path))
        assert v.memory.exists(), path


def test_locomo_loader(tmp_path):
    sample = [{"sample_id": "c1", "conversation": {
        "speaker_a": "Mel", "speaker_b": "Jo",
        "session_1_date_time": "1:56 pm on 8 May, 2023",
        "session_1": [{"speaker": "Mel", "dia_id": "D1:1", "text": "I ran a race."},
                      {"speaker": "Jo", "dia_id": "D1:2", "text": "Cool", "blip_caption": "a medal"}]},
        "qa": [{"question": "What did Mel run?", "answer": "a race", "evidence": ["D1:1"], "category": 4},
               {"question": "Jo's car?", "adversarial_answer": "red", "evidence": [], "category": 5}]}]
    path = tmp_path / "l.json"
    path.write_text(json.dumps(sample))
    (conv,) = data.locomo(path)
    assert conv.sessions[0].date == datetime(2023, 5, 8, 13, 56)
    assert [t.content for t in conv.sessions[0].turns] == ["Mel: I ran a race.", "Jo: Cool [shares a photo: a medal]"]
    assert [(q.category, q.evidence) for q in conv.questions] == [("single-hop", frozenset({"D1:1"}))]
    assert len(data.locomo(path, adversarial=True)[0].questions) == 2

    ids = harness.refs(conv)
    assert sorted(ids.values()) == ["D1:1", "D1:2"]
    msgs = harness.session_messages(conv)[0][1]
    assert [m["timestamp"] for m in msgs] == ["2023-05-08T13:56:00", "2023-05-08T13:56:01"]


def test_stratified_spreads_over_groups():
    items = [("a", i) for i in range(10)] + [("b", i) for i in range(2)]
    picked = data.stratified(items, lambda x: x[0], 4)
    assert sorted(g for g, _ in picked) == ["a", "a", "b", "b"]


def test_f1():
    assert harness.f1("The race", "race") == 1.0
    assert harness.f1("blue", "red") == 0.0


def test_plain_types_drop_schema_titles(project):
    text = variant.build_prompt(project, part(), plain_types=True)
    assert '- fact: fields {"content": "str"}.' in text and '"title"' not in text


def test_final_answer_line():
    assert harness.final("1. memory A\n2. so...\nAnswer: **7 May 2023**") == "7 May 2023"
    assert harness.final("no marker") == "no marker"
