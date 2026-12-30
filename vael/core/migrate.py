"""Idempotent SQL migration runner for Vael."""

from __future__ import annotations

import asyncio
from pathlib import Path

import psycopg

from vael.core.config import get_settings

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "db" / "migrations"


async def apply_migrations(
    database_url: str | None = None,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> list[str]:
    """Apply all pending SQL migrations in lexical order.

    Returns the list of migration filenames applied in this run.
    """
    dsn = database_url or get_settings().database_url
    sql_files = sorted(migrations_dir.glob("*.sql"))
    applied_now: list[str] = []

    async with await psycopg.AsyncConnection.connect(dsn) as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename text PRIMARY KEY,
                applied_at timestamptz NOT NULL DEFAULT now()
            );
            """
        )
        await conn.commit()

        async with conn.cursor() as cur:
            await cur.execute("SELECT filename FROM schema_migrations;")
            already_applied = {row[0] for row in await cur.fetchall()}

        for path in sql_files:
            if path.name in already_applied:
                continue
            sql = path.read_text(encoding="utf-8")
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s);",
                    (path.name,),
                )
            applied_now.append(path.name)

    return applied_now


def main() -> None:
    """CLI entrypoint: `uv run python -m vael.core.migrate`."""
    applied = asyncio.run(apply_migrations())
    if applied:
        print(f"Applied migrations: {', '.join(applied)}")
    else:
        print("Database is up to date.")


if __name__ == "__main__":
    main()
