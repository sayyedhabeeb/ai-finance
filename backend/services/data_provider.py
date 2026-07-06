"""Data Provider - delivers standardized financial data from persisted stores."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

import structlog

logger = structlog.get_logger(__name__)

class DataProvider:
    """Service to provide financial data for agents to perform analysis."""

    @staticmethod
    async def get_portfolio_data(db, user_id: str) -> Dict[str, Any]:
        """Return real portfolio holdings and metrics from PostgreSQL."""
        rows = await db.fetch_all(
            """
            SELECT symbol, quantity AS units, buy_price AS avg_price,
                   current_price, market_value, asset_type, sector
            FROM holdings
            WHERE user_id = $1
            """,
            user_id
        )
        
        if not rows:
            return {
                "total_value": 0.0,
                "currency": "INR",
                "holdings": [],
                "last_updated": datetime.now().isoformat(),
                "message": "No portfolio holdings added yet."
            }

        holdings = []
        total_value = 0.0
        
        for row in rows:
            h = dict(row)
            curr_price = float(h["current_price"]) if h.get("current_price") is not None else None
            value = float(h["market_value"]) if h.get("market_value") is not None else None
            if value is not None:
                total_value += value
            h["value"] = value
            h["current_price"] = curr_price
            h["valuation_status"] = "current" if value is not None and curr_price is not None else "unavailable"
            holdings.append(h)
            
        # Calculate weights
        if total_value > 0:
            for h in holdings:
                h["weight"] = (h["value"] / total_value) if h["value"] is not None else None
        
        return {
            "total_value": total_value,
            "currency": "INR",
            "holdings": holdings,
            "last_updated": datetime.now().isoformat(),
        }

    @staticmethod
    def get_market_returns(symbols: List[str], days: int = 252) -> Dict[str, List[float]]:
        """Return persisted market return series for the requested symbols."""
        from backend.services.ml_model_store import get_returns_data

        return get_returns_data(symbols, limit=days)

    @staticmethod
    def get_sector_data() -> Dict[str, Dict[str, float]]:
        """Return sector metrics only when backed by a real ingestion source."""
        logger.info("sector_data.empty_state no persisted sector feed configured")
        return {}

    @staticmethod
    def get_tax_context(user_id: str) -> Dict[str, Any]:
        """Return tax-related data for the user when available."""
        logger.info("tax_context.empty_state user_id=%s", user_id)
        return {
            "status": "empty",
            "message": "No tax profile has been added for this user yet.",
        }
