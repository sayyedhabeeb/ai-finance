import asyncio
import asyncpg
from backend.config.settings import get_settings

async def reset():
    settings = get_settings()
    conn = await asyncpg.connect(settings.database_url)
    try:
        tables = ['holdings', 'portfolios', 'transactions', 'expenses', 'portfolio_snapshots', 'watchlist', 'financial_goals']
        for table in tables:
            print(f"Dropping table {table}...")
            await conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
        print("Reset complete.")
    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(reset())
