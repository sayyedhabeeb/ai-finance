#!/usr/bin/env python3
"""
clear_demo_portfolio.py
-----------------------
Safely removes ALL seeded/demo portfolio data (holdings, transactions, snapshots)
for the demo user so the UI shows a clean empty state.

Usage:
    python backend/scripts/clear_demo_portfolio.py
"""

import asyncio
import os
from dotenv import load_dotenv
import asyncpg
from decimal import Decimal

load_dotenv()

DB_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://aifb_user:changeme_secure_password@localhost:5433/aifb_db"
)

DEMO_USER_ID = "usr_demo_001"

async def clear_demo_portfolio():
    conn = await asyncpg.connect(DB_URL)
    print(f"[CLEAN] Connected to database")

    try:
        # Delete transactions
        res = await conn.execute("DELETE FROM transactions WHERE user_id = $1", DEMO_USER_ID)
        print(f"[CLEAN] Deleted transactions: {res}")

        # Delete holdings
        res = await conn.execute("DELETE FROM holdings WHERE user_id = $1", DEMO_USER_ID)
        print(f"[CLEAN] Deleted holdings: {res}")

        # Delete snapshots
        res = await conn.execute("DELETE FROM portfolio_snapshots WHERE user_id = $1", DEMO_USER_ID)
        print(f"[CLEAN] Deleted snapshots: {res}")

        # Reset portfolio total value
        res = await conn.execute("UPDATE portfolios SET total_value = 0 WHERE user_id = $1", DEMO_USER_ID)
        print(f"[CLEAN] Reset portfolio total value: {res}")

        print(f"[CLEAN] DONE - Portfolio is now completely empty.")

    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(clear_demo_portfolio())
