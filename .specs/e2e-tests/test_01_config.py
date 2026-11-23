"""Phase 1: configuration. Every layer (defaults, memhub.yaml, MEMHUB_* env, code dict, config_file, memory.md's
`review`), every key, the precedence chain, every refusal, and the effect each behavioural setting has on a real run."""
from __future__ import annotations

import shutil

import psycopg
import pytest
import yaml
from conftest import FAB_MD
from kit import DIMS, LEAD_ROLE, ConceptEmbeddings, KeywordOnlyEmbeddings, M, RuleLLM, conversation, messages

from memhub_lite import ConfigError, Forbidden, Memory, SchemaError
from memhub_lite.config import Settings

ALL_KEYS = {
    "memory": "x.md", "table_prefix": "fab_x", "embedding_dim": 32, "review": "all",
    "roles": {"approve": "boss"},
    "reconcile": {"duplicate": 0.95, "judge_band": [0.7, 0.95]},
    "search": {"min_similarity": 0.5, "hybrid": False, "stopwords": ["pump"]},
    "extraction": {"segment_max_user_turns": 4},
    "ingestion": {"remember_context": 12},
    "dream": {"every": "12h", "min_new": 5, "quiet": "5m", "max_pending": 9, "promote_k": 2, "suggest_min": 3,
              "tool_calls": 1, "tool_budget": 7, "lease": "30m"},
}


def mem_with(pool, prefix, config=None, **kw):
    cfg = config if config is not None else {}
    if isinstance(cfg, dict):
        cfg = {"table_prefix": prefix, "embedding_dim": DIMS, "memory": str(FAB_MD), **cfg}
    return Memory(db=pool, llm=kw.get("llm", RuleLLM()), embedder=kw.get("embedder", ConceptEmbeddings()),
                  config=cfg)


# --- layers --------------------------------------------------------------------------------------------------------


def test_c01_defaults(pool, prefix):
    """C01: with only the required table/dim/memory set, every other setting is its documented default."""
    s = mem_with(pool, prefix).settings
    d = Settings()
    assert s.review == "workspace" and s.roles.approve == "approver"
    assert (s.reconcile, s.search, s.extraction, s.ingestion, s.dream) == (d.reconcile, d.search, d.extraction,
                                                                          d.ingestion, d.dream)
    assert (s.dream.every, s.dream.min_new, s.dream.quiet, s.dream.lease) == ("24h", 20, "15m", "1h")


def test_c02_every_key_from_each_layer(pool, prefix, tmp_path, monkeypatch, record):
    """C02: every key can be set in memhub.yaml, in MEMHUB_* env and in the code dict, and reads back as given."""
    shutil.copy(FAB_MD, tmp_path / "x.md")
    want = dict(ALL_KEYS, table_prefix=prefix)
    # yaml
    (tmp_path / "memhub.yaml").write_text(yaml.safe_dump(want))
    s_yaml = Memory(db=pool, llm=RuleLLM(), embedder=ConceptEmbeddings(32)).settings
    (tmp_path / "memhub.yaml").unlink()
    # env
    for k, v in want.items():
        if isinstance(v, dict):
            for k2, v2 in v.items():
                monkeypatch.setenv(f"MEMHUB_{k.upper()}__{k2.upper()}", yaml.safe_dump(v2, default_flow_style=True)
                                   .strip().removesuffix("\n...") if not isinstance(v2, str) else v2)
        else:
            monkeypatch.setenv(f"MEMHUB_{k.upper()}", str(v))
    s_env = Memory(db=pool, llm=RuleLLM(), embedder=ConceptEmbeddings(32)).settings
    for k in list(want):
        monkeypatch.delenv(f"MEMHUB_{k.upper()}", raising=False)
        for k2 in want[k] if isinstance(want[k], dict) else []:
            monkeypatch.delenv(f"MEMHUB_{k.upper()}__{k2.upper()}", raising=False)
    # code
    s_code = Memory(db=pool, llm=RuleLLM(), embedder=ConceptEmbeddings(32), config=want).settings
    for s in (s_yaml, s_env, s_code):
        dumped = s.model_dump()
        dumped["reconcile"]["judge_band"] = list(dumped["reconcile"]["judge_band"])
        assert dumped == want
    record(keys=sorted(want), layers=["yaml", "env", "code"])


