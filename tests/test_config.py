"""Settings: defaults < memhub.yaml < MEMHUB_* env < code (checks C10, C27-C32)."""
from __future__ import annotations

import pytest

from memhub_lite import ConfigError, Memory
from memhub_lite.config import resolve


@pytest.fixture(autouse=True)
def clean(tmp_path, monkeypatch):
    """Every test starts in an empty folder with no MEMHUB_* setting in the env."""
    monkeypatch.chdir(tmp_path)
    for name in [n for n in __import__("os").environ if n.startswith("MEMHUB_") and n != "MEMHUB_TEST_DSN"]:
        monkeypatch.delenv(name)


@pytest.mark.parametrize("value,ok", [
    ("memhub_backfill", True),
    ("Plant_A", False),
    ("memhub; drop table x", False),
    ("a" * 41, False),
    ("a" * 40, True),
])
def test_table_prefix_rule(value, ok, pool, llm, emb):
    if ok:
        assert resolve({"table_prefix": value}).table_prefix == value
        return
    with pytest.raises(ConfigError) as err:
        Memory(db=pool, llm=llm, embedder=emb, config={"table_prefix": value, "embedding_dim": 16})
    assert "table_prefix" in str(err.value)
    assert pool.checkouts == 0


def test_layer_precedence(tmp_path, monkeypatch):
    assert resolve(None).table_prefix == "memhub"
    (tmp_path / "memhub.yaml").write_text("table_prefix: a\n")
    assert resolve(None).table_prefix == "a"
    monkeypatch.setenv("MEMHUB_TABLE_PREFIX", "b")
    assert resolve(None).table_prefix == "b"
    assert resolve({"table_prefix": "c"}).table_prefix == "c"


def test_layer_precedence_keeps_nested_siblings(tmp_path, monkeypatch):
    (tmp_path / "memhub.yaml").write_text("reconcile:\n  judge_band: [0.7, 0.9]\nsearch:\n  hybrid: false\n")
    monkeypatch.setenv("MEMHUB_RECONCILE__DUPLICATE", "0.95")
    s = resolve({"search": {"min_similarity": 0.5}})
    assert s.reconcile.judge_band == (0.7, 0.9) and s.reconcile.duplicate == 0.95
    assert s.search.hybrid is False and s.search.min_similarity == 0.5


def test_env_nested_yaml_scalars(monkeypatch):
    monkeypatch.setenv("MEMHUB_RECONCILE__DUPLICATE", "0.9")
    monkeypatch.setenv("MEMHUB_EMBEDDING_DIM", "16")
    s = resolve(None)
    assert s.reconcile.duplicate == 0.9 and isinstance(s.reconcile.duplicate, float)
    assert s.embedding_dim == 16 and isinstance(s.embedding_dim, int)


def test_config_argument_forms(tmp_path):
    assert resolve(None).embedding_dim == 1536  # no ./memhub.yaml: defaults
    (tmp_path / "memhub.yaml").write_text("embedding_dim: 32\n")
    other = tmp_path / "other.yaml"
    other.write_text("embedding_dim: 64\ntable_prefix: other\n")
    assert resolve(None).embedding_dim == 32
    assert resolve(str(other)).embedding_dim == 64
    assert resolve(other).embedding_dim == 64
    under = resolve({"table_prefix": "code"})  # ./memhub.yaml still beneath the dict
    assert (under.embedding_dim, under.table_prefix) == (32, "code")
    chosen = resolve({"config_file": str(other), "embedding_dim": 8})
    assert (chosen.embedding_dim, chosen.table_prefix) == (8, "other")


def test_missing_config_path(tmp_path):
    missing = tmp_path / "nope.yaml"
    with pytest.raises(ConfigError) as err:
        resolve(str(missing))
    assert str(missing) in str(err.value)
    with pytest.raises(ConfigError) as err:
        resolve({"config_file": str(missing)})
    assert str(missing) in str(err.value)


@pytest.mark.parametrize("key", ["db", "dsn", "password", "tabel_prefix"])
def test_unknown_keys(key, tmp_path, monkeypatch):
    (tmp_path / "memhub.yaml").write_text(f"{key}: x\n")
    with pytest.raises(ConfigError) as err:
        resolve(None)
    assert key in str(err.value) and "memhub.yaml" in str(err.value)
    (tmp_path / "memhub.yaml").unlink()
    with pytest.raises(ConfigError) as err:
        resolve({key: "x"})
    assert key in str(err.value) and "code" in str(err.value)


def test_unknown_keys_nested_refused():
    with pytest.raises(ConfigError) as err:
        resolve({"reconcile": {"duplicat": 0.9}})
    assert "duplicat" in str(err.value)


def test_unknown_keys_env_ignored(monkeypatch):
    monkeypatch.setenv("MEMHUB_NOT_A_SETTING", "x")
    monkeypatch.setenv("MEMHUB_TEST_DSN", "postgresql://ignored")
    assert resolve(None).table_prefix == "memhub"


def test_invalid_value_names_layer(monkeypatch):
    monkeypatch.setenv("MEMHUB_EMBEDDING_DIM", "abc")
    with pytest.raises(ConfigError) as err:
        resolve(None)
    msg = str(err.value)
    assert "embedding_dim" in msg and "env" in msg and "abc" in msg
