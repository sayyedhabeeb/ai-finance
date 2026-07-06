#!/usr/bin/env python3
"""
Comprehensive validation script for AI Financial Brain Phase 1-7 implementation.

Validates:
1. Database connectivity and schema
2. Portfolio service functionality
3. Analytics engine
4. Risk analyzer
5. Expense service
6. Personal CFO integration
7. API endpoints

Usage:
    python backend/scripts/validate_system.py
"""

import asyncio
import os
import sys
from decimal import Decimal
from datetime import date

from dotenv import load_dotenv
import asyncpg

load_dotenv()

DB_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://aifb_user:changeme_secure_password@localhost:5433/aifb_db"
)

class ValidationReport:
    def __init__(self):
        self.tests = []
        self.passed = 0
        self.failed = 0

    def test(self, name: str, result: bool, message: str = ""):
        status = "✓ PASS" if result else "✗ FAIL"
        self.tests.append(f"{status} | {name}: {message}")
        if result:
            self.passed += 1
        else:
            self.failed += 1

    def print_report(self):
        print("\n" + "=" * 80)
        print("VALIDATION REPORT")
        print("=" * 80)
        for test in self.tests:
            print(test)
        print("=" * 80)
        print(f"Total: {self.passed} passed, {self.failed} failed")
        print("=" * 80)
        return self.failed == 0


async def validate_database(report: ValidationReport):
    """Validate database connectivity and schema."""
    print("\n[1/7] VALIDATING DATABASE...")
    
    try:
        conn = await asyncpg.connect(DB_URL)
        report.test("Database connection", True, "Connected successfully")
        
        # Check schema tables
        tables = await conn.fetch("""
            SELECT table_name FROM information_schema.tables 
            WHERE table_schema = 'public' 
            ORDER BY table_name
        """)
        
        required_tables = {
            "users", "portfolios", "holdings", "transactions",
            "portfolio_snapshots", "expenses", "market_data", "news_articles"
        }
        
        found_tables = {t["table_name"] for t in tables}
        missing = required_tables - found_tables
        
        report.test(
            "Required schema tables",
            len(missing) == 0,
            f"Missing: {missing}" if missing else "All tables present"
        )
        
        await conn.close()
    except Exception as e:
        report.test("Database connection", False, str(e))


async def validate_portfolio_service(report: ValidationReport):
    """Validate portfolio service."""
    print("\n[2/7] VALIDATING PORTFOLIO SERVICE...")
    
    try:
        from backend.database.connection import DatabaseManager
        from backend.services.portfolio_service import PortfolioService
        
        db = DatabaseManager(dsn=DB_URL)
        await db.initialize_pool()
        
        service = PortfolioService(db)
        user_id = "usr_demo_001"
        
        # Test get_holdings
        holdings = await service.get_holdings(user_id)
        report.test("get_holdings", True, f"Retrieved {len(holdings)} holdings")
        
        # Test get_summary
        summary = await service.get_summary(user_id)
        report.test(
            "get_summary",
            summary.total_value >= 0,
            f"Portfolio value: ₹{summary.total_value:,.2f}"
        )
        
        # Test get_allocation
        allocation = await service.get_allocation(user_id)
        report.test(
            "get_allocation",
            len(allocation.asset_allocation) > 0 or len(holdings) == 0,
            f"Sectors: {len(allocation.sector_exposure)}"
        )
        
        await db.close_pool()
    except Exception as e:
        report.test("Portfolio service", False, str(e))


async def validate_analytics(report: ValidationReport):
    """Validate analytics engine."""
    print("\n[3/7] VALIDATING ANALYTICS ENGINE...")
    
    try:
        from backend.database.connection import DatabaseManager
        from backend.services.analytics.portfolio_analytics import PortfolioAnalytics
        
        db = DatabaseManager(dsn=DB_URL)
        await db.initialize_pool()
        
        analytics = PortfolioAnalytics(db)
        user_id = "usr_demo_001"
        
        result = await analytics.calculate_comprehensive_analytics(user_id)
        
        has_valuation = "valuation" in result and result["valuation"]["total_value"] >= 0
        has_allocation = "allocation" in result and "by_symbol" in result["allocation"]
        has_diversification = "diversification" in result
        has_risk = "risk_metrics" in result
        
        report.test("Comprehensive analytics", has_valuation, "Valuation calculated")
        report.test("Allocation analysis", has_allocation, f"Symbols: {len(result.get('allocation', {}).get('by_symbol', {}))}")
        report.test("Diversification metrics", has_diversification, f"Diversification score: {result.get('diversification', {}).get('diversification_score', 0):.2f}")
        report.test("Risk metrics", has_risk, f"Risk rating: {result.get('risk_metrics', {}).get('risk_rating', 'Unknown')}")
        
        await db.close_pool()
    except Exception as e:
        report.test("Analytics engine", False, str(e))


async def validate_risk_analyzer(report: ValidationReport):
    """Validate risk analyzer."""
    print("\n[4/7] VALIDATING RISK ANALYZER...")
    
    try:
        from backend.database.connection import DatabaseManager
        from backend.services.risk.risk_analyzer import RiskAnalyzer
        
        db = DatabaseManager(dsn=DB_URL)
        await db.initialize_pool()
        
        analyzer = RiskAnalyzer(db)
        user_id = "usr_demo_001"
        
        result = await analyzer.analyze_portfolio_risk(user_id)
        
        has_stock_risk = "single_stock_risk" in result
        has_sector_risk = "sector_risk" in result
        has_overall_score = "overall_risk_score" in result
        has_warnings = "warnings" in result and isinstance(result["warnings"], list)
        
        report.test("Single stock risk analysis", has_stock_risk)
        report.test("Sector risk analysis", has_sector_risk)
        report.test(
            "Overall risk score",
            has_overall_score,
            f"Score: {result.get('overall_risk_score', 0):.0f}/100"
        )
        report.test(
            "Risk warnings generated",
            has_warnings,
            f"Warnings: {len(result.get('warnings', []))}"
        )
        
        await db.close_pool()
    except Exception as e:
        report.test("Risk analyzer", False, str(e))