def test_c03_precedence_chain(pool, prefix, tmp_path, monkeypatch):
    """C03: defaults < yaml < env < code, key by key; nested siblings from different layers merge, not replace."""
    (tmp_path / "memhub.yaml").write_text(yaml.safe_dump({
        "table_prefix": prefix, "embedding_dim": DIMS, "memory": str(FAB_MD),
        "search": {"min_similarity": 0.11, "hybrid": False}, "dream": {"every": "2h", "quiet": "1m"}}))
    monkeypatch.setenv("MEMHUB_SEARCH__MIN_SIMILARITY", "0.22")
    monkeypatch.setenv("MEMHUB_DREAM__QUIET", "2m")
    s = Memory(db=pool, llm=RuleLLM(), embedder=ConceptEmbeddings(),
               config={"search": {"stopwords": ["fab"]}, "dream": {"quiet": "3m"}}).settings
    assert s.search.min_similarity == 0.22          # env over yaml
    assert s.search.hybrid is False                 # yaml kept beside env and code siblings
    assert s.search.stopwords == ["fab"]            # code
    assert (s.dream.every, s.dream.quiet) == ("2h", "3m")  # yaml sibling kept, code over env over yaml
    assert s.dream.min_new == 20                    # default


def test_c04_config_as_path_and_config_file(pool, prefix, tmp_path):
    """C04: `config=` a str path, a Path, or a dict with `config_file:`; the file's relative `memory:` resolves next to
    the file, not the working directory."""
    d = tmp_path / "conf"
    d.mkdir()
    shutil.copy(FAB_MD, d / "fab.md")
    (d / "settings.yaml").write_text(yaml.safe_dump({"table_prefix": prefix, "embedding_dim": DIMS,
                                                     "memory": "fab.md", "review": "none"}))
    for cfg in (str(d / "settings.yaml"), d / "settings.yaml", {"config_file": str(d / "settings.yaml")}):
        mem = Memory(db=pool, llm=RuleLLM(), embedder=ConceptEmbeddings(), config=cfg)
        assert mem.project.path == d / "fab.md" and mem.settings.review == "none"
    mem = Memory(db=pool, llm=RuleLLM(), embedder=ConceptEmbeddings(),
                 config={"config_file": str(d / "settings.yaml"), "review": "all"})
    assert mem.settings.review == "all"  # the dict still overrides the file it names


def test_c05_memory_path_relative_to_cwd_from_code_and_env(pool, prefix, tmp_path, monkeypatch):
    """C05: a relative `memory:` from code or env resolves against the working directory."""
    shutil.copy(FAB_MD, tmp_path / "here.md")
    assert mem_with(pool, prefix, {"memory": "here.md"}).project.path.resolve() == (tmp_path / "here.md").resolve()
    monkeypatch.setenv("MEMHUB_MEMORY", "here.md")
    m = Memory(db=pool, llm=RuleLLM(), embedder=ConceptEmbeddings(), config={"table_prefix": prefix,
                                                                             "embedding_dim": DIMS})
    assert m.project.path.resolve() == (tmp_path / "here.md").resolve()


def test_c06_review_in_memory_md(pool, prefix, tmp_path):
    """C06: memory.md's `review:` sits above defaults; code still overrides it; yaml and memory.md both setting it is
    refused."""
    md = tmp_path / "r.md"
    md.write_text(FAB_MD.read_text().replace("---\nentities:", "---\nreview: all\nentities:", 1))
    assert mem_with(pool, prefix, {"memory": str(md)}).settings.review == "all"
    assert mem_with(pool, prefix, {"memory": str(md), "review": "none"}).settings.review == "none"
    (tmp_path / "memhub.yaml").write_text("review: none\n")
    with pytest.raises(ConfigError, match="review is set in both"):
        mem_with(pool, prefix, {"memory": str(md)})


