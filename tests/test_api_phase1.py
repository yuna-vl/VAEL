"""Phase 1 integration tests against a dedicated test database (never the real DB)."""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from urllib.parse import urlparse, urlunparse

import httpx
import psycopg
import pytest
import pytest_asyncio

from vael.api.main import create_app
from vael.core.config import Settings
from vael.core.migrate import apply_migrations


def _resolve_test_dsn() -> str:
    """Resolve a dedicated test database URL (never the main `vael` database)."""
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        parsed = urlparse(explicit)
        if parsed.path.lstrip("/") == "vael":
            raise RuntimeError("Refusing to run integration tests against main 'vael' DB.")
        return explicit

    base_url = Settings().database_url
    parsed = urlparse(base_url)
    return urlunparse(parsed._replace(path="/vael_test"))


def _admin_dsn(test_dsn: str) -> str:
    parsed = urlparse(test_dsn)
    return urlunparse(parsed._replace(path="/postgres"))


@pytest_asyncio.fixture(scope="module")
async def test_dsn() -> str:
    dsn = _resolve_test_dsn()
    db_name = urlparse(dsn).path.lstrip("/")
    admin_url = _admin_dsn(dsn)

    async with await psycopg.AsyncConnection.connect(admin_url, autocommit=True) as conn:
        await conn.execute(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid();",
            (db_name,),
        )
        await conn.execute(f'DROP DATABASE IF EXISTS "{db_name}";')
        await conn.execute(f'CREATE DATABASE "{db_name}";')

    await apply_migrations(database_url=dsn)
    return dsn


@pytest_asyncio.fixture
async def client(test_dsn: str):
    settings = Settings(
        database_url=test_dsn,
        vael_owner_username="owner",
        vael_owner_password="test-owner-password",
        vael_secret_key="test-secret-key-for-phase1-integration-tests",
        vael_cookie_secure=False,
    )
    app = create_app(settings=settings, database_url=test_dsn)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as http_client:
            yield http_client


@pytest.mark.asyncio
async def test_pgvector_version_and_iterative_scan(test_dsn: str) -> None:
    async with await psycopg.AsyncConnection.connect(test_dsn) as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT extversion FROM pg_extension WHERE extname = 'vector';"
            )
            row = await cur.fetchone()
            assert row is not None
            major, minor, *_ = (int(p) for p in row[0].split("."))
            assert (major, minor) >= (0, 8), f"Expected pgvector >= 0.8.0, got {row[0]}"

            await cur.execute("SET LOCAL hnsw.iterative_scan = strict_order;")
            await cur.execute("SHOW hnsw.iterative_scan;")
            setting = await cur.fetchone()
            assert setting is not None and setting[0] == "strict_order"