async def validate_expense_service(report: ValidationReport):
    """Validate expense service."""
    print("\n[5/7] VALIDATING EXPENSE SERVICE...")
    
    try:
        from backend.database.connection import DatabaseManager
        from backend.services.expense_service import ExpenseService
        
        db = DatabaseManager(dsn=DB_URL)
        await db.initialize_pool()
        
        service = ExpenseService(db)
        user_id = "usr_demo_001"
        
        # Test get_expenses
        expenses = await service.get_expenses(user_id)
        report.test("get_expenses", True, f"Retrieved {len(expenses)} expenses")
        
        # Test get_expense_summary
        summary = await service.get_expense_summary(user_id)
        has_monthly = "total_monthly_est" in summary
        has_categories = "by_category" in summary
        has_upcoming = "upcoming_bills" in summary
        
        report.test("Expense summary", has_monthly and has_categories and has_upcoming)
        report.test(
            "Monthly expense estimate",
            summary.get("total_monthly_est", 0) >= 0,
            f"₹{summary.get('total_monthly_est', 0):,.2f}"
        )
        report.test(
            "Category breakdown",
            len(summary.get("by_category", {})) > 0 or len(expenses) == 0,
            f"Categories: {len(summary.get('by_category', {}))}"
        )
        
        await db.close_pool()
    except Exception as e:
        report.test("Expense service", False, str(e))


async def validate_personal_cfo(report: ValidationReport):
    """Validate Personal CFO integration."""
    print("\n[6/7] VALIDATING PERSONAL CFO INTEGRATION...")
    
    try:
        from backend.database.connection import DatabaseManager
        from backend.agents.personal_cfo.integration import PersonalCFOIntegration
        
        db = DatabaseManager(dsn=DB_URL)
        await db.initialize_pool()
        
        cfo_integration = PersonalCFOIntegration(db)
        user_id = "usr_demo_001"
        
        # Test context gathering
        context = await cfo_integration.get_personalized_cfo_context(user_id)
        
        has_portfolio = "portfolio" in context
        has_risk = "risk" in context
        has_expenses = "expenses" in context
        has_insights = "insights" in context and len(context["insights"]) > 0
        
        report.test("Portfolio context", has_portfolio)
        report.test("Risk context", has_risk)
        report.test("Expense context", has_expenses)
        report.test(
            "Personalized insights",
            has_insights,
            f"Generated {len(context.get('insights', []))} insights"
        )
        
        # Test recommendation generation
        recommendation = await cfo_integration.generate_cfo_recommendation(
            user_id,
            "How can I improve my financial situation?"
        )
        report.test(
            "CFO recommendation generation",
            isinstance(recommendation, str) and len(recommendation) > 0,
            f"Generated {len(recommendation)} character recommendation"
        )
        
        await db.close_pool()
    except Exception as e:
        report.test("Personal CFO integration", False, str(e))


async def validate_portfolio_persistence(report: ValidationReport):
    """Validate that portfolio data persists correctly."""
    print("\n[7/7] VALIDATING DATA PERSISTENCE...")
    
    try:
        from backend.database.connection import DatabaseManager
        from backend.services.portfolio_service import PortfolioService
        
        db = DatabaseManager(dsn=DB_URL)
        await db.initialize_pool()
        
        user_id = "usr_demo_001"
        
        # Check holdings exist and have proper data
        holdings = await db.fetch_all(
            """
            SELECT id, symbol, quantity, buy_price, current_price, market_value
            FROM holdings
            WHERE user_id = $1 AND quantity > 0
            """,
            user_id
        )
        
        report.test("Holdings persist", len(holdings) > 0, f"{len(holdings)} holdings found")
        
        if holdings:
            holding = dict(holdings[0])
            has_symbol = holding.get("symbol") and len(holding["symbol"]) > 0
            has_qty = Decimal(holding.get("quantity", 0)) > 0
            has_prices = holding.get("buy_price") and holding.get("current_price")
            
            report.test("Holding data integrity", has_symbol and has_qty and has_prices)
        
        # Check expenses persist
        expenses = await db.fetch_all(
            "SELECT * FROM expenses WHERE user_id = $1 LIMIT 1",
            user_id
        )
        report.test(
            "Expense data persists",
            len(expenses) > 0,
            f"{len(expenses)} expenses found"
        )
        
        # Check portfolio snapshots (if any)
        snapshots = await db.fetch_all(
            "SELECT * FROM portfolio_snapshots WHERE user_id = $1 LIMIT 1",
            user_id
        )
        report.test(
            "Portfolio snapshots",
            True,
            f"{len(snapshots)} snapshots (created as needed)"
        )
        
        await db.close_pool()
    except Exception as e:
        report.test("Data persistence", False, str(e))


async def main():
    """Run all validations."""
    print("\n" + "=" * 80)
    print("AI FINANCIAL BRAIN - COMPREHENSIVE VALIDATION")
    print("=" * 80)
    
    report = ValidationReport()
    
    await validate_database(report)
    await validate_portfolio_service(report)
    await validate_analytics(report)
    await validate_risk_analyzer(report)
    await validate_expense_service(report)
    await validate_personal_cfo(report)
    await validate_portfolio_persistence(report)
    
    success = report.print_report()
    
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    asyncio.run(main())
