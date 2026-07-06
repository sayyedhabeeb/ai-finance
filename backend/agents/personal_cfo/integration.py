"""
Personal CFO Integration Service.

Bridges portfolio, expenses, and risk data into personalized CFO recommendations.
"""

import logging
from decimal import Decimal
from typing import Dict, List, Any, Optional
from datetime import datetime, date

logger = logging.getLogger(__name__)


class PersonalCFOIntegration:
    """Integrates real user data into CFO agent recommendations."""

    def __init__(self, db):
        self.db = db

    async def get_personalized_cfo_context(self, user_id: str) -> Dict[str, Any]:
        """
        Gather comprehensive financial context for CFO recommendations.
        Returns: structured data for RAG and agent synthesis.
        """
        # Get portfolio analytics
        portfolio_analytics = await self._get_portfolio_analytics(user_id)
        
        # Get risk analysis
        portfolio_risk = await self._get_portfolio_risk(user_id)
        
        # Get expense summary
        expense_summary = await self._get_expense_summary(user_id)
        
        # Get income estimate (if available)
        user_income = await self._estimate_user_income(user_id)
        
        # Generate personalized insights
        insights = self._generate_cfo_insights(
            portfolio_analytics,
            portfolio_risk,
            expense_summary,
            user_income
        )

        return {
            "portfolio": portfolio_analytics,
            "risk": portfolio_risk,
            "expenses": expense_summary,
            "income": user_income,
            "insights": insights,
            "timestamp": datetime.utcnow().isoformat(),
        }

    async def _get_portfolio_analytics(self, user_id: str) -> Dict[str, Any]:
        """Get portfolio analytics for CFO context."""
        from backend.services.analytics.portfolio_analytics import PortfolioAnalytics
        analytics = PortfolioAnalytics(self.db)
        return await analytics.calculate_comprehensive_analytics(user_id)

    async def _get_portfolio_risk(self, user_id: str) -> Dict[str, Any]:
        """Get risk analysis for CFO context."""
        from backend.services.risk.risk_analyzer import RiskAnalyzer
        risk_analyzer = RiskAnalyzer(self.db)
        return await risk_analyzer.analyze_portfolio_risk(user_id)

    async def _get_expense_summary(self, user_id: str) -> Dict[str, Any]:
        """Get expense summary for budget recommendations."""
        rows = await self.db.fetch_all(
            """
            SELECT merchant, amount, category, frequency, recurring_flag, status, due_date
            FROM expenses
            WHERE user_id = $1
            ORDER BY due_date ASC
            """,
            user_id
        )
        
        if not rows:
            return {
                "total_monthly_est": 0.0,
                "by_category": {},
                "recurring_count": 0,
                "upcoming_bills": [],
            }

        expenses = [dict(r) for r in rows]
        
        # Calculate monthly estimate
        total_monthly = Decimal("0.00")
        by_category = {}
        recurring_count = 0
        upcoming_bills = []
        today = date.today()

        for exp in expenses:
            amount = Decimal(str(exp["amount"]))
            category = exp.get("category", "Other")
            frequency = exp.get("frequency", "one-time")
            due_date = exp.get("due_date")
            recurring = exp.get("recurring_flag", False)

            if category not in by_category:
                by_category[category] = Decimal("0.00")

            # Annualize monthly costs
            if frequency == "monthly":
                by_category[category] += amount
                total_monthly += amount
            elif frequency == "yearly":
                monthly_equiv = amount / 12
                by_category[category] += monthly_equiv
                total_monthly += monthly_equiv
            elif frequency == "weekly":
                monthly_equiv = amount * 4.33
                by_category[category] += monthly_equiv
                total_monthly += monthly_equiv

            if recurring:
                recurring_count += 1

            if due_date and due_date >= today and due_date <= date(today.year, today.month, 28):
                upcoming_bills.append({
                    "merchant": exp["merchant"],
                    "amount": float(amount),
                    "category": category,
                    "due_date": str(due_date),
                    "status": exp.get("status", "pending"),
                })

        return {
            "total_monthly_est": float(total_monthly),
            "by_category": {k: float(v) for k, v in by_category.items()},
            "recurring_count": recurring_count,
            "upcoming_bills": upcoming_bills,
            "expense_count": len(expenses),
        }

    async def _estimate_user_income(self, user_id: str) -> Optional[Dict[str, Any]]:
        """
        Read annual income from user preferences when explicitly provided.
        """
        # Check if user preferences have income info
        pref = await self.db.fetch_one(
            """
            SELECT preference_value FROM user_preferences
            WHERE user_id = $1 AND preference_key = 'annual_income'
            """,
            user_id
        )

        if pref:
            try:
                income_data = pref["preference_value"]
                return {
                    "annual": float(income_data.get("value", 0)),
                    "monthly": float(income_data.get("value", 0)) / 12,
                    "source": income_data.get("source", "specified"),
                }
            except Exception:
                pass

        logger.info("cfo_income.empty_state user_id=%s", user_id)
        return None

    def _generate_cfo_insights(
        self,
        portfolio: Dict[str, Any],
        risk: Dict[str, Any],
        expenses: Dict[str, Any],
        income: Optional[Dict[str, Any]]
    ) -> List[str]:
        """Generate personalized CFO insights."""
        insights = []

        # Portfolio insights
        if portfolio.get("valuation", {}).get("total_return_pct", 0) < 0:
            insights.append(
                "Portfolio is currently showing a negative return. "
                "Consider reviewing your asset allocation and rebalancing."
            )
        elif portfolio.get("valuation", {}).get("total_return_pct", 0) > 50:
            insights.append(
                f"Strong portfolio performance ({portfolio['valuation']['total_return_pct']:.1f}% return). "
                "Consider rebalancing to lock in gains and reduce risk."
            )

        # Diversification insights
        div_score = portfolio.get("diversification", {}).get("diversification_score", 0)
        if div_score < 0.3:
            insights.append(
                "Your portfolio lacks diversification. Consider adding exposure to different sectors "
                "and asset classes to reduce risk."
            )

        # Risk insights
        if risk.get("single_stock_risk", {}).get("risk_level") == "critical":
            largest = risk.get("single_stock_risk", {}).get("largest_holding")
            weight = risk.get("single_stock_risk", {}).get("largest_weight_pct")
            insights.append(
                f"⚠️ {largest} concentration at {weight:.1f}% is high. Gradually trim position "
                "to reduce concentration risk."
            )

        if risk.get("sector_risk", {}).get("risk_level") == "high":
            sector = risk.get("sector_risk", {}).get("largest_sector")
            weight = risk.get("sector_risk", {}).get("largest_sector_weight_pct")
            insights.append(
                f"Sector concentration in {sector} ({weight:.1f}%) is elevated. "
                "Consider adding exposure to underweighted sectors."
            )

        # Expense insights
        monthly_expenses = expenses.get("total_monthly_est", 0)
        if income:
            expense_ratio = monthly_expenses / (income["monthly"] or 1)
            if expense_ratio > 0.7:
                insights.append(
                    f"Your expenses ({expense_ratio*100:.0f}% of income) are high. "
                    "Aim to reduce discretionary spending to improve savings rate."
                )
            elif expense_ratio < 0.5:
                insights.append(
                    f"Excellent! Your expenses are only {expense_ratio*100:.0f}% of income. "
                    "Maintain this discipline and increase investments for wealth building."
                )

        # Upcoming bills
        upcoming = expenses.get("upcoming_bills", [])
        if len(upcoming) > 0:
            total_due = sum(b["amount"] for b in upcoming)
            insights.append(
                f"You have {len(upcoming)} bills due soon (₹{total_due:,.0f} total). "
                "Ensure sufficient cash reserves to meet obligations on time."
            )

        return insights

    async def generate_cfo_recommendation(
        self,
        user_id: str,
        query: str
    ) -> str:
        """
        Generate a personalized CFO recommendation based on user's financial context.
        """
        context = await self.get_personalized_cfo_context(user_id)
        
        # Format context for LLM
        portfolio_summary = context.get("portfolio", {}).get("valuation", {})
        risk_summary = context.get("risk", {})
        expense_summary = context.get("expenses", {})
        insights = context.get("insights", [])

        formatted_context = f"""
## Your Financial Snapshot

### Portfolio
- Total Value: ₹{portfolio_summary.get('total_value', 0):,.0f}
- Unrealized Gain/Loss: ₹{portfolio_summary.get('unrealized_gain', 0):,.0f} ({portfolio_summary.get('unrealized_gain_pct', 0):.2f}%)
- Holdings: {context.get('portfolio', {}).get('allocation', {}).get('holdings_count', 0)}

### Expenses
- Monthly Estimated: ₹{expense_summary.get('total_monthly_est', 0):,.0f}
- Recurring Bills: {expense_summary.get('recurring_count', 0)}
- By Category: {', '.join(f"{k}: ₹{v:,.0f}" for k, v in list(expense_summary.get('by_category', {}).items())[:5])}

### Risk Assessment
- Overall Risk Score: {risk_summary.get('overall_risk_score', 0):.0f}/100 ({risk_summary.get('risk_level', 'Unknown')})
- Top Warnings: {'; '.join(risk_summary.get('warnings', [])[:2])}

### Key Insights
- {chr(10).join(f'• {insight}' for insight in insights[:3])}

## Your Query
{query}
"""

        return formatted_context