@pytest.mark.asyncio
async def test_auth_spaces_sources_redaction_and_isolation(
    client: httpx.AsyncClient,
    test_dsn: str,
) -> None:
    # Healthcheck works without auth
    health = await client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    # Unauthenticated access is rejected
    assert (await client.get("/spaces")).status_code == 401
    assert (await client.get("/auth/me")).status_code == 401

    # Wrong password rejected
    bad_login = await client.post(
        "/auth/login",
        json={"username": "owner", "password": "wrong"},
    )
    assert bad_login.status_code == 401

    # Valid login sets session cookie
    login = await client.post(
        "/auth/login",
        json={"username": "owner", "password": "test-owner-password"},
    )
    assert login.status_code == 200
    assert (await client.get("/auth/me")).json() == {"username": "owner"}

    # Create two isolated spaces
    r_a = await client.post("/spaces", json={"name": "alpha", "description": "Space A"})
    r_b = await client.post("/spaces", json={"name": "beta", "description": "Space B"})
    assert r_a.status_code == 201
    assert r_b.status_code == 201
    space_a = r_a.json()["id"]
    space_b = r_b.json()["id"]

    # Duplicate space name returns 409
    dup_space = await client.post("/spaces", json={"name": "alpha"})
    assert dup_space.status_code == 409

    # Ingest source with secrets in content, title, and uri + explicit occurred_at
    occurred = "2026-12-20T09:30:00Z"
    raw_content = "Meeting note: token sk-proj-abcdef1234567890abcdef123456"
    raw_title = "DB postgresql://vael:DbSecret99@localhost:5432/vael"
    raw_uri = "https://user:UriSecret88@docs.local/runbook"

    s1 = await client.post(
        "/sources",
        json={
            "space_id": space_a,
            "kind": "note",
            "content": raw_content,
            "title": raw_title,
            "uri": raw_uri,
            "occurred_at": occurred,
        },
    )
    assert s1.status_code == 201
    body1 = s1.json()
    assert body1["deduplicated"] is False
    assert body1["redactions_applied"] == 3
    src = body1["source"]
    assert "sk-proj-abcdef1234567890abcdef123456" not in src["content"]
    assert "DbSecret99" not in src["title"]
    assert "UriSecret88" not in src["uri"]

    # Hash must match the SCRUBBED content, never the raw secret content
    expected_hash = hashlib.sha256(src["content"].encode("utf-8")).hexdigest()
    assert src["content_hash"] == expected_hash
    assert datetime.fromisoformat(src["occurred_at"]) == datetime(
        2026, 12, 20, 9, 30, tzinfo=timezone.utc
    )

    # Confirm no raw secret ever landed in PostgreSQL
    async with await psycopg.AsyncConnection.connect(test_dsn) as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT content, title, uri FROM source WHERE id = %s;",
                (src["id"],),
            )
            db_row = await cur.fetchone()
            assert db_row is not None
            assert "sk-proj-" not in db_row[0]
            assert "DbSecret99" not in db_row[1]
            assert "UriSecret88" not in db_row[2]

    # Duplicate content in the SAME space deduplicates and keeps only 1 row in DB
    s1_dup = await client.post(
        "/sources",
        json={
            "space_id": space_a,
            "kind": "note",
            "content": raw_content,
        },
    )
    assert s1_dup.status_code == 201
    assert s1_dup.json()["deduplicated"] is True
    assert s1_dup.json()["source"]["id"] == src["id"]

    async with await psycopg.AsyncConnection.connect(test_dsn) as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT COUNT(*) FROM source WHERE space_id = %s;",
                (space_a,),
            )
            count_row = await cur.fetchone()
            assert count_row is not None and count_row[0] == 1

    # Per-space isolation: Space B cannot see Space A's sources
    list_b = await client.get("/sources", params={"space_id": space_b})
    assert list_b.status_code == 200
    assert list_b.json() == []

    # Same content in Space B is stored independently in Space B
    s_b = await client.post(
        "/sources",
        json={
            "space_id": space_b,
            "kind": "note",
            "content": raw_content,
        },
    )
    assert s_b.status_code == 201
    assert s_b.json()["deduplicated"] is False
    assert s_b.json()["source"]["id"] != src["id"]

    list_a = await client.get("/sources", params={"space_id": space_a})
    list_b_after = await client.get("/sources", params={"space_id": space_b})
    assert len(list_a.json()) == 1
    assert len(list_b_after.json()) == 1
    assert list_a.json()[0]["space_id"] == space_a
    assert list_b_after.json()[0]["space_id"] == space_b

    # Logout clears session
    await client.post("/auth/logout")
    assert (await client.get("/auth/me")).status_code == 401


@pytest.mark.asyncio
async def test_sources_differing_only_in_secret_deduplicate_and_occurred_at_defaults(
    client: httpx.AsyncClient,
) -> None:
    login = await client.post(
        "/auth/login",
        json={"username": "owner", "password": "test-owner-password"},
    )
    assert login.status_code == 200

    sp = await client.post("/spaces", json={"name": "secret-dedup-space"})
    assert sp.status_code == 201
    space_id = sp.json()["id"]

    before = datetime.now(timezone.utc)
    r1 = await client.post(
        "/sources",
        json={
            "space_id": space_id,
            "kind": "note",
            "content": "Deploy key is sk-proj-FIRSTSECRET1234567890abcdef",
        },
    )
    after = datetime.now(timezone.utc)
    assert r1.status_code == 201
    body1 = r1.json()
    assert body1["deduplicated"] is False
    occ = datetime.fromisoformat(body1["source"]["occurred_at"])
    assert before <= occ <= after

    # Second input differs ONLY in the secret value -> scrubs to identical text & hash -> deduplicates
    r2 = await client.post(
        "/sources",
        json={
            "space_id": space_id,
            "kind": "note",
            "content": "Deploy key is sk-proj-SECONDSECRET0987654321fedcba",
        },
    )
    assert r2.status_code == 201
    body2 = r2.json()
    assert body2["deduplicated"] is True
    assert body2["source"]["id"] == body1["source"]["id"]


@pytest.mark.asyncio
async def test_secrets_never_appear_in_422_errors_or_logs(
    client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    login = await client.post(
        "/auth/login",
        json={"username": "owner", "password": "test-owner-password"},
    )
    assert login.status_code == 200

    secret_token = "sk-proj-LEAKTEST9876543210abcdef1234"
    secret_uri = "postgresql://vael:LeakPass777@127.0.0.1:5432/vael"

    with caplog.at_level("DEBUG"):
        resp = await client.post(
            "/sources",
            json={
                "space_id": "not-a-valid-uuid",
                "kind": "note",
                "content": f"Secret {secret_token}",
                "uri": secret_uri,
            },
        )

    assert resp.status_code == 422
    assert secret_token not in resp.text
    assert "LeakPass777" not in resp.text
    assert secret_token not in caplog.text
    assert "LeakPass777" not in caplog.text


def test_resolve_test_dsn_refuses_real_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "TEST_DATABASE_URL",
        "postgresql://vael:pass@127.0.0.1:5432/vael",
    )
    with pytest.raises(RuntimeError, match="Refusing to run integration tests"):
        _resolve_test_dsn()
