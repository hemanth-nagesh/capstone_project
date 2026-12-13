from __future__ import annotations

from fastapi import Header, HTTPException

from .config import settings


def require_token(authorization: str | None = Header(default=None)) -> str:
    if not settings.require_auth:
        return "demo"
    expected = f"Bearer {settings.api_token}"
    if not authorization or authorization.strip() != expected:
        raise HTTPException(status_code=401, detail="Missing or invalid bearer token.")
    return authorization.replace("Bearer ", "").strip()
