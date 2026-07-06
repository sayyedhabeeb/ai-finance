import numpy as np
from decimal import Decimal
from typing import List, Dict, Any, Optional
from datetime import datetime

class AnalyticsEngine:
    @staticmethod
    def calculate_total_return(total_value: Decimal, total_investment: Decimal) -> Decimal:
        if total_investment == 0:
            return Decimal("0.00")
        return ((total_value - total_investment) / total_investment) * 100

    @staticmethod
    def calculate_diversification_score(holdings: List[Dict[str, Any]]) -> float:
        """
        Calculates a diversification score between 0 and 100.
        Uses Herfindahl-Hirschman Index (HHI) internally.
        """
        if not holdings:
            return 0.0
        
        total_value = sum(float(h.get("market_value") or 0) for h in holdings)
        if total_value == 0:
            return 0.0
        
        weights = [(float(h.get("market_value") or 0) / total_value) for h in holdings]
        hhi = sum(w**2 for w in weights)
        
        # HHI ranges from 1/N to 1. Lower is better (more diversified).
        # Score = (1 - HHI) * 100
        score = (1 - hhi) * 100
        return round(score, 2)

    @staticmethod
    def calculate_concentration_score(holdings: List[Dict[str, Any]]) -> float:
        """Concentration score: weight of top 3 holdings."""
        if not holdings:
            return 0.0
        
        total_value = sum(float(h.get("market_value") or 0) for h in holdings)
        if total_value == 0:
            return 0.0
            
        values = sorted([float(h.get("market_value") or 0) for h in holdings], reverse=True)
        top_3_sum = sum(values[:3])
        
        return round((top_3_sum / total_value) * 100, 2)

    @staticmethod
    def calculate_volatility(returns: List[float]) -> float:
        """Annualized volatility from daily returns."""
        if len(returns) < 2:
            return 0.0
        return float(np.std(returns) * np.sqrt(252) * 100)

    @staticmethod
    def calculate_beta(portfolio_returns: List[float], market_returns: List[float]) -> float:
        """Approximate beta relative to market."""
        if len(portfolio_returns) < 2 or len(portfolio_returns) != len(market_returns):
            return 1.0
        
        covariance = np.cov(portfolio_returns, market_returns)[0][1]
        market_variance = np.var(market_returns)
        
        if market_variance == 0:
            return 1.0
            
        return float(covariance / market_variance)
