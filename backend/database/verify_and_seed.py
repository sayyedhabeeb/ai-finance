"""
Database verification script.

This compatibility entry point intentionally verifies persisted data without
creating sample users, holdings, or expenses.
"""

import asyncio
import logging
import os

import asyncpg
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

DB_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://aifb_user:changeme_secure_password@localhost:5433/aifb_db",
)


async def verify_and_seed() -> None:
    """Verify database access and report persisted record counts."""
    logger.info("Connecting to database")
    conn = await asyncpg.connect(DB_URL)
    try:
        for table in ("users", "portfolios", "holdings", "expenses", "financial_documents"):
            count = await conn.fetchval(f"SELECT COUNT(*) FROM {table}")
            logger.info("%s persisted rows: %s", table, count)
        logger.info("Database verification complete. No sample data was inserted.")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(verify_and_seed())
