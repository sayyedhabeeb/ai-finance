import asyncio

import asyncpg


async def check():
    conn = await asyncpg.connect("postgresql://postgres:postgres@localhost:5432/postgres")
    try:
        databases = await conn.fetch("SELECT datname FROM pg_database WHERE datistemplate = false")
        print("Available databases:")
        for db in databases:
            print(f" - {db['datname']}")
    except Exception as e:
        print(f"Error: {e}")
    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(check())
