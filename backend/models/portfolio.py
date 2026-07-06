from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, Field


class Holding(BaseModel):
    id: Optional[str] = None
    user_id: str
    symbol: str
    asset_type: str = "equity"
    quantity: Decimal
    buy_price: Decimal
    current_price: Optional[Decimal] = None
    market_value: Optional[Decimal] = None
    sector: Optional[str] = None
    industry: Optional[str] = None
    exchange: Optional[str] = None


class HoldingCreate(BaseModel):
    user_id: str
    symbol: str
    asset_type: str = "equity"
    quantity: Decimal = Field(gt=0)
    buy_price: Decimal = Field(gt=0)
    current_price: Optional[Decimal] = Field(default=None, gt=0)
    market_value: Optional[Decimal] = None
    sector: Optional[str] = None
    industry: Optional[str] = None
    exchange: Optional[str] = None


class Transaction(BaseModel):
    id: Optional[str] = None
    user_id: str
    symbol: str
    transaction_type: str
    quantity: Decimal
    price: Decimal
    fees: Decimal = Decimal("0.00")
    timestamp: datetime


class TransactionCreate(BaseModel):
    user_id: str
    symbol: str
    transaction_type: str
    quantity: Decimal = Field(gt=0)
    price: Decimal = Field(gt=0)
    fees: Decimal = Decimal("0.00")
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class PortfolioSummary(BaseModel):
    total_value: Decimal
    unrealized_gain_loss: Decimal
    daily_change: Decimal
    daily_change_pct: Decimal
    holdings_count: int


class PortfolioAllocation(BaseModel):
    sector_exposure: dict[str, Decimal]
    asset_allocation: dict[str, Decimal]


class PortfolioRisk(BaseModel):
    concentration_score: float = 0.0
    diversification_score: float = 0.0
    volatility: float = 0.0
    beta: float = 0.0
    drawdown: float = 0.0
    risk_warnings: list[str] = []
