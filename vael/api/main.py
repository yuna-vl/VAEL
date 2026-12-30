"""FastAPI application factory for Vael."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from vael.api.routes import auth, sources, spaces
from vael.core.config import Settings, get_settings
from vael.core.db import create_pool, get_connection
from vael.core.redactor import scrub_text


def _scrub_value(value: Any) -> Any:
    """Recursively scrub secrets from validation error payloads."""
    if isinstance(value, str):
        return scrub_text(value).text
    if isinstance(value, list):
        return [_scrub_value(item) for item in value]
    if isinstance(value, dict):
        return {k: _scrub_value(v) for k, v in value.items()}
    return value


def create_app(
    settings: Settings | None = None,
    database_url: str | None = None,
) -> FastAPI:
    """Create and configure the Vael FastAPI application."""
    resolved_settings = settings or get_settings()
    resolved_dsn = database_url or resolved_settings.database_url

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = create_pool(resolved_dsn)
        await pool.open(wait=True)
        app.state.pool = pool
        app.state.settings = resolved_settings
        try:
            yield
        finally:
            await pool.close()

    app = FastAPI(title="Vael API", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        scrubbed_errors = _scrub_value(jsonable_encoder(exc.errors()))
        return JSONResponse(status_code=422, content={"detail": scrubbed_errors})

    @app.get("/health", tags=["health"])
    async def health(request: Request) -> dict[str, str]:
        async with get_connection(request.app.state.pool) as conn:
            await conn.execute("SELECT 1;")
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(spaces.router)
    app.include_router(sources.router)
    return app


app = create_app()
