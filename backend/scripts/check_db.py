import asyncio
import os

import asyncpg
from dotenv import load_dotenv

load_dotenv()

DB_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://aifb_user:changeme_secure_password@localhost:5433/aifb_db"
)

async def check():
    conn = await asyncpg.connect(DB_URL)
    print("Connected to DB successfully.")
    try:
        users = await conn.fetch("SELECT * FROM users")
        print(f"Users in DB ({len(users)}):")
        for u in users:
            print(f" - {dict(u)}")

        expenses = await conn.fetch("SELECT COUNT(*) FROM expenses")
        print(f"Expenses Count: {expenses[0][0]}")

        holdings = await conn.fetch("SELECT COUNT(*) FROM holdings")
        print(f"Holdings Count: {holdings[0][0]}")

    except Exception as e:
        print(f"Error: {e}")
    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(check())
