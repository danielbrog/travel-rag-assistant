from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel


class Health(BaseModel):
    status: Literal["ok"]


router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> Health:
    """Liveness only: no database, no Claude, no access code.

    Lambda Web Adapter calls it as the readiness check on every cold start, so it must stay
    cheap and must not wake the Neon database.
    """
    return Health(status="ok")
