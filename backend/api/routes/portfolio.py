"""
API Routes - Portfolio endpoints.

CRUD + optimisation + rebalancing for user portfolios.

All endpoints now require a valid session token (see
backend/api/middleware/auth.py::get_current_user). The user_id used for
every database read/write is taken from that verified token, never from
a client-supplied query/path/body value. Where a user_id still appears
in the URL or request body for backward compatibility, it is checked
against the authenticated user and rejected with 403 if it doesn't match
— this stops user A from reading or writing user B's portfolio simply
by changing an id in the request.
"""

import logging
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from backend.services.portfolio_service import PortfolioService
from backend.models.portfolio import HoldingCreate, TransactionCreate, PortfolioSummary as NewPortfolioSummary, PortfolioAllocation as NewPortfolioAllocation, PortfolioRisk as NewPortfolioRisk
from backend.api.middleware.auth import get_current_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/portfolio", tags=["portfolio"])


# ---------------------------------------------------------------------------
# Pydantic Models
# ---------------------------------------------------------------------------

class HoldingDetail(BaseModel):
    symbol: str
    name: Optional[str] = None
    quantity: float
    avg_cost: float
    current_price: Optional[float] = None
    current_value: Optional[float] = None
    unrealised_pnl: Optional[float] = None
    unrealised_pnl_pct: Optional[float] = None
    weight: Optional[float] = None
    sector: Optional[str] = None
    asset_class: Optional[str] = None


class PortfolioSummary(BaseModel):
    portfolio_id: str
    name: str
    currency: str
    total_value: float
    day_change: Optional[float] = None
    day_change_pct: Optional[float] = None
    total_return: Optional[float] = None
    total_return_pct: Optional[float] = None
    holdings_count: int
    last_updated: str


class OptimizationRequest(BaseModel):
    objective: str = Field(
        "max_sharpe",
        description="Optimisation objective: max_sharpe, min_variance, max_return, risk_parity",
    )
    constraints: Optional[Dict[str, Any]] = Field(
        default_factory=dict,
        description="Constraints e.g. max_sector_weight, min_positions",
    )
    benchmark: Optional[str] = Field("SPY", description="Benchmark ticker")
    lookback_days: int = Field(252, ge=30, le=2520)


class OptimizationResult(BaseModel):
    portfolio_id: str
    optimal_weights: Dict[str, float]
    expected_return: float
    expected_volatility: float
    sharpe_ratio: float
    objective_value: float
    rebalance_trades: List[Dict[str, Any]]
    computation_time_ms: float


class RebalanceRequest(BaseModel):
    threshold_pct: float = Field(5.0, ge=0.1, le=50.0, description="Rebalance if drift exceeds this %")
    method: str = Field("proportional", description="proportional | sell_and_buy")


class HoldingUpdate(BaseModel):
    quantity: Optional[float] = Field(default=None, gt=0)
    buy_price: Optional[float] = Field(default=None, gt=0)
    current_price: Optional[float] = Field(default=None, gt=0)
    asset_type: Optional[str] = None
    sector: Optional[str] = None
    industry: Optional[str] = None
    exchange: Optional[str] = None


class RebalanceRecommendation(BaseModel):
    portfolio_id: str
    needs_rebalance: bool
    current_weights: Dict[str, float]
    target_weights: Dict[str, float]
    trades: List[Dict[str, Any]]
    estimated_tax_impact: Optional[float] = None
    total_cost: Optional[float] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _get_portfolio_service(request: Request):
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return PortfolioService(db)


def _verify_ownership(current_user: Dict[str, Any], requested_user_id: str) -> str:
    """
    Ensure the authenticated user is only ever acting on their own data.

    Used for legacy routes that still carry a user_id in the URL path or
    request body. Raises 403 if it doesn't match the verified token's
    user_id; otherwise returns the (now-confirmed-safe) user_id.
    """
    authenticated_user_id = current_user["user_id"]
    if requested_user_id != authenticated_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may only access your own resources.",
        )
    return authenticated_user_id


