from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class Expense(BaseModel):
    id: str | None = None
    user_id: str
    merchant: str
    amount: Decimal
    category: str | None = None
    frequency: str = "one-time"
    due_date: date | None = None
    recurring_flag: bool = False
    status: str = "pending"
    raw_data: dict[str, Any] | None = None


class ExpenseCreate(BaseModel):
    user_id: str
    merchant: str
    amount: Decimal = Field(ge=0)
    category: str | None = None
    frequency: str = "one-time"
    due_date: date | None = None
    recurring_flag: bool = False
    status: str = "pending"
    raw_data: dict[str, Any] | None = None
