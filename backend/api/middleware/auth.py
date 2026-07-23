"""Authentication middleware and JWT/session helpers."""

import base64
import hashlib
import hmac
import json
import logging
import time
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.config.settings import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()
JWT_SECRET = settings.jwt_secret_key
JWT_ALGORITHM = settings.jwt_algorithm
API_KEY_HEADER = "X-API-Key"
RATE_LIMIT_REQUESTS = 100
RATE_LIMIT_WINDOW_S = 60
SESSION_TOKEN_TTL_SECONDS = 365 * 24 * 60 * 60  # 1 year

_API_KEYS: dict[str, dict[str, str]] = {
    "dev-key-aifin-001": {"user_id": "usr_dev_001", "role": "admin", "tier": "premium"},
    "dev-key-aifin-002": {"user_id": "usr_dev_002", "role": "user", "tier": "standard"},
}

security_scheme = HTTPBearer(auto_error=False)


def _base64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _base64url_decode(s: str) -> bytes:
    padding = 4 - len(s) % 4
    if padding != 4:
        s += "=" * padding
    return base64.urlsafe_b64decode(s)


def encode_jwt(payload: dict[str, Any], expires_in_seconds: int = SESSION_TOKEN_TTL_SECONDS) -> str:
    now = int(time.time())
    full_payload = {
        **payload,
        "iat": now,
        "exp": now + expires_in_seconds,
    }

    header = {"alg": JWT_ALGORITHM, "typ": "JWT"}
    header_b64 = _base64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _base64url_encode(json.dumps(full_payload, separators=(",", ":")).encode("utf-8"))

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    signature_b64 = _base64url_encode(signature)

    return f"{header_b64}.{payload_b64}.{signature_b64}"


def decode_jwt(token: str) -> dict[str, Any]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Malformed JWT")

        header_b64, payload_b64, signature_b64 = parts
        header = json.loads(_base64url_decode(header_b64))
        if header.get("alg") != JWT_ALGORITHM:
            raise ValueError(f"Unsupported algorithm: {header.get('alg')}")

        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _base64url_decode(signature_b64)

        if not hmac.compare_digest(expected_sig, actual_sig):
            raise ValueError("Invalid signature")

        payload = json.loads(_base64url_decode(payload_b64))
        exp = payload.get("exp")
        if exp is not None and time.time() > exp:
            raise ValueError("Token expired")

        return payload

    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        logger.warning("JWT verification failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired token: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def _check_rate_limit(request: Request, user_id: str) -> None:
    redis = getattr(request.app.state, "redis", None)
    if redis is None:
        return

    key = f"ratelimit:{user_id}"
    now = time.time()
    window_start = now - RATE_LIMIT_WINDOW_S

    pipe = redis.pipeline()
    pipe.zremrangebyscore(key, 0, window_start)
    pipe.zadd(key, {str(now): now})
    pipe.zcard(key)
    pipe.expire(key, RATE_LIMIT_WINDOW_S + 10)
    results = await pipe.execute()

    request_count = results[2]
    if request_count > RATE_LIMIT_REQUESTS:
        logger.warning("Rate limit exceeded for user %s (%d requests)", user_id, request_count)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded: {request_count}/{RATE_LIMIT_REQUESTS} requests in {RATE_LIMIT_WINDOW_S}s",
            headers={"Retry-After": str(RATE_LIMIT_WINDOW_S)},
        )


async def get_current_user(request: Request) -> dict[str, Any]:
    api_key = request.headers.get(API_KEY_HEADER)
    if api_key:
        key_info = _API_KEYS.get(api_key)
        if key_info is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key",
            )
        user_id = key_info["user_id"]
        await _check_rate_limit(request, user_id)
        return {
            "user_id": user_id,
            "role": key_info.get("role", "user"),
            "tier": key_info.get("tier", "standard"),
            "auth_method": "api_key",
        }

    credentials: HTTPAuthorizationCredentials | None = await security_scheme(request)
    if credentials and credentials.scheme.lower() == "bearer":
        payload = decode_jwt(credentials.credentials)
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token missing 'sub' claim",
            )
        await _check_rate_limit(request, user_id)
        return {
            "user_id": user_id,
            "role": payload.get("role", "user"),
            "tier": payload.get("tier", "standard"),
            "email": payload.get("email"),
            "auth_method": "jwt",
        }

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing authentication credentials. Provide Authorization: Bearer <token> or X-API-Key header.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_role(*roles: str) -> Callable:
    async def role_checker(request: Request) -> dict[str, Any]:
        user = await get_current_user(request)
        if user.get("role") not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions. Required: {roles}",
            )
        return user

    return role_checker
