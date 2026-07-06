#!/usr/bin/env python3
"""
Portfolio seeding script for testing.

Creates a realistic, diversified portfolio for testing:
- Indian large-cap stocks
- International stocks
- ETFs

Usage:
    python backend/scripts/seed_portfolio.py
"""

import asyncio
import uuid
import os
from datetime import datetime, date
from decimal import Decimal

from dotenv import load_dotenv
import asyncpg

load_dotenv()

logger_enabled = True

def log(msg: str):
    if logger_enabled:
        print(f"[SEED] {msg}")


async def seed_realistic_portfolio():
    """Seed a realistic, diversified portfolio."""
    db_url = os.environ.get(
        "DATABASE_URL",
        "postgresql://aifb_user:changeme_secure_password@localhost:5433/aifb_db"
    )
    
    conn = await asyncpg.connect(db_url)
    log(f"Connected to: {db_url}")

    try:
        user_id = "usr_demo_001"

        # 1. Ensure user exists
        await conn.execute("""
            INSERT INTO users (id, email, name, risk_profile)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (id) DO NOTHING
        """, user_id, "demo@aifb.io", "Demo User", "moderate")
        log(f"✓ User: {user_id}")

        # 2. Create/get portfolio
        existing_port = await conn.fetchrow(
            "SELECT id FROM portfolios WHERE user_id = $1 LIMIT 1", user_id
        )
        
        if existing_port:
            portfolio_id = existing_port["id"]
            log(f"✓ Portfolio exists: {portfolio_id}")
        else:
            portfolio_id = uuid.uuid4()
            await conn.execute("""
                INSERT INTO portfolios (id, user_id, name, currency)
                VALUES ($1, $2, $3, $4)
            """, portfolio_id, user_id, "Diversified Portfolio", "INR")
            log(f"✓ Portfolio created: {portfolio_id}")

        # 3. Define realistic holdings (diversified)
        # Mix of Indian stocks, ETFs, and international exposure
        holdings_data = [
            # Indian Large Cap (40%)
            {
                "symbol": "HDFCBANK.NS",
                "name": "HDFC Bank Limited",
                "quantity": Decimal("50"),
                "buy_price": Decimal("1850.00"),
                "current_price": Decimal("1920.00"),
                "sector": "Financials",
                "industry": "Banking",
                "exchange": "NSE",
            },
            {
                "symbol": "TCS.NS",
                "name": "Tata Consultancy Services",
                "quantity": Decimal("25"),
                "buy_price": Decimal("4200.00"),
                "current_price": Decimal("4450.00"),
                "sector": "Technology",
                "industry": "Software",
                "exchange": "NSE",
            },
            {
                "symbol": "RELIANCE.NS",
                "name": "Reliance Industries",
                "quantity": Decimal("30"),
                "buy_price": Decimal("2800.00"),
                "current_price": Decimal("2950.00"),
                "sector": "Energy",
                "industry": "Oil & Gas",
                "exchange": "NSE",
            },
            {
                "symbol": "INFY.NS",
                "name": "Infosys Limited",
                "quantity": Decimal("40"),
                "buy_price": Decimal("1400.00"),
                "current_price": Decimal("1520.00"),
                "sector": "Technology",
                "industry": "Software",
                "exchange": "NSE",
            },
            {
                "symbol": "ICICIBANK.NS",
                "name": "ICICI Bank",
                "quantity": Decimal("35"),
                "buy_price": Decimal("1050.00"),
                "current_price": Decimal("1120.00"),
                "sector": "Financials",
                "industry": "Banking",
                "exchange": "NSE",
            },
            # Mid-cap & small-cap (20%)
            {
                "symbol": "ITC.NS",
                "name": "ITC Limited",
                "quantity": Decimal("200"),
                "buy_price": Decimal("330.00"),
                "current_price": Decimal("385.00"),
                "sector": "Consumer",
                "industry": "Diversified",
                "exchange": "NSE",
            },
            {
                "symbol": "MARUTI.NS",
                "name": "Maruti Suzuki",
                "quantity": Decimal("15"),
                "buy_price": Decimal("7200.00"),
                "current_price": Decimal("8150.00"),
                "sector": "Consumer",
                "industry": "Automobiles",
                "exchange": "NSE",
            },
            # International exposure (20%)
            {
                "symbol": "AAPL",
                "name": "Apple Inc.",
                "quantity": Decimal("5"),
                "buy_price": Decimal("165.00"),
                "current_price": Decimal("192.00"),
                "sector": "Technology",
                "industry": "Consumer Electronics",
                "exchange": "NASDAQ",
            },
            {
                "symbol": "MSFT",
                "name": "Microsoft",
                "quantity": Decimal("3"),
                "buy_price": Decimal("380.00"),
                "current_price": Decimal("420.00"),
                "sector": "Technology",
                "industry": "Software",
                "exchange": "NASDAQ",
            },
            {
                "symbol": "VANGUARD ETF",
                "name": "Vanguard Total World Stock ETF (VT)",
                "quantity": Decimal("20"),
                "buy_price": Decimal("120.00"),
                "current_price": Decimal("135.00"),
                "sector": "ETF",
                "industry": "Index Fund",
                "exchange": "NYSE",
            },
            # Fixed income / Bonds (10%)
            {
                "symbol": "BND",
                "name": "Vanguard Total Bond Market ETF",
                "quantity": Decimal("50"),
                "buy_price": Decimal("78.00"),
                "current_price": Decimal("76.50"),
                "sector": "Fixed Income",
                "industry": "Bond Fund",
                "exchange": "NYSE",
            },
        ]

        # 4. Upsert holdings
        inserted_count = 0
        for h in holdings_data:
            holding_id = uuid.uuid4()
            market_value = h["quantity"] * h["current_price"]
            
            await conn.execute("""
                INSERT INTO holdings
                    (id, portfolio_id, user_id, symbol, quantity, buy_price, 
                     current_price, market_value, sector, industry, exchange, asset_type)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, 'equity')
                ON CONFLICT (portfolio_id, symbol)
                DO UPDATE SET
                    quantity = EXCLUDED.quantity,
                    current_price = EXCLUDED.current_price,
                    market_value = EXCLUDED.market_value,
                    sector = EXCLUDED.sector,
                    industry = EXCLUDED.industry
            """,
                holding_id, portfolio_id, user_id, h["symbol"], h["quantity"],
                h["buy_price"], h["current_price"], market_value,
                h["sector"], h["industry"], h["exchange"]
            )
            inserted_count += 1
            log(f"  ✓ {h['symbol']:20} {h['quantity']:>8} @ ₹{h['current_price']} = ₹{market_value:,.0f}")

        # 5. Calculate total portfolio value
        total = await conn.fetchval(
            """
            SELECT COALESCE(SUM(quantity * current_price), 0) FROM holdings
            WHERE portfolio_id = $1
            """,
            portfolio_id
        )
        
        await conn.execute(
            "UPDATE portfolios SET total_value = $1 WHERE id = $2",
            Decimal(str(total)), portfolio_id
        )
        log(f"\n✓ Portfolio total value: ₹{float(total):,.2f}")

        # 6. Seed some transactions (for historical data)
        transactions_data = [
            ("buy", "HDFCBANK.NS", Decimal("50"), Decimal("1850.00"), Decimal("0.00")),
            ("buy", "TCS.NS", Decimal("25"), Decimal("4200.00"), Decimal("50.00")),
            ("buy", "RELIANCE.NS", Decimal("30"), Decimal("2800.00"), Decimal("100.00")),
            ("buy", "INFY.NS", Decimal("40"), Decimal("1400.00"), Decimal("0.00")),
            ("buy", "ITC.NS", Decimal("200"), Decimal("330.00"), Decimal("500.00")),
            ("dividend", "HDFCBANK.NS", Decimal("2"), Decimal("85.00"), Decimal("0.00")),
        ]

        for tx_type, symbol, qty, price, fees in transactions_data:
            tx_id = uuid.uuid4()
            await conn.execute("""
                INSERT INTO transactions
                    (id, portfolio_id, user_id, symbol, transaction_type, quantity, price, fees, timestamp)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, NOW())
                ON CONFLICT DO NOTHING
            """,
                tx_id, portfolio_id, user_id, symbol, tx_type, qty, price, fees
            )

        log(f"✓ Transactions seeded: {len(transactions_data)}")

        # 7. Seed expenses for CFO testing
        expenses_data = [
            ("Amazon Prime", Decimal("1499.00"), "Subscription", "yearly", date.today().replace(day=15), "pending", True),
            ("Airtel Fiber", Decimal("943.00"), "Utilities", "monthly", date.today().replace(day=5), "pending", True),
            ("Electricity Bill", Decimal("2500.00"), "Utilities", "monthly", date.today().replace(day=10), "pending", True),
            ("Netflix", Decimal("649.00"), "Entertainment", "monthly", date.today().replace(day=20), "pending", True),
            ("Gym Membership", Decimal("1999.00"), "Health", "monthly", date.today().replace(day=1), "paid", True),
            ("Car Insurance", Decimal("15000.00"), "Insurance", "yearly", date.today().replace(month=6, day=15), "pending", True),
            ("Health Insurance", Decimal("35000.00"), "Insurance", "yearly", date.today().replace(month=4, day=1), "paid", True),
            ("Mobile Bill", Decimal("499.00"), "Telecom", "monthly", date.today().replace(day=25), "pending", True),
            ("Internet Bill", Decimal("1200.00"), "Utilities", "monthly", date.today().replace(day=5), "pending", True),
            ("Zomato Order", Decimal("450.00"), "Food", "one-time", date.today(), "paid", False),
        ]

        expense_count = 0
        for merchant, amount, category, freq, due_date, status, recurring in expenses_data:
            # Dedup: skip if this merchant already exists for this user
            existing = await conn.fetchval(
                "SELECT id FROM expenses WHERE user_id = $1 AND merchant = $2 LIMIT 1",
                user_id, merchant
            )
            if existing:
                log(f"  ↷ Skipping (already seeded): {merchant}")
                continue

            exp_id = uuid.uuid4()
            await conn.execute("""
                INSERT INTO expenses
                    (id, user_id, merchant, amount, category, frequency, due_date, recurring_flag, status)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            """,
                exp_id, user_id, merchant, amount, category, freq, due_date, recurring, status
            )
            expense_count += 1

        log(f"✓ Expenses seeded: {expense_count}")

        # 8. Final summary
        h_count = await conn.fetchval("SELECT COUNT(*) FROM holdings WHERE user_id = $1", user_id)
        e_count = await conn.fetchval("SELECT COUNT(*) FROM expenses WHERE user_id = $1", user_id)
        
        log(f"\n{'='*50}")
        log(f"SEEDING COMPLETE")
        log(f"{'='*50}")
        log(f"User ID          : {user_id}")
        log(f"Portfolio ID     : {portfolio_id}")
        log(f"Holdings         : {h_count}")
        log(f"Expenses         : {e_count}")
        log(f"Portfolio Value  : ₹{float(total):,.2f}")
        log(f"Timestamp        : {datetime.now().isoformat()}")
        log(f"{'='*50}")

    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(seed_realistic_portfolio())
