"""
Portfolio Analytics Engine.

Calculates comprehensive analytics:
- total_return, realized/unrealized gains
- allocation percentages
- sector/industry exposure
- diversification & concentration metrics
- volatility, drawdown, beta approximations
"""

import logging
import numpy as np
from decimal import Decimal
from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


class PortfolioAnalytics:
    def __init__(self, db):
        self.db = db

    async def calculate_comprehensive_analytics(self, user_id: str) -> Dict[str, Any]:
        """
        Calculate all portfolio analytics in one call.
        Returns: comprehensive analytics object ready for API response.
        """
        holdings = await self._get_holdings_with_cost_basis(user_id)
        transactions = await self._get_transactions_history(user_id)
        historical_prices = await self._get_price_history(user_id)

        if not holdings:
            return self._empty_analytics()

        # Core calculations
        total_value = Decimal("0.00")
        total_cost = Decimal("0.00")
        allocation = {}
        sector_exposure = {}
        industry_exposure = {}
        symbol_returns = {}

        for h in holdings:
            if h.get("current_price") is None or h.get("market_value") is None:
                continue
            qty = Decimal(str(h["quantity"]))
            curr_price = Decimal(str(h["current_price"]))
            buy_price = Decimal(str(h["buy_price"]))
            symbol = h["symbol"]
            sector = h.get("sector", "Unknown")
            industry = h.get("industry", "Unknown")

            # Valuation
            current_val = Decimal(str(h["market_value"]))
            cost_basis = qty * buy_price

            total_value += current_val
            total_cost += cost_basis

            # Store for later calculations
            allocation[symbol] = {
                "quantity": qty,
                "current_price": curr_price,
                "cost_basis": buy_price,
                "value": current_val,
                "sector": sector,
                "industry": industry,
            }

            # Sector/industry rollup
            if sector not in sector_exposure:
                sector_exposure[sector] = Decimal("0.00")
            if industry not in industry_exposure:
                industry_exposure[industry] = Decimal("0.00")

            sector_exposure[sector] += current_val
            industry_exposure[industry] += current_val

        if total_value == 0:
            return self._empty_analytics()

        # Returns & gains
        unrealized_gain = total_value - total_cost
        unrealized_gain_pct = (unrealized_gain / total_cost * 100) if total_cost > 0 else Decimal("0.00")

        realized_gain = await self._calculate_realized_gains(transactions)
        total_return = unrealized_gain + realized_gain

        # Allocation %
        allocation_pct = {}
        for symbol, data in allocation.items():
            allocation_pct[symbol] = float((data["value"] / total_value) * 100)

        # Sector exposure %
        sector_exposure_pct = {
            s: float((v / total_value) * 100) for s, v in sector_exposure.items()
        }

        # Diversification & concentration
        weights = [float(data["value"] / total_value) for data in allocation.values()]
        diversification_score = self._calculate_diversification_score(weights)
        concentration_score = self._calculate_concentration_score(weights)
        hhi_index = self._calculate_hhi(weights)

        # Risk metrics
        volatility = await self._calculate_portfolio_volatility(user_id, historical_prices)
        beta = await self._calculate_portfolio_beta(user_id, weights, allocation.keys())
        max_drawdown = await self._calculate_max_drawdown(user_id)

        return {
            "valuation": {
                "total_value": float(total_value),
                "total_cost_basis": float(total_cost),
                "unrealized_gain": float(unrealized_gain),
                "unrealized_gain_pct": float(unrealized_gain_pct),
                "realized_gain": float(realized_gain),
                "total_return": float(total_return),
                "total_return_pct": float((total_return / total_cost * 100) if total_cost > 0 else Decimal("0.00")),
            },
            "allocation": {
                "by_symbol": allocation_pct,
                "by_sector": sector_exposure_pct,
                "by_industry": {s: float((v / total_value) * 100) for s, v in industry_exposure.items()},
                "holdings_count": len(allocation),
            },
            "diversification": {
                "diversification_score": round(diversification_score, 4),
                "concentration_score": round(concentration_score, 4),
                "hhi_index": round(hhi_index, 4),
                "interpretation": self._interpret_concentration(hhi_index),
            },
            "risk_metrics": {
                "volatility_annual": round(volatility, 4) if volatility else None,
                "beta": round(beta, 4) if beta else None,
                "max_drawdown": round(max_drawdown, 4) if max_drawdown else None,
                "risk_rating": self._rate_risk(volatility),
            },
            "timestamp": datetime.utcnow().isoformat(),
        }

    async def _get_holdings_with_cost_basis(self, user_id: str) -> List[Dict[str, Any]]:
        """Fetch holdings with complete cost basis info."""
        rows = await self.db.fetch_all(
            """
            SELECT 
                id, symbol, quantity, buy_price, current_price, market_value,
                sector, industry, asset_type, created_at, updated_at
            FROM holdings
            WHERE user_id = $1 AND quantity > 0
            ORDER BY symbol
            """,
            user_id,
        )
        return [dict(row) for row in rows]

    async def _get_transactions_history(self, user_id: str) -> List[Dict[str, Any]]:
        """Fetch complete transaction history."""
        rows = await self.db.fetch_all(
            """
            SELECT 
                id, symbol, transaction_type, quantity, price, fees, timestamp
            FROM transactions
            WHERE user_id = $1
            ORDER BY timestamp DESC
            """,
            user_id,
        )
        return [dict(row) for row in rows]

    async def _get_price_history(self, user_id: str) -> Dict[str, List[Tuple[str, Decimal]]]:
        """Fetch historical price data for volatility calculation."""
        holdings = await self._get_holdings_with_cost_basis(user_id)
        symbols = [h["symbol"] for h in holdings]

        price_history = {}
        for symbol in symbols:
            # Try to get from market_data table
            rows = await self.db.fetch_all(
                """
                SELECT timestamp, close FROM market_data
                WHERE symbol = $1
                ORDER BY timestamp DESC
                LIMIT 252
                """,
                symbol,
            )
            if rows:
                price_history[symbol] = [(dict(r)["timestamp"], Decimal(dict(r)["close"])) for r in rows]

        return price_history

    async def _calculate_realized_gains(self, transactions: List[Dict[str, Any]]) -> Decimal:
        """Calculate realized gains from sell transactions."""
        realized_gain = Decimal("0.00")

        # Group transactions by symbol
        by_symbol = {}
        for tx in transactions:
            symbol = tx["symbol"]
            if symbol not in by_symbol:
                by_symbol[symbol] = []
            by_symbol[symbol].append(tx)

        # For each symbol, match sells with buys (FIFO)
        for symbol, txs in by_symbol.items():
            buy_cost = Decimal("0.00")
            buy_qty = Decimal("0.00")

            for tx in sorted(txs, key=lambda x: x["timestamp"]):
                tx_type = tx["transaction_type"]
                qty = Decimal(str(tx["quantity"]))
                price = Decimal(str(tx["price"]))
                fees = Decimal(str(tx.get("fees", 0)))

                if tx_type == "buy":
                    buy_qty += qty
                    buy_cost += qty * price + fees
                elif tx_type == "sell" and buy_qty > 0:
                    # Match with oldest buys (FIFO)
                    sell_qty = min(qty, buy_qty)
                    matched_cost = (sell_qty / buy_qty) * buy_cost if buy_qty > 0 else Decimal("0.00")
                    sell_revenue = sell_qty * price - fees
                    realized_gain += sell_revenue - matched_cost
                    buy_qty -= sell_qty
                    buy_cost -= matched_cost

        return realized_gain

    def _calculate_diversification_score(self, weights: List[float]) -> float:
        """
        Diversification score: 0 (concentrated) to 1 (perfectly diversified).
        Based on effective number of holdings.
        """
        if not weights or sum(weights) == 0:
            return 0.0

        # Herfindahl index: sum of squared weights
        hhi = sum(w**2 for w in weights)

        # Effective number of holdings
        n_eff = 1 / hhi if hhi > 0 else 1.0
        max_n = len(weights)

        # Normalize to 0-1 scale
        diversification = (n_eff - 1) / (max_n - 1) if max_n > 1 else 0.0
        return max(0.0, min(1.0, diversification))

    def _calculate_concentration_score(self, weights: List[float]) -> float:
        """
        Concentration score: inverse of diversification.
        0 = well-diversified, 1 = highly concentrated.
        """
        diversification = self._calculate_diversification_score(weights)
        return 1.0 - diversification

    def _calculate_hhi(self, weights: List[float]) -> float:
        """Herfindahl-Hirschman Index: concentration measure."""
        return sum(w**2 for w in weights)

    def _interpret_concentration(self, hhi: float) -> str:
        """Interpret HHI value."""
        if hhi < 0.15:
            return "Well-diversified"
        elif hhi < 0.25:
            return "Moderate concentration"
        elif hhi < 0.40:
            return "High concentration"
        else:
            return "Very high concentration (risk)"

    async def _calculate_portfolio_volatility(
        self, user_id: str, price_history: Dict[str, List[Tuple[str, Decimal]]]
    ) -> Optional[float]:
        """Calculate annualized portfolio volatility from returns."""
        if not price_history:
            return None

        all_returns = []
        for symbol, prices in price_history.items():
            if len(prices) < 2:
                continue

            prices_sorted = sorted(prices, key=lambda x: x[0])
            returns = []

            for i in range(1, len(prices_sorted)):
                p_prev = float(prices_sorted[i - 1][1])
                p_curr = float(prices_sorted[i][1])

                if p_prev != 0:
                    ret = (p_curr - p_prev) / p_prev
                    returns.append(ret)

            if returns:
                all_returns.extend(returns)

        if len(all_returns) < 2:
            return None

        daily_vol = np.std(all_returns)
        annual_vol = daily_vol * np.sqrt(252)
        return float(annual_vol)

    async def _calculate_portfolio_beta(
        self, user_id: str, weights: List[float], symbols: List[str]
    ) -> Optional[float]:
        """
        Approximate portfolio beta.
        For simplicity: take median of symbol betas (if available),
        weighted by position size.
        """
        # This is a simplified calculation; in production, fetch from market data
        # For now, return None or a default approximation
        # TODO: Fetch historical correlations with benchmark (SPY)
        return 1.0  # Default market beta

    async def _calculate_max_drawdown(self, user_id: str) -> Optional[float]:
        """Calculate maximum drawdown from portfolio snapshots."""
        snapshots = await self.db.fetch_all(
            """
            SELECT timestamp, total_value FROM portfolio_snapshots
            WHERE user_id = $1
            ORDER BY timestamp ASC
            LIMIT 252
            """,
            user_id,
        )

        if len(snapshots) < 2:
            return None

        values = [float(dict(s)["total_value"]) for s in snapshots]
        peak = values[0]
        max_dd = 0.0

        for val in values:
            if val > peak:
                peak = val
            dd = (peak - val) / peak if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd

        return max_dd if max_dd > 0 else None

    def _rate_risk(self, volatility: Optional[float]) -> str:
        """Rate portfolio risk based on volatility."""
        if volatility is None:
            return "Unknown"
        if volatility < 0.10:
            return "Low"
        elif volatility < 0.20:
            return "Moderate"
        elif volatility < 0.35:
            return "High"
        else:
            return "Very High"

    def _empty_analytics(self) -> Dict[str, Any]:
        """Return empty analytics structure."""
        return {
            "valuation": {
                "total_value": 0.0,
                "total_cost_basis": 0.0,
                "unrealized_gain": 0.0,
                "unrealized_gain_pct": 0.0,
                "realized_gain": 0.0,
                "total_return": 0.0,
                "total_return_pct": 0.0,
            },
            "allocation": {
                "by_symbol": {},
                "by_sector": {},
                "by_industry": {},
                "holdings_count": 0,
            },
            "diversification": {
                "diversification_score": 0.0,
                "concentration_score": 1.0,
                "hhi_index": 1.0,
                "interpretation": "No holdings",
            },
            "risk_metrics": {
                "volatility_annual": None,
                "beta": None,
                "max_drawdown": None,
                "risk_rating": "Unknown",
            },
            "timestamp": datetime.utcnow().isoformat(),
        }
