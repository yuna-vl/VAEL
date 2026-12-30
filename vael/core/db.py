"""Async PostgreSQL connection pool helpers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from vael.core.config import get_settings


def create_pool(database_url: str | None = None) -> AsyncConnectionPool:
    """Create an unopened AsyncConnectionPool configured for dict rows."""
    dsn = database_url or get_settings().database_url
    return AsyncConnectionPool(
        conninfo=dsn,
        open=False,
        kwargs={"row_factory": dict_row},
    )


@asynccontextmanager
async def get_connection(pool: AsyncConnectionPool) -> AsyncIterator[AsyncConnection]:
    """Borrow an async connection from the pool."""
    async with pool.connection() as conn:
        yield conn
