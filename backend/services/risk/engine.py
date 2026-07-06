from typing import List, Dict, Any
from decimal import Decimal

class RiskEngine:
    def analyze_portfolio_risk(self, holdings: List[Dict[str, Any]], allocation: Dict[str, Any]) -> List[str]:
        warnings = []
        
        if not holdings:
            return ["No holdings found to analyze risk."]

        total_value = sum(float(h.get("market_value") or 0) for h in holdings)
        if total_value == 0:
            return ["Portfolio has no market value."]

        # 1. Single-stock concentration
        for h in holdings:
            weight = float(h.get("market_value") or 0) / total_value
            if weight > 0.20:
                warnings.append(f"High concentration in {h['symbol']} ({weight*100:.1f}%). Consider diversifying.")

        # 2. Sector overexposure
        sector_exposure = allocation.get("sector_exposure", {})
        for sector, weight in sector_exposure.items():
            if weight > 0.40:
                warnings.append(f"{sector} exposure currently represents {weight*100:.1f}% of the portfolio, increasing sector concentration risk.")

        # 3. Cash reserve weakness (Placeholder logic)
        # If cash is less than 5% of portfolio
        # In a real app, we'd check the cash balance in the account
        
        # 4. Volatility concentration
        # (Would need historical data per holding)
        
        if not warnings:
            warnings.append("Portfolio risk levels appear balanced across monitored metrics.")
            
        return warnings
