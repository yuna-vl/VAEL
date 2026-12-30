"""Source ingestion and listing routes (/sources)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from vael.api.auth import require_owner
from vael.core.db import get_connection
from vael.core.sources import (
    CreateSourceResult,
    Source,
    SpaceNotFoundError,
    create_source,
    list_sources,
)

router = APIRouter(prefix="/sources", tags=["sources"])


class CreateSourceRequest(BaseModel):
    """Payload to ingest an immutable source."""

    space_id: UUID
    kind: str = Field(default="note", min_length=1, max_length=64)
    content: str = Field(min_length=1)
    title: str = Field(default="", max_length=512)
    uri: str = Field(default="", max_length=2048)
    occurred_at: datetime | None = None


@router.post("", response_model=CreateSourceResult, status_code=status.HTTP_201_CREATED)
async def post_source(
    body: CreateSourceRequest,
    request: Request,
    _owner: str = Depends(require_owner),
) -> CreateSourceResult:
    """Scrub, hash, deduplicate, and store an immutable source."""
    pool = request.app.state.pool
    async with get_connection(pool) as conn:
        try:
            return await create_source(
                conn,
                space_id=body.space_id,
                kind=body.kind,
                content=body.content,
                title=body.title,
                uri=body.uri,
                trust_level="trusted",
                occurred_at=body.occurred_at,
            )
        except SpaceNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc


@router.get("", response_model=list[Source])
async def get_sources(
    request: Request,
    space_id: UUID = Query(..., description="Space ID to scope sources."),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _owner: str = Depends(require_owner),
) -> list[Source]:
    """List sources strictly within the specified space."""
    pool = request.app.state.pool
    async with get_connection(pool) as conn:
        try:
            return await list_sources(
                conn,
                space_id=space_id,
                limit=limit,
                offset=offset,
            )
        except SpaceNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
