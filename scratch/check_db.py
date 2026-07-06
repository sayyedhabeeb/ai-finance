import asyncio
from backend.database.connection import DatabaseManager

async def check():
    db = DatabaseManager()
    await db.initialize_pool()
    try:
        # Check holdings columns
        holdings_cols = await db.fetch_all("SELECT column_name FROM information_schema.columns WHERE table_name = 'holdings'")
        print("Holdings columns:", [c[0] for c in holdings_cols])
        
        # Check portfolios columns
        portfolios_cols = await db.fetch_all("SELECT column_name FROM information_schema.columns WHERE table_name = 'portfolios'")
        print("Portfolios columns:", [c[0] for c in portfolios_cols])
        
    finally:
        await db.close_pool()

if __name__ == "__main__":
    asyncio.run(check())
