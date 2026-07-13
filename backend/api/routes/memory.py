"""
API Routes - Memory & Context endpoints.

Manages user preferences, conversation context, and session history
using Redis for fast access and PostgreSQL for persistence.

All endpoints now require a valid session token (see
backend/api/middleware/auth.py::get_current_user). Where user_id
appears in the URL path, it's checked against the authenticated user
and rejected with 403 if it doesn't match. The /memory/activity route
no longer accepts user_id as a query parameter at all — it's taken
directly from the verified token.
"""

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from backend.api.middleware.auth import get_current_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["memory"])


# ---------------------------------------------------------------------------
# Pydantic Models
# ---------------------------------------------------------------------------

class UserContext(BaseModel):
    user_id: str
    preferences: Dict[str, Any]
    risk_profile: Optional[str] = None
    investment_horizon: Optional[str] = None
    portfolio_summary: Optional[Dict[str, Any]] = None
    recent_queries: List[Dict[str, str]] = Field(default_factory=list)
    financial_goals: List[Dict[str, Any]] = Field(default_factory=list)


class SetPreferencesRequest(BaseModel):
    preferences: Dict[str, Any] = Field(
        ...,
        description="Key-value preferences. Supports nested dicts.",
        example={
            "risk_tolerance": "moderate",
            "preferred_sectors": ["technology", "healthcare"],
            "communication_style": "concise",
            "currency": "USD",
            "notification_threshold_pct": 5.0,
        },
    )


class SetPreferencesResponse(BaseModel):
    user_id: str
    updated_keys: List[str]
    message: str


class SessionHistoryItem(BaseModel):
    session_id: str
    query_id: str
    query: str
    answer_summary: Optional[str] = None
    agent_type: Optional[str] = None
    created_at: str
    latency_ms: Optional[float] = None


class SessionHistoryResponse(BaseModel):
    user_id: str
    sessions: List[SessionHistoryItem]
    total_count: int
    has_more: bool


class ClearSessionResponse(BaseModel):
    user_id: str
    session_id: str
    deleted_count: int
    message: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_redis(request: Request):
    redis = getattr(request.app.state, "redis", None)
    if redis is None:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    return redis


def _get_db(request: Request):
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return db


