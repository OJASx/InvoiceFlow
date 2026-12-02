"""Authentication and authorization.

Flow:
  1. The frontend logs in with Supabase Auth and receives a JWT (access token).
  2. It sends `Authorization: Bearer <jwt>` on every API call.
  3. We verify the signature, expiry and audience here, then look up the
     user's role in `profiles`. The role in the DB is the source of truth;
     nothing the client says about its own role is trusted.
"""
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import get_settings
from .db import pool

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class User:
    id: UUID
    email: str
    full_name: str
    role: str  # clerk | approver | admin


@lru_cache
def _jwks_client() -> jwt.PyJWKClient:
    url = f"{get_settings().supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


def decode_supabase_jwt(token: str) -> dict:
    s = get_settings()
    opts = {"require": ["exp", "sub", "aud"]}
    try:
        if s.supabase_jwt_secret:  # legacy symmetric projects
            return jwt.decode(token, s.supabase_jwt_secret, algorithms=["HS256"],
                              audience="authenticated", options=opts)
        key = _jwks_client().get_signing_key_from_jwt(token).key
        return jwt.decode(token, key, algorithms=["ES256", "RS256"],
                          audience="authenticated", options=opts)
    except jwt.PyJWTError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired session") from e


async def load_user(user_id: str) -> User:
    row = await pool().fetchrow(
        "select id, email, full_name, role from profiles where id = $1", UUID(user_id))
    if row is None:
        # Valid Supabase account but not provisioned in this app.
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account is not provisioned for InvoiceFlow")
    return User(**dict(row))


async def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> User:
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    claims = decode_supabase_jwt(creds.credentials)
    return await load_user(claims["sub"])


def require_role(*roles: str):
    """Dependency factory: `Depends(require_role('approver', 'admin'))`."""
    async def _check(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                f"This action requires role: {' or '.join(roles)}")
        return user
    return _check