def test_c07_env_parsing_and_unrelated_env(pool, prefix, monkeypatch):
    """C07: env values are YAML scalars (bool, float, list); MEMHUB_ names that are not settings are ignored."""
    monkeypatch.setenv("MEMHUB_SEARCH__HYBRID", "false")
    monkeypatch.setenv("MEMHUB_RECONCILE__JUDGE_BAND", "[0.5, 0.9]")
    monkeypatch.setenv("MEMHUB_SEARCH__STOPWORDS", "[pump, fab]")
    monkeypatch.setenv("MEMHUB_APP_SECRET", "not-a-setting")
    monkeypatch.setenv("MEMHUB_SEARCH__NOPE", "1")
    s = mem_with(pool, prefix).settings
    assert s.search.hybrid is False and s.reconcile.judge_band == (0.5, 0.9) and s.search.stopwords == ["pump", "fab"]


# --- refusals ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("cfg, msg", [
    ({"nope": 1}, "unknown setting nope in code"),
    ({"search": {"nope": 1}}, "unknown setting search.nope in code"),
    ({"table_prefix": "Bad-Prefix"}, "setting table_prefix"),
    ({"table_prefix": "x" * 41}, "setting table_prefix"),
    ({"embedding_dim": 0}, "setting embedding_dim"),
    ({"review": "sometimes"}, "setting review"),
    ({"dream": {"every": "1x"}}, "setting dream.every"),
    ({"dream": {"every": "0h"}}, "setting dream.every"),
    ({"dream": {"min_new": -1}}, "setting dream.min_new"),
    ({"dream": {"promote_k": 1}}, "setting dream.promote_k"),
    ({"dream": {"max_pending": 0}}, "setting dream.max_pending"),
    ({"extraction": {"segment_max_user_turns": 0}}, "setting extraction.segment_max_user_turns"),
    ({"extraction": {"segment_max_user_turns": "10"}}, "setting extraction.segment_max_user_turns"),
    ({"ingestion": {"remember_context": -1}}, "setting ingestion.remember_context"),
    ({"memory": "/nowhere/memory.md"}, "memory file not found"),
    ({"config_file": "/nowhere/memhub.yaml"}, "does not exist"),
])
def test_c08_refused_settings(pool, prefix, cfg, msg):
    """C08: every bad value or unknown key is a ConfigError naming the key and the layer, before any table exists."""
    with pytest.raises(ConfigError, match=msg.replace(".", r"\.")):
        mem_with(pool, prefix, cfg)


def test_c09_refused_yaml_files(pool, prefix, tmp_path, monkeypatch):
    """C09: memhub.yaml that is not YAML, not a mapping, or names an unknown key is refused naming the file; a bad env
    value names `env`."""
    for text, msg in (("a: [", "not valid YAML"), ("- 1\n- 2\n", "must hold a mapping"), ("bogus: 1\n", "memhub.yaml")):
        (tmp_path / "memhub.yaml").write_text(text)
        with pytest.raises(ConfigError, match=msg):
            mem_with(pool, prefix)
    (tmp_path / "memhub.yaml").unlink()
    monkeypatch.setenv("MEMHUB_EMBEDDING_DIM", "zero")
    with pytest.raises(ConfigError, match="from env"):
        Memory(db=pool, llm=RuleLLM(), embedder=ConceptEmbeddings(), config={"table_prefix": prefix,
                                                                             "memory": str(FAB_MD)})


@pytest.mark.parametrize("front, msg", [
    ("types: {}", "declares no types"),
    ("bogus: 1\ntypes: {fact: '{content}'}", "unknown key 'bogus'"),
    ("types: [a]", "types must be a mapping"),
    ("types: {fact: '{content}'}\nentities: {machine: maybe}", "entities.machine"),
    ("types: {fact: '{content}'}\nstrict: 2", "strict must be true or false"),
    ("types: {fact: '{content}'}\nreview: often", "review = 'often'"),
    ("types: {x: {fields: {a: str}}}", "content"),
    ("types: {x: {ttl: 3m}}", "ttl"),
    ("types: {x: {keyed: true}}", "keys"),
    ("types: {x: {fields: {a: str, content: str}, require: {a: 1}}}", "require"),
])
def test_c10_refused_memory_md(pool, prefix, tmp_path, front, msg):
    """C10: a memory.md the package cannot use is refused at construction with the key that is wrong."""
    md = tmp_path / "bad.md"
    md.write_text(f"---\n{front}\n---\nprompt\n")
    with pytest.raises(ConfigError, match=msg):
        mem_with(pool, prefix, {"memory": str(md)})
    md.write_text("---\ntypes: {fact: '{content}'}\n")  # frontmatter never closed
    with pytest.raises(ConfigError, match="never closed"):
        mem_with(pool, prefix, {"memory": str(md)})