def _verify_ownership(current_user: Dict[str, Any], requested_user_id: str) -> str:
    """Ensure the authenticated user only ever accesses their own memory/context."""
    authenticated_user_id = current_user["user_id"]
    if requested_user_id != authenticated_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may only access your own resources.",
        )
    return authenticated_user_id


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get(
    "/memory/{user_id}/context",
    response_model=UserContext,
    summary="Get full user context for personalisation",
)
async def get_user_context(
    user_id: str,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> UserContext:
    uid = _verify_ownership(current_user, user_id)
    redis = _get_redis(request)
    db = _get_db(request)

    cache_key = f"user:{uid}:context"
    cached = await redis.get(cache_key)
    if cached:
        return UserContext(**json.loads(cached))

    prefs_rows = await db.fetch_all(
        "SELECT preference_key, preference_value FROM user_preferences WHERE user_id = $1",
        uid,
    )
    preferences: Dict[str, Any] = {}
    for row in prefs_rows:
        preferences[row["preference_key"]] = row["preference_value"]

    user_row = await db.fetch_one("SELECT risk_profile FROM users WHERE id = $1", uid)
    risk_profile = str(user_row["risk_profile"]) if user_row and user_row["risk_profile"] else None

    goals_rows = await db.fetch_all(
        "SELECT goal_type, target_amount, current_amount, target_date, priority FROM financial_goals WHERE user_id = $1",
        uid,
    )
    financial_goals = [dict(g) for g in goals_rows]

    recent_rows = await db.fetch_all(
        """
        SELECT query_id, agent_type, output, latency_ms, created_at
        FROM agent_executions
        WHERE user_id = $1
        ORDER BY created_at DESC
        LIMIT 10
        """,
        uid,
    )
    recent_queries = []
    for r in recent_rows:
        output = r.get("output")
        summary = ""
        if output:
            if isinstance(output, str):
                try:
                    output = json.loads(output)
                except (json.JSONDecodeError, TypeError):
                    output = {}
            summary = str(output.get("answer", ""))[:120]
        recent_queries.append({
            "query_id": str(r["query_id"]),
            "answer_summary": summary,
            "agent_type": r.get("agent_type"),
            "created_at": r["created_at"].isoformat() if hasattr(r["created_at"], "isoformat") else str(r["created_at"]),
        })

    portfolio = await db.fetch_one(
        "SELECT name, currency, total_value FROM portfolios WHERE user_id = $1 ORDER BY updated_at DESC LIMIT 1",
        uid,
    )
    portfolio_summary = dict(portfolio) if portfolio else None

    context = UserContext(
        user_id=uid,
        preferences=preferences,
        risk_profile=risk_profile,
        financial_goals=financial_goals,
        recent_queries=recent_queries,
        portfolio_summary=portfolio_summary,
    )

    await redis.setex(cache_key, 300, json.dumps(context.model_dump()))

    return context


@router.post(
    "/memory/{user_id}/preferences",
    response_model=SetPreferencesResponse,
    summary="Set or update user preferences",
)
async def set_preferences(
    user_id: str,
    body: SetPreferencesRequest,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> SetPreferencesResponse:
    uid = _verify_ownership(current_user, user_id)
    redis = _get_redis(request)
    db = _get_db(request)

    updated_keys: List[str] = []
    for key, value in body.preferences.items():
        await db.execute(
            """
            INSERT INTO user_preferences (id, user_id, preference_key, preference_value)
            VALUES ($1, $2, $3, $4::jsonb)
            ON CONFLICT (user_id, preference_key) DO UPDATE
                SET preference_value = $4::jsonb
            """,
            str(uuid.uuid4()),
            uid,
            key,
            json.dumps(value),
        )
        updated_keys.append(key)

    await redis.delete(f"user:{uid}:context")

    return SetPreferencesResponse(
        user_id=uid,
        updated_keys=updated_keys,
        message=f"Updated {len(updated_keys)} preference(s)",
    )


@router.get(
    "/memory/{user_id}/history",
    response_model=SessionHistoryResponse,
    summary="Get user session / query history",
)
async def get_session_history(
    user_id: str,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
    limit: int = 20,
    offset: int = 0,
) -> SessionHistoryResponse:
    uid = _verify_ownership(current_user, user_id)
    db = _get_db(request)

    rows = await db.fetch_all(
        """
        SELECT query_id, agent_type, input_data, output, latency_ms, created_at
        FROM agent_executions
        WHERE user_id = $1
        ORDER BY created_at DESC
        LIMIT $2 OFFSET $3
        """,
        uid,
        limit,
        offset,
    )

    total_row = await db.fetch_one(
        "SELECT COUNT(*) as cnt FROM agent_executions WHERE user_id = $1",
        uid,
    )
    total_count = int(total_row["cnt"]) if total_row else 0

    items: List[SessionHistoryItem] = []
    for r in rows:
        input_data = r.get("input_data")
        query_text = ""
        answer_summary = ""
        if input_data:
            if isinstance(input_data, str):
                try:
                    input_data = json.loads(input_data)
                except (json.JSONDecodeError, TypeError):
                    input_data = {}
            query_text = str(input_data.get("query", ""))[:500]

        output = r.get("output")
        if output:
            if isinstance(output, str):
                try:
                    output = json.loads(output)
                except (json.JSONDecodeError, TypeError):
                    output = {}
            answer_summary = str(output.get("answer", ""))[:200]

        items.append(
            SessionHistoryItem(
                session_id=str(r["query_id"]),
                query_id=str(r["query_id"]),
                query=query_text,
                answer_summary=answer_summary or None,
                agent_type=r.get("agent_type"),
                created_at=r["created_at"].isoformat() if hasattr(r["created_at"], "isoformat") else str(r["created_at"]),
                latency_ms=float(r["latency_ms"]) if r.get("latency_ms") is not None else None,
            )
        )

    return SessionHistoryResponse(
        user_id=uid,
        sessions=items,
        total_count=total_count,
        has_more=(offset + limit) < total_count,
    )


@router.delete(
    "/memory/{user_id}/session/{session_id}",
    response_model=ClearSessionResponse,
    summary="Delete a session's query history",
    status_code=status.HTTP_200_OK,
)
async def clear_session(
    user_id: str,
    session_id: str,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> ClearSessionResponse:
    uid = _verify_ownership(current_user, user_id)
    db = _get_db(request)
    redis = _get_redis(request)

    result = await db.execute(
        "DELETE FROM agent_executions WHERE user_id = $1 AND query_id = $2",
        uid,
        session_id,
    )

    await redis.delete(f"user:{uid}:context")

    return ClearSessionResponse(
        user_id=uid,
        session_id=session_id,
        deleted_count=int(result or 0),
        message="Session cleared successfully",
    )


@router.get(
    "/memory/activity",
    summary="Get recent AI activity for the current session user",
)
async def get_recent_activity(
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
    limit: int = 10,
) -> SessionHistoryResponse:
    """
    Returns the most recent AI query history for the authenticated user.
    Powers the dashboard activity feed.
    """
    uid = current_user["user_id"]
    db = _get_db(request)

    rows = await db.fetch_all(
        """
        SELECT query_id, agent_type, input_data, output, latency_ms, created_at
        FROM agent_executions
        WHERE user_id = $1
        ORDER BY created_at DESC
        LIMIT $2
        """,
        uid,
        limit,
    )

    items: List[SessionHistoryItem] = []
    for r in rows:
        input_data = r.get("input_data") or {}
        if isinstance(input_data, str):
            try:
                input_data = json.loads(input_data)
            except (json.JSONDecodeError, TypeError):
                input_data = {}
        query_text = str(input_data.get("query", ""))[:300]

        output = r.get("output") or {}
        if isinstance(output, str):
            try:
                output = json.loads(output)
            except (json.JSONDecodeError, TypeError):
                output = {}
        answer_summary = str(output.get("answer", ""))[:200] or None

        items.append(
            SessionHistoryItem(
                session_id=str(r["query_id"]),
                query_id=str(r["query_id"]),
                query=query_text,
                answer_summary=answer_summary,
                agent_type=r.get("agent_type"),
                created_at=(
                    r["created_at"].isoformat()
                    if hasattr(r["created_at"], "isoformat")
                    else str(r["created_at"])
                ),
                latency_ms=float(r["latency_ms"]) if r.get("latency_ms") is not None else None,
            )
        )

    return SessionHistoryResponse(
        user_id=uid,
        sessions=items,
        total_count=len(items),
        has_more=False,
    )