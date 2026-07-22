"""
API Routes - Session issuance.

Implements the "signed anonymous session" auth model: the first time a
browser connects, it calls POST /api/v1/session with no credentials and
receives a signed JWT identifying it as a new anonymous user. On every
later visit, it sends its existing token in the Authorization header;
if that token is still valid, this endpoint just confirms the same
user_id rather than minting a new one.

This does NOT require a signup/login screen, an email, or a password —
it simply replaces "trust whatever user_id the client sends" with
"trust only a user_id we ourselves signed."
"""

import logging
import uuid

from fastapi import APIRouter, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel

from backend.api.middleware.auth import (
    SESSION_TOKEN_TTL_SECONDS,
    decode_jwt,
    encode_jwt,
    security_scheme,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["session"])


class SessionResponse(BaseModel):
    user_id: str
    token: str
    expires_in: int
    is_new: bool


@router.post(
    "/session",
    response_model=SessionResponse,
    status_code=status.HTTP_200_OK,
    summary="Issue or confirm a signed anonymous session",
)
async def create_session(request: Request) -> SessionResponse:
    """
    If the request already carries a valid Bearer token, return the same
    user_id (so refreshing the page doesn't silently create a new
    identity and orphan the user's existing data). Otherwise, mint a
    brand new anonymous user_id and sign it.
    """
    credentials: HTTPAuthorizationCredentials | None = await security_scheme(request)

    if credentials and credentials.scheme.lower() == "bearer":
        try:
            payload = decode_jwt(credentials.credentials)
            existing_user_id = payload.get("sub")
            if existing_user_id:
                new_token = encode_jwt({"sub": existing_user_id, "role": "user", "tier": "standard"})
                return SessionResponse(
                    user_id=existing_user_id,
                    token=new_token,
                    expires_in=SESSION_TOKEN_TTL_SECONDS,
                    is_new=False,
                )
        except Exception:
            logger.info("Existing session token invalid/expired; issuing a new session")

    new_user_id = f"usr_{uuid.uuid4().hex}"
    token = encode_jwt({"sub": new_user_id, "role": "user", "tier": "standard"})
    logger.info("Issued new anonymous session user_id=%s", new_user_id)

    return SessionResponse(
        user_id=new_user_id,
        token=token,
        expires_in=SESSION_TOKEN_TTL_SECONDS,
        is_new=True,
    )
