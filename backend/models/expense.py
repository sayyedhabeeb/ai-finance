from datetime import date
from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel, Field


class Expense(BaseModel):
    id: Optional[str] = None
    user_id: str
    merchant: str
    amount: Decimal
    category: Optional[str] = None
    frequency: str = "one-time"
    due_date: Optional[date] = None
    recurring_flag: bool = False
    status: str = "pending"
    raw_data: Optional[dict[str, Any]] = None


class ExpenseCreate(BaseModel):
    user_id: str
    merchant: str
    amount: Decimal = Field(ge=0)
    category: Optional[str] = None
    frequency: str = "one-time"
    due_date: Optional[date] = None
    recurring_flag: bool = False
    status: str = "pending"
    raw_data: Optional[dict[str, Any]] = None