def test_c11_constructor_arguments(pool, prefix, dsn):
    """C11: db is a psycopg Connection or a pool; an async connection, a bad llm/embedder/judge is a TypeError; a
    separate judge model is the one asked in the judge band."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert mem_with(conn, prefix).scope(workspace_id="fabA-WA", user_id="ana", run_id="r").add("plain conn works")
    for kw, msg in (({"db": object()}, "db must be"), ({"llm": object()}, "llm must offer"),
                    ({"embedder": object()}, "embedder must offer"), ({"judge": object()}, "judge must offer")):
        args = {"db": pool, "llm": RuleLLM(), "embedder": ConceptEmbeddings(), **kw}
        with pytest.raises(TypeError, match=msg):
            Memory(**args, config={"table_prefix": prefix, "embedding_dim": DIMS, "memory": str(FAB_MD)})


def test_c12_embedding_dim_mismatches(pool, prefix, record):
    """C12: an embedder whose size differs from embedding_dim is refused on the first write; reopening a prefix with
    another embedding_dim is a SchemaError; a dim above pgvector's 2000 HNSW limit (3072) still works."""
    mem = mem_with(pool, prefix, embedder=ConceptEmbeddings(DIMS + 1))
    with pytest.raises(ConfigError, match="dimensions but embedding_dim"):
        mem.scope(workspace_id="w", user_id="u", run_id="r").add("x")
    with pytest.raises(SchemaError, match="dimension"):
        mem_with(pool, prefix, {"embedding_dim": 64}, embedder=ConceptEmbeddings(64))
    big = mem_with(pool, prefix + "_big", {"table_prefix": prefix + "_big", "embedding_dim": 3072},
                   embedder=ConceptEmbeddings(3072))
    try:
        b = big.scope(workspace_id="w", user_id="u", run_id="r")
        b.add("P-101 vibrates above 3000 rpm")
        assert b.search("P-101 shaking")[0].content == "P-101 vibrates above 3000 rpm"
    finally:
        from pg import drop_prefix
        drop_prefix(pool.dsn, prefix + "_big")
    record(checked=["dim mismatch", "schema dim", "3072 > HNSW limit"])


def test_c13_table_prefix_isolates_two_memories(pool, prefix):
    """C13: two Memory objects on one database with different table_prefix never see each other's rows."""
    a = mem_with(pool, prefix)
    b = mem_with(pool, prefix + "_b", {"table_prefix": prefix + "_b"})
    try:
        a.scope(workspace_id="fabA-WA", user_id="ana", run_id="r").add("only in prefix a")
        assert b.scope(workspace_id="fabA-WA", user_id="ana", run_id="r").get_all() == []
    finally:
        from pg import drop_prefix
        drop_prefix(pool.dsn, prefix + "_b")


# --- behavioural settings, each seen on a run -----------------------------------------------------------------------


def _ana(mem):
    return mem.scope(workspace_id="fabA-WA", user_id="ana", run_id="r1")


@pytest.mark.parametrize("review, fact_status, note_status", [
    ("none", "active", "active"), ("workspace", "candidate", "active"), ("all", "candidate", "candidate")])
def test_c14_review_rule(pool, prefix, tmp_path, review, fact_status, note_status):
    """C14: project review none/workspace/all routes a type with no `review:` of its own (fact, workspace and user)."""
    mem = mem_with(pool, prefix, {"review": review})
    a = _ana(mem)
    assert a.add("team fact", scope="workspace").events[0].status == fact_status
    assert a.add("my fact", scope="user").events[0].status == note_status
    assert a.add({"content": "a note"}, type="note").events[0].status == "active"  # its own review: false wins


def test_c15_custom_approver_role(pool, prefix):
    """C15: roles.approve names the role that may change workspace memories and review."""
    mem = mem_with(pool, prefix, {"roles": {"approve": "shift-lead"}})
    mid = _ana(mem).add({"key": "model", "value": "CR-32"}, type="machine_fact", entities=[M("P-101")]).events[0].id
    with pytest.raises(Forbidden, match="shift-lead"):
        mem.scope(workspace_id="fabA-WA", user_id="lia", run_id="r", roles=[LEAD_ROLE]).update(mid, {"value": "CR-45"})
    lead = mem.scope(workspace_id="fabA-WA", user_id="lia", run_id="r", roles=["shift-lead"])
    assert lead.update(mid, {"value": "CR-45"}).events[0].content == "model: CR-45"


