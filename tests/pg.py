"""Where the tests' Postgres comes from: `$MEMHUB_TEST_DSN`, else a pgvector Docker container. Never skipped."""
from __future__ import annotations

import subprocess
import time
import uuid
from collections.abc import Callable, Mapping

import psycopg
import pytest

IMAGE = "pgvector/pgvector:pg17"
NO_POSTGRES = (
    "memhub-lite tests need Postgres with pgvector: set MEMHUB_TEST_DSN to a test database, "
    f"or start Docker so the tests can run {IMAGE}"
)


def start_docker() -> tuple[str, Callable[[], None]]:
    """Start a throwaway pgvector container; return its DSN and how to stop it."""
    name = f"memhub-lite-test-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=memhub", "-p", "127.0.0.1::5432", IMAGE],
        check=True, capture_output=True, text=True,
    )
    stop = lambda: subprocess.run(["docker", "stop", name], check=False, capture_output=True)
    port = subprocess.run(["docker", "port", name, "5432/tcp"], check=True, capture_output=True,
                          text=True).stdout.strip().splitlines()[0].rsplit(":", 1)[1]
    dsn = f"postgresql://postgres:memhub@127.0.0.1:{port}/postgres"
    deadline = time.time() + 60
    while True:
        try:
            psycopg.connect(dsn, connect_timeout=2).close()
            return dsn, stop
        except psycopg.OperationalError:
            if time.time() > deadline:
                stop()
                raise
            time.sleep(0.5)


def postgres_dsn(environ: Mapping[str, str], start: Callable[[], tuple[str, Callable[[], None]]] = start_docker,
                 ) -> tuple[str, Callable[[], None]]:
    """`$MEMHUB_TEST_DSN` when set, else `start()`; with neither, the run fails naming both options."""
    if environ.get("MEMHUB_TEST_DSN"):
        return environ["MEMHUB_TEST_DSN"], lambda: None
    try:
        return start()
    except Exception as exc:  # noqa: BLE001 - docker missing, daemon down, image pull failed
        pytest.fail(f"{NO_POSTGRES} ({exc})", pytrace=False)


def new_prefix() -> str:
    return f"t_{uuid.uuid4().hex[:12]}"


def drop_prefix(dsn: str, prefix: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as conn:
        for table in ("memory", "meta", "runs", "dream"):
            conn.execute(f"DROP TABLE IF EXISTS {prefix}_{table}")
