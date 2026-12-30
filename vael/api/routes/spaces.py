"""Memory space routes (/spaces)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from vael.api.auth import require_owner
from vael.core.db import get_connection
from vael.core.sources import Space, SpaceAlreadyExistsError, create_space, list_spaces

router = APIRouter(prefix="/spaces", tags=["spaces"])


class CreateSpaceRequest(BaseModel):
    """Payload to create a memory space."""

    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)


@router.post("", response_model=Space, status_code=status.HTTP_201_CREATED)
async def post_space(
    body: CreateSpaceRequest,
    request: Request,
    _owner: str = Depends(require_owner),
) -> Space:
    """Create a new memory space."""
    pool = request.app.state.pool
    async with get_connection(pool) as conn:
        try:
            return await create_space(conn, name=body.name, description=body.description)
        except SpaceAlreadyExistsError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc


@router.get("", response_model=list[Space])
async def get_spaces(
    request: Request,
    _owner: str = Depends(require_owner),
) -> list[Space]:
    """List all memory spaces."""
    pool = request.app.state.pool
    async with get_connection(pool) as conn:
        return await list_spaces(conn)
