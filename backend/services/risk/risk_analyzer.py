"""
Risk Analysis Service.

Professional-grade risk assessment:
- single-stock concentration risk
- sector overexposure detection
- volatility analysis
- downside risk (Value-at-Risk, Conditional Value-at-Risk)
- correlation risk
- cash reserve weakness
"""

import logging
import numpy as np
from decimal import Decimal
from typing import Dict, List, Any, Optional
from datetime import datetime

logger = logging.getLogger(__name__)


class RiskAnalyzer:
    def __init__(self, db):
        self.db = db

    async def analyze_portfolio_risk(self, user_id: str) -> Dict[str, Any]:
        """
        Comprehensive risk analysis.
        Returns: risk assessment with warnings and recommendations.
        """
        holdings = await self._get_holdings(user_id)
        if not holdings:
            return self._empty_risk_analysis()

        total_value = sum(h["market_value"] for h in holdings)
        if total_value == 0:
            return self._empty_risk_analysis()

        # Single stock concentration
        single_stock_risk = self._analyze_single_stock_concentration(holdings, total_value)

        # Sector overexposure
        sector_risk = self._analyze_sector_exposure(holdings, total_value)

        # Industry concentration
        industry_risk = self._analyze_industry_exposure(holdings, total_value)

        # Volatility concentration
        volatility_risk = await self._analyze_volatility_concentration(holdings)

        # Downside risk
        downside_risk = await self._calculate_downside_risk(user_id)

        # Cash position (weakness if < 5%)
        cash_risk = self._analyze_cash_position(total_value)

        # Correlation risk
        correlation_risk = await self._analyze_correlation_risk(holdings)

        # Generate warnings
        warnings = self._generate_risk_warnings(
            single_stock_risk,
            sector_risk,
            industry_risk,
            volatility_risk,
            downside_risk,
            cash_risk,
            correlation_risk,
        )

        # Calculate overall risk score (0-100)
        overall_score = self._calculate_overall_risk_score(
            single_stock_risk,
            sector_risk,
            industry_risk,
            volatility_risk,
            downside_risk,
            cash_risk,
        )

        return {
            "single_stock_risk": single_stock_risk,
            "sector_risk": sector_risk,
            "industry_risk": industry_risk,
            "volatility_risk": volatility_risk,
            "downside_risk": downside_risk,
            "cash_position": cash_risk,
            "correlation_risk": correlation_risk,
            "overall_risk_score": overall_score,
            "risk_level": self._score_to_level(overall_score),
            "warnings": warnings,
            "timestamp": datetime.utcnow().isoformat(),
        }

    async def _get_holdings(self, user_id: str) -> List[Dict[str, Any]]:
        """Fetch holdings for risk analysis."""
        rows = await self.db.fetch_all(
            """
            SELECT 
                id, symbol, quantity, buy_price, current_price, market_value,
                sector, industry, asset_type
            FROM holdings
            WHERE user_id = $1 AND quantity > 0 AND market_value IS NOT NULL
            ORDER BY market_value DESC
            """,
            user_id,
        )
        return [dict(r) for r in rows]

    def _analyze_single_stock_concentration(
        self, holdings: List[Dict[str, Any]], total_value: float
    ) -> Dict[str, Any]:
        """Analyze single-stock concentration risk."""
        weights = [h["market_value"] / total_value * 100 for h in holdings]
        max_weight = max(weights) if weights else 0

        top_3_weight = sum(sorted(weights, reverse=True)[:3])

        risk_level = "low"
        concentration_risk = 0.0

        if max_weight > 30:
            risk_level = "critical"
            concentration_risk = 100.0
        elif max_weight > 20:
            risk_level = "high"
            concentration_risk = 75.0
        elif max_weight > 15:
            risk_level = "moderate"
            concentration_risk = 50.0
        elif max_weight > 10:
            risk_level = "low"
            concentration_risk = 25.0

        largest_holding = holdings[0] if holdings else None

        return {
            "largest_holding": largest_holding["symbol"] if largest_holding else None,
            "largest_weight_pct": max_weight,
            "top_3_weight_pct": top_3_weight,
            "risk_level": risk_level,
            "concentration_risk_score": concentration_risk,
            "recommendation": self._single_stock_recommendation(max_weight, largest_holding["symbol"] if largest_holding else None),
        }

    def _analyze_sector_exposure(
        self, holdings: List[Dict[str, Any]], total_value: float
    ) -> Dict[str, Any]:
        """Analyze sector-level concentration risk."""
        sector_totals = {}
        for h in holdings:
            sector = h.get("sector", "Unknown")
            val = h["market_value"]
            if sector not in sector_totals:
                sector_totals[sector] = Decimal("0.00")
            sector_totals[sector] += Decimal(str(val))

        sector_weights = {s: float(v / Decimal(str(total_value)) * 100) for s, v in sector_totals.items()}
        max_sector_weight = max(sector_weights.values()) if sector_weights else 0

        risk_level = "low"
        risk_score = 0.0

        if max_sector_weight > 40:
            risk_level = "critical"
            risk_score = 100.0
        elif max_sector_weight > 30:
            risk_level = "high"
            risk_score = 75.0
        elif max_sector_weight > 20:
            risk_level = "moderate"
            risk_score = 50.0

        # Find most concentrated sector
        most_concentrated = max(sector_weights.items(), key=lambda x: x[1])[0] if sector_weights else None

        return {
            "sector_exposure": sector_weights,
            "largest_sector": most_concentrated,
            "largest_sector_weight_pct": max_sector_weight,
            "risk_level": risk_level,
            "concentration_risk_score": risk_score,
            "recommendation": self._sector_recommendation(max_sector_weight, most_concentrated),
        }

    def _analyze_industry_exposure(
        self, holdings: List[Dict[str, Any]], total_value: float
    ) -> Dict[str, Any]:
        """Analyze industry-level concentration."""
        industry_totals = {}
        for h in holdings:
            industry = h.get("industry", "Unknown")
            val = h["market_value"]
            if industry not in industry_totals:
                industry_totals[industry] = Decimal("0.00")
            industry_totals[industry] += Decimal(str(val))

        industry_weights = {i: float(v / Decimal(str(total_value)) * 100) for i, v in industry_totals.items()}

        return {
            "industry_exposure": industry_weights,
            "number_of_industries": len(industry_weights),
            "concentration_score": float(sum(w**2 for w in industry_weights.values())),
        }

    async def _analyze_volatility_concentration(
        self, holdings: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Check if portfolio is concentrated in volatile stocks."""
        # Simplified: flag if multiple high-volatility stocks dominate
        # In production, fetch historical volatility for each stock
        high_vol_symbols = []
        moderate_vol_symbols = []

        for h in holdings:
            symbol = h["symbol"]
            # Placeholder: in real implementation, fetch from market_data
            # For now, assume certain sectors are high-volatility
            sector = h.get("sector", "").lower()
            if sector in ["technology", "energy", "consumer_discretionary"]:
                high_vol_symbols.append(symbol)
            else:
                moderate_vol_symbols.append(symbol)

        risk_score = 0.0
        if len(high_vol_symbols) > len(holdings) * 0.6:
            risk_score = 75.0
        elif len(high_vol_symbols) > len(holdings) * 0.4:
            risk_score = 50.0
        else:
            risk_score = 25.0

        return {
            "high_volatility_holdings": high_vol_symbols,
            "moderate_volatility_holdings": moderate_vol_symbols,
            "concentration_score": risk_score,
            "recommendation": f"Portfolio has {len(high_vol_symbols)} high-volatility positions. Consider balancing with stable assets.",
        }

    async def _calculate_downside_risk(self, user_id: str) -> Dict[str, Any]:
        """Calculate Value-at-Risk and Conditional VaR."""
        snapshots = await self.db.fetch_all(
            """
            SELECT timestamp, total_value FROM portfolio_snapshots
            WHERE user_id = $1
            ORDER BY timestamp ASC
            LIMIT 252
            """,
            user_id,
        )

        if len(snapshots) < 30:
            return {
                "var_95": None,
                "cvar_95": None,
                "risk_score": 0.0,
                "recommendation": "Insufficient historical data for downside risk calculation.",
            }

        values = np.array([float(dict(s)["total_value"]) for s in snapshots])
        returns = np.diff(values) / values[:-1]

        # Value-at-Risk (95% confidence)
        var_95 = np.percentile(returns, 5)

        # Conditional Value-at-Risk (average of 5% worst returns)
        tail_returns = returns[returns <= var_95]
        cvar_95 = np.mean(tail_returns) if len(tail_returns) > 0 else var_95

        risk_score = min(100.0, abs(var_95 * 100))

        return {
            "var_95": float(var_95 * 100),
            "cvar_95": float(cvar_95 * 100),
            "risk_score": risk_score,
            "interpretation": f"In 95% of cases, daily loss won't exceed {abs(var_95 * 100):.2f}%",
        }

    def _analyze_cash_position(self, total_value: float) -> Dict[str, Any]:
        """Analyze whether cash reserve is sufficient."""
        # Assume we should have some cash (typically tracked separately)
        # For now, flag if all wealth is in stocks
        return {
            "cash_percentage": 0.0,  # Would need to fetch from separate accounts
            "recommendation": "Maintain 5-10% cash reserve for opportunities and emergencies.",
            "risk_score": 50.0,  # Moderate due to 0% cash
        }

    async def _analyze_correlation_risk(self, holdings: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Analyze correlation risk between positions."""
        # Simplified: check if many holdings are in same sector
        sectors = [h.get("sector", "Unknown") for h in holdings]
        sector_counts = {}
        for s in sectors:
            sector_counts[s] = sector_counts.get(s, 0) + 1

        max_sector_count = max(sector_counts.values()) if sector_counts else 0
        correlation_risk = float(max_sector_count) / len(holdings) * 100 if holdings else 0.0

        return {
            "sector_concentration": sector_counts,
            "correlation_risk_score": correlation_risk,
            "recommendation": "High sector correlation increases systematic risk. Diversify across uncorrelated assets.",
        }

    def _generate_risk_warnings(
        self,
        single_stock: Dict,
        sector: Dict,
        industry: Dict,
        volatility: Dict,
        downside: Dict,
        cash: Dict,
        correlation: Dict,
    ) -> List[str]:
        """Generate professional risk warnings."""
        warnings = []

        if single_stock["risk_level"] == "critical":
            warnings.append(
                f"⚠️ CRITICAL: {single_stock['largest_holding']} concentration at "
                f"{single_stock['largest_weight_pct']:.1f}% exceeds 30% safety threshold. "
                f"Consider gradual position reduction."
            )
        elif single_stock["risk_level"] == "high":
            warnings.append(
                f"⚠️ HIGH: {single_stock['largest_holding']} represents "
                f"{single_stock['largest_weight_pct']:.1f}% of portfolio. Consider trimming."
            )

        if sector["risk_level"] == "critical":
            warnings.append(
                f"⚠️ CRITICAL: {sector['largest_sector']} sector overexposure at "
                f"{sector['largest_sector_weight_pct']:.1f}%. Diversification recommended."
            )
        elif sector["risk_level"] == "high":
            warnings.append(
                f"⚠️ HIGH: {sector['largest_sector']} sector concentration at "
                f"{sector['largest_sector_weight_pct']:.1f}%."
            )

        if volatility["concentration_score"] >= 75:
            warnings.append(
                f"⚠️ HIGH VOLATILITY: Portfolio contains {len(volatility['high_volatility_holdings'])} "
                f"high-volatility positions. Balance with defensive assets."
            )

        if cash["cash_percentage"] == 0:
            warnings.append("⚠️ NO CASH RESERVE: Keep 5-10% in cash for opportunities and emergencies.")

        return warnings

    def _calculate_overall_risk_score(
        self,
        single_stock: Dict,
        sector: Dict,
        industry: Dict,
        volatility: Dict,
        downside: Dict,
        cash: Dict,
    ) -> float:
        """Calculate overall portfolio risk score (0-100)."""
        scores = [
            single_stock["concentration_risk_score"],
            sector["concentration_risk_score"],
            volatility["concentration_score"],
            downside.get("risk_score", 0.0),
            cash.get("risk_score", 0.0),
        ]

        # Weighted average
        weights = [0.30, 0.25, 0.20, 0.15, 0.10]
        overall = sum(s * w for s, w in zip(scores, weights))
        return round(overall, 2)

    def _score_to_level(self, score: float) -> str:
        """Convert risk score to level."""
        if score < 20:
            return "Very Low"
        elif score < 40:
            return "Low"
        elif score < 60:
            return "Moderate"
        elif score < 80:
            return "High"
        else:
            return "Very High"

    def _single_stock_recommendation(self, weight_pct: float, symbol: str) -> str:
        """Generate single-stock recommendation."""
        if weight_pct > 30:
            return f"Reduce {symbol} exposure below 20% through gradual selling or rebalancing."
        elif weight_pct > 20:
            return f"Consider reducing {symbol} to improve diversification."
        elif weight_pct > 15:
            return f"{symbol} is well-sized. Monitor for further growth."
        else:
            return f"{symbol} position is appropriately sized."

    def _sector_recommendation(self, weight_pct: float, sector: str) -> str:
        """Generate sector recommendation."""
        if weight_pct > 40:
            return f"Reduce {sector} exposure below 30% to improve diversification."
        elif weight_pct > 30:
            return f"Gradually increase diversification away from {sector}."
        elif weight_pct > 20:
            return f"{sector} exposure is balanced. Continue monitoring."
        else:
            return f"Good {sector} diversification."

    def _empty_risk_analysis(self) -> Dict[str, Any]:
        """Return empty risk analysis."""
        return {
            "single_stock_risk": {"risk_level": "unknown"},
            "sector_risk": {"risk_level": "unknown"},
            "industry_risk": {"concentration_score": 0.0},
            "volatility_risk": {"concentration_score": 0.0},
            "downside_risk": {"var_95": None},
            "cash_position": {"cash_percentage": 0.0},
            "correlation_risk": {"correlation_risk_score": 0.0},
            "overall_risk_score": 0.0,
            "risk_level": "Unknown",
            "warnings": ["No holdings to analyze."],
            "timestamp": datetime.utcnow().isoformat(),
        }