async def _fetch_portfolio(db, user_id: str) -> Optional[Dict[str, Any]]:
    row = await db.fetch_one(
        """
        SELECT id, name, currency, total_value, created_at, updated_at
        FROM portfolios
        WHERE user_id = $1
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        user_id,
    )
    return dict(row) if row else None


async def _fetch_holdings(db, portfolio_id: str) -> List[Dict[str, Any]]:
    rows = await db.fetch_all(
        """
        SELECT symbol, quantity, buy_price, market_value, created_at
        FROM holdings
        WHERE portfolio_id = $1
        ORDER BY market_value DESC NULLS LAST
        """,
        portfolio_id,
    )
    return [dict(r) for r in rows]


SYMBOL_METADATA: Dict[str, Dict[str, str]] = {
    "AAPL": {"name": "Apple Inc.", "sector": "Technology", "color": "#3b82f6"},
    "MSFT": {"name": "Microsoft Corp.", "sector": "Technology", "color": "#22c55e"},
    "GOOGL": {"name": "Alphabet Inc.", "sector": "Technology", "color": "#8b5cf6"},
    "NVDA": {"name": "NVIDIA Corp.", "sector": "Technology", "color": "#06b6d4"},
    "TSLA": {"name": "Tesla Inc.", "sector": "Consumer Discretionary", "color": "#f59e0b"},
    "BND": {"name": "Vanguard Total Bond Market ETF", "sector": "Fixed Income", "color": "#14b8a6"},
    "VTI": {"name": "Vanguard Total Stock Market ETF", "sector": "Broad Market", "color": "#f97316"},
    "AMD": {"name": "AMD", "sector": "Technology", "color": "#ef4444"},
    "COIN": {"name": "Coinbase Global", "sector": "Financials", "color": "#e11d48"},
    "QQQ": {"name": "Invesco QQQ Trust", "sector": "Technology", "color": "#0ea5e9"},
}


class PortfolioAllocation(BaseModel):
    name: str
    value: float
    percentage: float
    color: Optional[str] = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/holding", summary="Add or update a holding")
async def add_holding(
    holding: HoldingCreate,
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    _verify_ownership(current_user, holding.user_id)
    return await service.add_holding(holding)


@router.put("/holding/{symbol}", summary="Edit an existing holding")
async def update_holding(
    symbol: str,
    body: HoldingUpdate,
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    uid = current_user["user_id"]
    result = await service.update_holding(uid, symbol, body.model_dump(exclude_unset=True))
    if result.get("status") == "not_found":
        raise HTTPException(status_code=404, detail="Holding not found")
    return result


@router.delete("/holding/{symbol}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a holding")
async def delete_holding(
    symbol: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    uid = current_user["user_id"]
    deleted = await service.delete_holding(uid, symbol)
    if not deleted:
        raise HTTPException(status_code=404, detail="Holding not found")
    return None


@router.get("/holdings", summary="Get all holdings for a user")
async def get_all_holdings(
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    uid = current_user["user_id"]
    holdings = await service.get_holdings(uid)
    if not holdings:
        return [] # Return empty list, frontend should handle "No portfolio holdings added yet."
    return holdings


@router.post("/transaction", summary="Record a transaction")
async def add_transaction(
    tx: TransactionCreate,
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    _verify_ownership(current_user, tx.user_id)
    return {"transaction_id": await service.add_transaction(tx)}


@router.get("/summary", response_model=NewPortfolioSummary, summary="Get portfolio summary")
async def get_summary(
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    uid = current_user["user_id"]
    return await service.get_summary(uid)


@router.get("/allocation", response_model=NewPortfolioAllocation, summary="Get portfolio allocation")
async def get_allocation(
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    uid = current_user["user_id"]
    return await service.get_allocation(uid)


@router.get("/risk", response_model=NewPortfolioRisk, summary="Get portfolio risk analytics")
async def get_risk(
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    uid = current_user["user_id"]
    risk_analysis = await service.get_risk_analysis(uid)
    overall_risk = risk_analysis.get("overall_risk_score", 0.0) or 0.0
    risk_metrics = risk_analysis.get("risk_metrics", {}) or {}
    drawdown = risk_analysis.get("downside_risk", {}).get("var_95", 0.0)
    return NewPortfolioRisk(
        concentration_score=overall_risk,
        diversification_score=100.0 - overall_risk,
        volatility=risk_metrics.get("volatility_annual", 0.0) or 0.0,
        beta=risk_metrics.get("beta", 1.0) or 1.0,
        drawdown=drawdown if drawdown is not None else 0.0,
        risk_warnings=risk_analysis.get("warnings", [])
    )


@router.get("/analytics", summary="Get comprehensive portfolio analytics")
async def get_analytics(
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    uid = current_user["user_id"]
    return await service.get_analytics(uid)


@router.get("/snapshots", summary="Get historical portfolio snapshots")
async def get_snapshots(
    current_user: Dict[str, Any] = Depends(get_current_user),
    limit: int = 90,
    service: PortfolioService = Depends(_get_portfolio_service),
):
    uid = current_user["user_id"]
    return await service.get_historical_snapshots(uid, limit)


@router.post("/snapshot", summary="Create a portfolio snapshot")
async def create_snapshot(
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    uid = current_user["user_id"]
    snapshot_id = await service.create_snapshot(uid)
    return {"snapshot_id": snapshot_id, "timestamp": datetime.now(timezone.utc).isoformat()}


# Legacy / specific user endpoints (kept for compatibility but updated to use service)

@router.get(
    "/{user_id}",
    response_model=PortfolioSummary,
    summary="Get user portfolio summary (legacy)",
)
async def get_portfolio_legacy(
    user_id: str,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
) -> PortfolioSummary:
    uid = _verify_ownership(current_user, user_id)
    summary = await service.get_summary(uid)

    # Map NewPortfolioSummary to legacy PortfolioSummary
    return PortfolioSummary(
        portfolio_id="legacy",
        name="Default Portfolio",
        currency="USD",
        total_value=float(summary.total_value),
        day_change=float(summary.daily_change),
        day_change_pct=float(summary.daily_change_pct),
        holdings_count=summary.holdings_count,
        last_updated=datetime.now(timezone.utc).isoformat(),
    )


@router.get(
    "/{user_id}/holdings",
    response_model=List[HoldingDetail],
    summary="Get detailed holdings for a user portfolio (legacy)",
)
async def get_holdings_legacy(
    user_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
) -> List[HoldingDetail]:
    uid = _verify_ownership(current_user, user_id)
    holdings = await service.get_holdings(uid)

    details: List[HoldingDetail] = []
    total_value = sum(Decimal(h["market_value"]) for h in holdings if h.get("market_value") is not None)

    for h in holdings:
        qty = float(h["quantity"])
        buy_price = float(h["buy_price"])
        curr_price = float(h["current_price"]) if h["current_price"] is not None else None
        cv = float(h["market_value"]) if h.get("market_value") is not None else None
        unrealised = cv - (qty * buy_price) if cv is not None else None
        unrealised_pct = (
            unrealised / (qty * buy_price) * 100
            if unrealised is not None and (qty * buy_price) > 0
            else None
        )

        details.append(
            HoldingDetail(
                symbol=h["symbol"],
                quantity=qty,
                avg_cost=buy_price,
                current_value=cv,
                current_price=round(curr_price, 4),
                unrealised_pnl=round(unrealised, 2) if unrealised is not None else None,
                unrealised_pnl_pct=round(unrealised_pct, 2) if unrealised_pct is not None else None,
                weight=round(float(Decimal(str(cv)) / total_value), 4) if cv is not None and total_value > 0 else None,
                sector=h.get("sector"),
                asset_class=h.get("asset_type")
            )
        )

    return details


@router.post(
    "/portfolio/{user_id}/optimize",
    response_model=OptimizationResult,
    summary="Run portfolio optimization",
)
async def optimize_portfolio(
    user_id: str,
    body: OptimizationRequest,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> OptimizationResult:
    uid = _verify_ownership(current_user, user_id)
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    portfolio = await _fetch_portfolio(db, uid)
    if portfolio is None:
        raise HTTPException(status_code=404, detail="No portfolio found for user")

    holdings = await _fetch_holdings(db, portfolio["id"])
    if not holdings:
        raise HTTPException(status_code=400, detail="Portfolio has no holdings to optimize")
    if len(holdings) < 2:
        raise HTTPException(status_code=400, detail="At least two holdings are required for portfolio optimization")

    start = time.perf_counter()

    # ------------------------------------------------------------------
    # Real mean-variance optimisation using scipy
    # ------------------------------------------------------------------
    import numpy as np
    from scipy.optimize import minimize

    symbols = [h["symbol"] for h in holdings]
    n = len(symbols)
    market_rows = await db.fetch_all(
        """
        SELECT symbol, timestamp::date AS trading_day, close
        FROM market_data
        WHERE symbol = ANY($1::text[])
          AND timestamp >= NOW() - ($2::int * INTERVAL '1 day')
        ORDER BY timestamp ASC
        """,
        symbols,
        body.lookback_days,
    )
    prices_by_symbol: Dict[str, Dict[Any, float]] = {symbol: {} for symbol in symbols}
    for row in market_rows:
        prices_by_symbol[row["symbol"]][row["trading_day"]] = float(row["close"])

    common_days = set.intersection(
        *(set(prices_by_symbol[symbol]) for symbol in symbols)
    ) if symbols else set()
    ordered_days = sorted(common_days)
    if len(ordered_days) < 30:
        raise HTTPException(
            status_code=400,
            detail="Insufficient persisted market history for portfolio optimization.",
        )

    price_matrix = np.array(
        [[prices_by_symbol[symbol][day] for symbol in symbols] for day in ordered_days],
        dtype=float,
    )
    returns = np.diff(price_matrix, axis=0) / price_matrix[:-1]
    cov_matrix = np.cov(returns.T)
    mean_returns = returns.mean(axis=0)

    def _neg_sharpe(weights):
        port_ret = np.dot(weights, mean_returns) * 252
        port_vol = np.sqrt(np.dot(weights, np.dot(cov_matrix, weights)) * 252)
        return -port_ret / port_vol if port_vol > 0 else 0.0

    constraints = [{"type": "eq", "fun": lambda w: np.sum(w) - 1.0}]
    bounds = [(0.0, 1.0)] * n
    x0 = np.array([1.0 / n] * n)

    match body.objective:
        case "min_variance":
            def _objective(w):
                return np.dot(w, np.dot(cov_matrix, w)) * 252
        case "max_return":
            def _objective(w):
                return -np.dot(w, mean_returns) * 252
        case "risk_parity":
            def _objective(w):
                port_vol = np.sqrt(np.dot(w, np.dot(cov_matrix, w)) * 252)
                marginal = cov_matrix @ w * 252
                risk_contrib = w * marginal / port_vol
                target = port_vol / n
                return np.sum((risk_contrib - target) ** 2)
        case _:
            _objective = _neg_sharpe

    result = minimize(_objective, x0, method="SLSQP", bounds=bounds, constraints=constraints)
    optimal_weights = result.x
    expected_ret = float(np.dot(optimal_weights, mean_returns) * 252)
    expected_vol = float(np.sqrt(np.dot(optimal_weights, np.dot(cov_matrix, optimal_weights)) * 252))
    sharpe = expected_ret / expected_vol if expected_vol > 0 else 0.0

    # Build rebalance trades
    current_weights = {
        h["symbol"]: float(h.get("market_value", 0) or 0)
        for h in holdings
    }
    total_cv = sum(current_weights.values()) or 1.0
    current_weights = {k: v / total_cv for k, v in current_weights.items()}

    trades = []
    for i, sym in enumerate(symbols):
        diff = optimal_weights[i] - current_weights.get(sym, 0)
        if abs(diff) > 0.005:
            trades.append({
                "symbol": sym,
                "action": "buy" if diff > 0 else "sell",
                "current_weight": round(current_weights.get(sym, 0), 4),
                "target_weight": round(float(optimal_weights[i]), 4),
                "weight_change": round(float(diff), 4),
            })

    comp_ms = (time.perf_counter() - start) * 1000

    return OptimizationResult(
        portfolio_id=str(portfolio["id"]),
        optimal_weights={sym: round(float(w), 6) for sym, w in zip(symbols, optimal_weights)},
        expected_return=round(expected_ret, 6),
        expected_volatility=round(expected_vol, 6),
        sharpe_ratio=round(sharpe, 4),
        objective_value=round(float(result.fun), 6),
        rebalance_trades=trades,
        computation_time_ms=round(comp_ms, 2),
    )


@router.post(
    "/portfolio/{user_id}/rebalance",
    response_model=RebalanceRecommendation,
    summary="Suggest portfolio rebalancing",
)
async def rebalance_portfolio(
    user_id: str,
    body: RebalanceRequest,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> RebalanceRecommendation:
    uid = _verify_ownership(current_user, user_id)
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    portfolio = await _fetch_portfolio(db, uid)
    if portfolio is None:
        raise HTTPException(status_code=404, detail="No portfolio found for user")

    holdings = await _fetch_holdings(db, portfolio["id"])
    if not holdings:
        raise HTTPException(status_code=400, detail="Portfolio has no holdings")

    total_value = sum(float(h.get("market_value", 0) or 0) for h in holdings)

    current_weights: Dict[str, float] = {}
    for h in holdings:
        cv = float(h.get("market_value", 0) or 0)
        current_weights[h["symbol"]] = cv / total_value if total_value > 0 else 0.0

    # Equal-weight target
    n = len(current_weights)
    target_weights = {sym: 1.0 / n for sym in current_weights}

    trades: List[Dict[str, Any]] = []
    needs_rebalance = False
    threshold = body.threshold_pct / 100.0

    for sym, cw in current_weights.items():
        tw = target_weights[sym]
        drift = abs(cw - tw)
        if drift > threshold:
            needs_rebalance = True
            trade_value = (tw - cw) * total_value
            trades.append({
                "symbol": sym,
                "action": "buy" if trade_value > 0 else "sell",
                "current_weight": round(cw, 4),
                "target_weight": round(tw, 4),
                "drift_pct": round(drift * 100, 2),
                "trade_value": round(abs(trade_value), 2),
            })

    return RebalanceRecommendation(
        portfolio_id=str(portfolio["id"]),
        needs_rebalance=needs_rebalance,
        current_weights={k: round(v, 4) for k, v in current_weights.items()},
        target_weights=target_weights,
        trades=trades,
        estimated_tax_impact=None,
        total_cost=None,
    )


class WeeklyReportRequest(BaseModel):
    user_id: str = Field(..., min_length=1)
    report_text: str


@router.post("/upload-report", summary="Upload and parse weekly financial report")
async def upload_weekly_report(
    request: Request,
    body: WeeklyReportRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: PortfolioService = Depends(_get_portfolio_service),
):
    uid = _verify_ownership(current_user, body.user_id)
    weaviate_client = getattr(request.app.state, "weaviate", None)
    try:
        result = await service.parse_and_apply_weekly_report(uid, body.report_text, weaviate_client)
        return result
    except Exception as exc:
        logger.exception("Failed to parse/apply weekly report")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to process report: {str(exc)}"
        )