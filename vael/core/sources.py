"""Core domain operations for memory spaces and immutable sources."""

from __future__ import annotations

import hashlib
from datetime import datetime
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation
from pydantic import BaseModel

from vael.core.redactor import scrub_source_fields


class Space(BaseModel):
    """Memory space isolating projects or tools."""

    id: UUID
    name: str
    description: str
    created_at: datetime


class Source(BaseModel):
    """Immutable, pre-scrubbed source record."""

    id: UUID
    space_id: UUID
    kind: str
    title: str
    uri: str
    content: str
    content_hash: str
    trust_level: str
    occurred_at: datetime
    created_at: datetime


class CreateSourceResult(BaseModel):
    """Outcome of storing a source, including dedup and redaction counts."""

    source: Source
    deduplicated: bool
    redactions_applied: int


class SpaceAlreadyExistsError(ValueError):
    """Raised when creating a space with a duplicate name."""


class SpaceNotFoundError(LookupError):
    """Raised when a referenced space does not exist."""


async def create_space(
    conn: AsyncConnection,
    name: str,
    description: str = "",
) -> Space:
    """Create a new memory space."""
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO space (name, description)
                VALUES (%s, %s)
                RETURNING id, name, description, created_at;
                """,
                (name.strip(), description),
            )
            row = await cur.fetchone()
        await conn.commit()
    except UniqueViolation as exc:
        await conn.rollback()
        raise SpaceAlreadyExistsError(f"Space '{name}' already exists.") from exc
    return Space(**row)


async def list_spaces(conn: AsyncConnection) -> list[Space]:
    """List all memory spaces ordered by creation time."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT id, name, description, created_at
            FROM space
            ORDER BY created_at ASC;
            """
        )
        rows = await cur.fetchall()
    return [Space(**row) for row in rows]


async def get_space(conn: AsyncConnection, space_id: UUID) -> Space:
    """Fetch a single space by ID or raise SpaceNotFoundError."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT id, name, description, created_at
            FROM space
            WHERE id = %s;
            """,
            (space_id,),
        )
        row = await cur.fetchone()
    if row is None:
        raise SpaceNotFoundError(f"Space {space_id} not found.")
    return Space(**row)


async def create_source(
    conn: AsyncConnection,
    space_id: UUID,
    kind: str,
    content: str,
    title: str = "",
    uri: str = "",
    trust_level: str = "trusted",
    occurred_at: datetime | None = None,
) -> CreateSourceResult:
    """Scrub, hash, deduplicate, and store an immutable source.

    Secrets are scrubbed from content, title, and uri BEFORE hashing or
    persisting to PostgreSQL.
    """
    await get_space(conn, space_id)

    scrubbed = scrub_source_fields(content=content, title=title, uri=uri)
    content_hash = hashlib.sha256(scrubbed.content.encode("utf-8")).hexdigest()

    async with conn.cursor() as cur:
        if occurred_at is not None:
            await cur.execute(
                """
                INSERT INTO source (
                    space_id, kind, title, uri, content, content_hash, trust_level, occurred_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (space_id, content_hash) DO NOTHING
                RETURNING id, space_id, kind, title, uri, content, content_hash,
                          trust_level, occurred_at, created_at;
                """,
                (
                    space_id,
                    kind,
                    scrubbed.title,
                    scrubbed.uri,
                    scrubbed.content,
                    content_hash,
                    trust_level,
                    occurred_at,
                ),
            )
        else:
            await cur.execute(
                """
                INSERT INTO source (
                    space_id, kind, title, uri, content, content_hash, trust_level
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (space_id, content_hash) DO NOTHING
                RETURNING id, space_id, kind, title, uri, content, content_hash,
                          trust_level, occurred_at, created_at;
                """,
                (
                    space_id,
                    kind,
                    scrubbed.title,
                    scrubbed.uri,
                    scrubbed.content,
                    content_hash,
                    trust_level,
                ),
            )
        row = await cur.fetchone()
        deduplicated = row is None

        if deduplicated:
            await cur.execute(
                """
                SELECT id, space_id, kind, title, uri, content, content_hash,
                       trust_level, occurred_at, created_at
                FROM source
                WHERE space_id = %s AND content_hash = %s;
                """,
                (space_id, content_hash),
            )
            row = await cur.fetchone()

    await conn.commit()
    return CreateSourceResult(
        source=Source(**row),
        deduplicated=deduplicated,
        redactions_applied=scrubbed.total_redactions,
    )


async def list_sources(
    conn: AsyncConnection,
    space_id: UUID,
    limit: int = 50,
    offset: int = 0,
) -> list[Source]:
    """List sources strictly isolated to the given space_id."""
    await get_space(conn, space_id)
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT id, space_id, kind, title, uri, content, content_hash,
                   trust_level, occurred_at, created_at
            FROM source
            WHERE space_id = %s
            ORDER BY occurred_at DESC, created_at DESC
            LIMIT %s OFFSET %s;
            """,
            (space_id, limit, offset),
        )
        rows = await cur.fetchall()
    return [Source(**row) for row in rows]
