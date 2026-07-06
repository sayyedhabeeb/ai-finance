#!/usr/bin/env python3
"""
clear_demo_expenses.py
----------------------
Safely removes ALL seeded/demo expenses from the database for the demo user
so the UI shows a clean empty state.

Usage:
    python backend/scripts/clear_demo_expenses.py

This does NOT delete any user, portfolio, or holding records.
Only demo-seeded expense rows are removed.
"""

import asyncio
import os
from dotenv import load_dotenv
import asyncpg

load_dotenv()

DB_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://aifb_user:changeme_secure_password@localhost:5433/aifb_db"
)

# Known demo expense merchants seeded by seed_portfolio.py and verify_and_seed.py
DEMO_MERCHANTS = {
    "Amazon Prime",
    "Airtel Fiber",
    "Electricity Bill",
    "Netflix",
    "Gym Membership",
    "Car Insurance",
    "Health Insurance",
    "Mobile Bill",
    "Internet Bill",
    "Zomato Order",
    "Zomato",
}

DEMO_USER_ID = "usr_demo_001"


async def clear_demo_expenses():
    conn = await asyncpg.connect(DB_URL)
    print(f"[CLEAN] Connected to database")

    try:
        # Count before
        before = await conn.fetchval(
            "SELECT COUNT(*) FROM expenses WHERE user_id = $1", DEMO_USER_ID
        )
        print(f"[CLEAN] Found {before} expenses for {DEMO_USER_ID}")

        # Delete demo-seeded merchants only
        placeholders = ", ".join(f"${i+2}" for i in range(len(DEMO_MERCHANTS)))
        query = f"""
            DELETE FROM expenses
            WHERE user_id = $1
            AND merchant = ANY($2::text[])
        """
        result = await conn.execute(query, DEMO_USER_ID, list(DEMO_MERCHANTS))
        deleted = int(result.split()[-1]) if result else 0
        print(f"[CLEAN] Deleted {deleted} demo expenses")

        # Count after
        after = await conn.fetchval(
            "SELECT COUNT(*) FROM expenses WHERE user_id = $1", DEMO_USER_ID
        )
        print(f"[CLEAN] Remaining real expenses: {after}")
        print(f"[CLEAN] DONE - {deleted} demo expenses cleared. UI will now show clean empty state.")

    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(clear_demo_expenses())
