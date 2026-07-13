"""
Financial goals API routes backed by PostgreSQL.

All endpoints now require a valid session token (see
backend/api/middleware/auth.py::get_current_user). The user_id used for
every database read/write is taken from that verified token, never from
a client-supplied query/body value. The POST /goals/ body still carries
a user_id field for backward compatibility, but it's checked against the
authenticated user and rejected with 403 if it doesn't match.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from backend.api.middleware.auth import get_current_user

router = APIRouter(prefix="/api/v1/goals", tags=["goals"])


class GoalIn(BaseModel):
    user_id: str = Field(..., min_length=1)
    goal_type: str = Field(default="custom")
    title: Optional[str] = None
    description: Optional[str] = None
    target_amount: Decimal = Field(gt=0)
    current_amount: Decimal = Field(default=Decimal("0.00"), ge=0)
    monthly_contribution: Decimal = Field(default=Decimal("0.00"), ge=0)
    target_date: Optional[date] = None
    priority: int = Field(default=5, ge=1, le=10)
    status: str = Field(default="on_track")


class GoalPatch(BaseModel):
    goal_type: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    target_amount: Optional[Decimal] = Field(default=None, gt=0)
    current_amount: Optional[Decimal] = Field(default=None, ge=0)
    monthly_contribution: Optional[Decimal] = Field(default=None, ge=0)
    target_date: Optional[date] = None
    priority: Optional[int] = Field(default=None, ge=1, le=10)
    status: Optional[str] = None


async def _get_db(request: Request):
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return db


def _verify_ownership(current_user: Dict[str, Any], requested_user_id: str) -> str:
    """Ensure the authenticated user only ever acts on their own data."""
    authenticated_user_id = current_user["user_id"]
    if requested_user_id != authenticated_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may only access your own resources.",
        )
    return authenticated_user_id


async def _ensure_user_exists(db, user_id: str) -> None:
    await db.execute(
        """
        INSERT INTO users (id, email, name, risk_profile)
        VALUES ($1, $2, $3, 'moderate')
        ON CONFLICT (id) DO NOTHING
        """,
        user_id,
        f"{user_id}@local.aifinbrain",
        "Local User",
    )


def _serialize_goal(row) -> Dict[str, Any]:
    goal = dict(row)
    for key in ("target_amount", "current_amount", "monthly_contribution"):
        goal[key] = float(goal.get(key) or 0)
    if goal.get("target_date"):
        goal["target_date"] = goal["target_date"].isoformat()
    goal["title"] = goal.get("title") or str(goal.get("goal_type", "custom")).replace("_", " ").title()
    goal["description"] = goal.get("description") or ""
    goal["status"] = goal.get("status") or "on_track"
    return goal


@router.get("/", response_model=List[Dict[str, Any]])
async def list_goals(
    current_user: Dict[str, Any] = Depends(get_current_user),
    db=Depends(_get_db),
):
    rows = await db.fetch_all(
        """
        SELECT id, user_id, goal_type, title, description, target_amount,
               current_amount, monthly_contribution, target_date, priority,
               status, created_at, updated_at
        FROM financial_goals
        WHERE user_id = $1
        ORDER BY priority DESC, target_date NULLS LAST, created_at DESC
        """,
        current_user["user_id"],
    )
    return [_serialize_goal(row) for row in rows]


@router.post("/", response_model=Dict[str, Any], status_code=status.HTTP_201_CREATED)
async def create_goal(
    goal: GoalIn,
    current_user: Dict[str, Any] = Depends(get_current_user),
    db=Depends(_get_db),
):
    _verify_ownership(current_user, goal.user_id)
    await _ensure_user_exists(db, goal.user_id)
    goal_id = uuid.uuid4()
    await db.execute(
        """
        INSERT INTO financial_goals (
            id, user_id, goal_type, title, description, target_amount,
            current_amount, monthly_contribution, target_date, priority, status,
            created_at, updated_at
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, NOW(), NOW())
        """,
        goal_id,
        goal.user_id,
        goal.goal_type,
        goal.title,
        goal.description,
        goal.target_amount,
        goal.current_amount,
        goal.monthly_contribution,
        goal.target_date,
        goal.priority,
        goal.status,
    )
    row = await db.fetch_one(
        """
        SELECT id, user_id, goal_type, title, description, target_amount,
               current_amount, monthly_contribution, target_date, priority,
               status, created_at, updated_at
        FROM financial_goals WHERE id = $1
        """,
        goal_id,
    )
    return _serialize_goal(row)


@router.put("/{goal_id}", response_model=Dict[str, Any])
async def update_goal(
    goal_id: uuid.UUID,
    patch: GoalPatch,
    current_user: Dict[str, Any] = Depends(get_current_user),
    db=Depends(_get_db),
):
    uid = current_user["user_id"]
    existing = await db.fetch_one(
        "SELECT id FROM financial_goals WHERE id = $1 AND user_id = $2",
        goal_id,
        uid,
    )
    if not existing:
        raise HTTPException(status_code=404, detail="Goal not found")

    updates = patch.model_dump(exclude_unset=True)
    if updates:
        allowed = [
            "goal_type",
            "title",
            "description",
            "target_amount",
            "current_amount",
            "monthly_contribution",
            "target_date",
            "priority",
            "status",
        ]
        assignments = []
        values = []
        for idx, column in enumerate(allowed, start=1):
            if column in updates:
                assignments.append(f"{column} = ${len(values) + 1}")
                values.append(updates[column])

        values.extend([goal_id, uid])
        await db.execute(
            f"""
            UPDATE financial_goals
            SET {', '.join(assignments)}, updated_at = NOW()
            WHERE id = ${len(values) - 1} AND user_id = ${len(values)}
            """,
            *values,
        )

    row = await db.fetch_one(
        """
        SELECT id, user_id, goal_type, title, description, target_amount,
               current_amount, monthly_contribution, target_date, priority,
               status, created_at, updated_at
        FROM financial_goals WHERE id = $1 AND user_id = $2
        """,
        goal_id,
        uid,
    )
    return _serialize_goal(row)


@router.delete("/{goal_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_goal(
    goal_id: uuid.UUID,
    current_user: Dict[str, Any] = Depends(get_current_user),
    db=Depends(_get_db),
):
    uid = current_user["user_id"]
    result = await db.execute(
        "DELETE FROM financial_goals WHERE id = $1 AND user_id = $2",
        goal_id,
        uid,
    )
    if result == "DELETE 0":
        raise HTTPException(status_code=404, detail="Goal not found")
    return None