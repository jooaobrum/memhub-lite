"""Where the tests' Postgres comes from (check C33)."""
from __future__ import annotations

import pytest
from pg import new_prefix, postgres_dsn


def test_postgres_fixture_rule_uses_dsn_without_docker():
    def start():
        raise AssertionError("docker must not start when MEMHUB_TEST_DSN is set")

    dsn, _stop = postgres_dsn({"MEMHUB_TEST_DSN": "postgresql://x/y"}, start)
    assert dsn == "postgresql://x/y"


def test_postgres_fixture_rule_starts_docker_without_dsn():
    calls = []

    def start():
        calls.append(1)
        return "postgresql://docker/db", lambda: None

    assert postgres_dsn({}, start)[0] == "postgresql://docker/db"
    assert calls == [1]


def test_postgres_fixture_rule_fails_not_skips():
    def start():
        raise FileNotFoundError("docker")

    with pytest.raises(pytest.fail.Exception) as err:
        postgres_dsn({}, start)
    assert "MEMHUB_TEST_DSN" in str(err.value) and "Docker" in str(err.value)


def test_postgres_fixture_rule_prefix_per_test(prefix):
    assert prefix != new_prefix()
    assert prefix.startswith("t_")
