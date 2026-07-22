import asyncio

import asyncpg


async def check_tables(dbname):
    print(f"\nChecking tables in {dbname}:")
    try:
        conn = await asyncpg.connect(f"postgresql://postgres:postgres@localhost:5432/{dbname}")
        try:
            tables = await conn.fetch("""
                SELECT table_name 
                FROM information_schema.tables 
                WHERE table_schema = 'public'
            """)
            if tables:
                print("Tables:")
                for t in tables:
                    print(f" - {t['table_name']}")
            else:
                print("No tables found in public schema.")
        except Exception as e:
            print(f"Query error: {e}")
        finally:
            await conn.close()
    except Exception as e:
        print(f"Connection error: {e}")

async def main():
    await check_tables("Aifinance")
    await check_tables("Zai finance")

if __name__ == "__main__":
    asyncio.run(main())
