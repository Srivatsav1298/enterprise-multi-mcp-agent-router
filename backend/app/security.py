from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import Header, HTTPException, Request

from .config import get_settings

ROLE_RANK = {"viewer": 1, "operator": 2, "admin": 3}
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


def role_for_key(api_key: str | None) -> str | None:
    settings = get_settings()
    mapping = {
        settings.viewer_api_key: "viewer",
        settings.operator_api_key: "operator",
        settings.admin_api_key: "admin",
    }
    if not api_key:
        return None
    return mapping.get(api_key)


def require_role(minimum: str):
    async def dependency(
        request: Request, x_api_key: str | None = Header(default=None)
    ) -> str:
        role = role_for_key(x_api_key)
        if role is None:
            raise HTTPException(status_code=401, detail="Invalid or missing API key")
        if ROLE_RANK[role] < ROLE_RANK[minimum]:
            raise HTTPException(status_code=403, detail=f"Requires {minimum} role")
        _check_rate_limit(
            x_api_key or request.client.host if request.client else "anon"
        )
        request.state.role = role
        return role

    return dependency


def _check_rate_limit(bucket_key: str) -> None:
    settings = get_settings()
    now = time.monotonic()
    bucket = _rate_buckets[bucket_key]
    while bucket and bucket[0] < now - 60:
        bucket.popleft()
    if len(bucket) >= settings.rate_limit_per_minute:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    bucket.append(now)