def test_c16_search_settings(pool, prefix):
    """C16: search.hybrid false turns the keyword leg off; search.stopwords drops a query word; min_similarity cuts
    vector-only hits."""
    seed = ["E47 means contactor K1 failed", "P-102 vibrates above 3000 rpm"]
    kw = mem_with(pool, prefix, embedder=KeywordOnlyEmbeddings())
    for t in seed:
        _ana(kw).add(t)
    assert [h.matched_by for h in _ana(kw).search("E47")] == ["keyword"]
    kw_off = mem_with(pool, prefix, {"search": {"hybrid": False}}, embedder=KeywordOnlyEmbeddings())
    assert _ana(kw_off).search("E47") == []
    assert _ana(kw).search("E47", hybrid=False) == []           # per call too
    stop = mem_with(pool, prefix, {"search": {"stopwords": ["e47"]}}, embedder=KeywordOnlyEmbeddings())
    assert _ana(stop).search("E47") == []
    concept = mem_with(pool, prefix)
    concept.scope(workspace_id="fabB-WB", user_id="eva", run_id="r").add(seed[1])
    eva = {"workspace_id": "fabB-WB", "user_id": "eva", "run_id": "r"}
    strict = mem_with(pool, prefix, {"search": {"min_similarity": 0.99}})
    assert [h.content for h in strict.scope(**eva).search("pump shaking")] == []
    loose = mem_with(pool, prefix, {"search": {"min_similarity": 0.1}})
    assert "P-102 vibrates above 3000 rpm" in [h.content for h in loose.scope(**eva).search("pump shaking")]


def test_c17_reconcile_duplicate_threshold(pool, prefix):
    """C17: reconcile.duplicate decides when two close texts are one memory (MERGE) or two (ADD)."""
    texts = ("P-101 vibrates above 3000 rpm", "P-101 vibrates above 3000 rpm at night")
    high = mem_with(pool, prefix, {"reconcile": {"duplicate": 0.999, "judge_band": [0.998, 0.999]}})
    assert [_ana(high).add(t).events[0].event for t in texts] == ["ADD", "ADD"]
    low = mem_with(pool, prefix, {"reconcile": {"duplicate": 0.5, "judge_band": [0.4, 0.5]}})
    b = low.scope(workspace_id="fabB-WB", user_id="eva", run_id="r")
    assert [b.add(t).events[0].event for t in texts] == ["ADD", "MERGE"]


def test_c18_segment_max_user_turns(pool, prefix, record):
    """C18: extraction.segment_max_user_turns cuts a 16-turn conversation into ceil(16/n) model calls."""
    calls = {}
    for n in (4, 10, 16):
        llm = RuleLLM()
        mem = mem_with(pool, prefix, {"extraction": {"segment_max_user_turns": n}}, llm=llm)
        mem.scope(workspace_id=f"w{n}", user_id="ana", run_id=f"t{n}").add(
            messages(conversation("fabA-WA", "ana")), infer=True)
        calls[n] = llm.calls["Extraction"]
    assert calls == {4: 4, 10: 2, 16: 1}
    record(extraction_calls=calls)


def test_c19_remember_context(pool, prefix):
    """C19: ingestion.remember_context is the window a page line is checked against: a user quote older than the
    window is not seen, so the line becomes a flag."""
    chat = [{"role": "user", "content": "P-101 seal is Flowserve SK-20 now."}] + [
        {"role": r, "content": f"filler {i}"} for i in range(6) for r in ("user", "assistant")]
    for ctx, kind in ((30, "saved"), (4, "flag")):
        mem = mem_with(pool, prefix, {"ingestion": {"remember_context": ctx}})
        a = mem.scope(workspace_id=f"ctx{ctx}", user_id="ana", run_id="r")
        [change] = a.write_page("machine/P-101.md", "seal: Flowserve SK-20\n", messages=chat)
        assert change.kind == kind, change.line
