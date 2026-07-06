"""
Async PostgreSQL Connection Manager.

Provides a connection pool via asyncpg with convenient query helpers
and transaction support. Designed for use as a singleton attached to
`app.state.db` during the FastAPI lifespan.
"""

import logging
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

import asyncpg
from fastapi import Request

from backend.config.settings import get_settings
from backend.observability.metrics import POSTGRES_QUERY_FAILURES_TOTAL

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Default configuration (overridable via environment variables)
# ---------------------------------------------------------------------------

_DEFAULT_DSN = get_settings().database_url


def _safe_dsn(dsn: str) -> str:
    """Return a DSN suitable for logs by removing the password."""
    try:
        parsed = urlsplit(dsn)
        if parsed.password is None:
            return dsn

        username = parsed.username or ""
        hostname = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        netloc = f"{username}:***@{hostname}{port}"
        return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
    except Exception:
        return "<invalid database url>"


class DatabaseManager:
    """
    Async PostgreSQL connection manager using asyncpg.

    Usage::

        db = DatabaseManager()
        await db.initialize_pool()
        rows = await db.fetch_all("SELECT * FROM users WHERE id = $1", user_id)
        await db.close_pool()
    """

    def __init__(
        self,
        dsn: Optional[str] = None,
        min_size: int = 5,
        max_size: int = 20,
        command_timeout: float = 60.0,
    ):
        self._dsn = dsn or _DEFAULT_DSN
        self._min_size = min_size
        self._max_size = max_size
        self._command_timeout = command_timeout
        self._pool: Optional[asyncpg.pool.Pool] = None

    # ------------------------------------------------------------------
    # Pool lifecycle
    # ------------------------------------------------------------------

    async def initialize_pool(self) -> None:
        """Create the connection pool and run schema initialization."""
        if self._pool is not None:
            logger.warning("Connection pool already initialised")
            return

        logger.info("Creating PostgreSQL connection pool: min=%d max=%d", self._min_size, self._max_size)
        async def init_conn(conn):
            import json
            await conn.set_type_codec(
                "jsonb",
                encoder=json.dumps,
                decoder=json.loads,
                schema="pg_catalog"
            )
            await conn.set_type_codec(
                "json",
                encoder=json.dumps,
                decoder=json.loads,
                schema="pg_catalog"
            )

        try:
            self._pool = await asyncpg.create_pool(
                dsn=self._dsn,
                min_size=self._min_size,
                max_size=self._max_size,
                command_timeout=self._command_timeout,
                init=init_conn,
            )
        except OSError as exc:
            safe_dsn = _safe_dsn(self._dsn)
            logger.error(
                "postgres.pool_startup_failed dsn=%s error=%s",
                safe_dsn,
                exc,
                exc_info=True,
            )
            raise RuntimeError(
                "Unable to connect to PostgreSQL during startup. "
                f"Checked DATABASE_URL={safe_dsn}. "
                "For local development, start Docker Desktop and run "
                "`docker compose --env-file .env -f deployments/docker/docker-compose.yml up -d postgres redis weaviate`."
            ) from exc

        # Verify connectivity
        async with self._pool.acquire() as conn:
            version = await conn.fetchval("SELECT version()")
            logger.info("Connected to PostgreSQL: %s", version[:80])

        # Run schema init on first connection
        await self._init_schema()

    async def close_pool(self) -> None:
        """Close all connections in the pool."""
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
            logger.info("PostgreSQL connection pool closed")

    async def _init_schema(self) -> None:
        """Run the schema initialization script."""
        async with self._pool.acquire() as conn:
            from backend.database.schemas.init_postgres import init_database
            await init_database(conn)

    # ------------------------------------------------------------------
    # Convenience properties
    # ------------------------------------------------------------------

    @property
    def pool(self) -> asyncpg.pool.Pool:
        if self._pool is None:
            raise RuntimeError("Database pool not initialised. Call initialize_pool() first.")
        return self._pool

    # ------------------------------------------------------------------
    # Query helpers
    # ------------------------------------------------------------------

    async def execute(
        self,
        query: str,
        *args: Any,
        timeout: Optional[float] = None,
    ) -> str:
        """
        Execute a SQL statement and return the status string.

        Example::

            status = await db.execute(
                "INSERT INTO users (id, email) VALUES ($1, $2)",
                "usr_1", "a@b.com",
            )
        """
        try:
            async with self.pool.acquire() as conn:
                return await conn.execute(query, *args, timeout=timeout)
        except Exception:
            POSTGRES_QUERY_FAILURES_TOTAL.labels(operation="execute").inc()
            logger.exception("postgres.execute_failed")
            raise

    async def fetch_one(
        self,
        query: str,
        *args: Any,
        timeout: Optional[float] = None,
    ) -> Optional[asyncpg.Record]:
        """
        Fetch exactly one row. Returns None if no rows match.

        Example::

            row = await db.fetch_one("SELECT * FROM users WHERE id = $1", user_id)
            if row:
                print(row["email"])
        """
        try:
            async with self.pool.acquire() as conn:
                return await conn.fetchrow(query, *args, timeout=timeout)
        except Exception:
            POSTGRES_QUERY_FAILURES_TOTAL.labels(operation="fetch_one").inc()
            logger.exception("postgres.fetch_one_failed")
            raise

    async def fetch_all(
        self,
        query: str,
        *args: Any,
        timeout: Optional[float] = None,
    ) -> List[asyncpg.Record]:
        """
        Fetch all matching rows.

        Example::

            rows = await db.fetch_all("SELECT * FROM users WHERE risk_profile = $1", "moderate")
        """
        try:
            async with self.pool.acquire() as conn:
                return await conn.fetch(query, *args, timeout=timeout)
        except Exception:
            POSTGRES_QUERY_FAILURES_TOTAL.labels(operation="fetch_all").inc()
            logger.exception("postgres.fetch_all_failed")
            raise

    async def fetch_val(
        self,
        query: str,
        *args: Any,
        column: int = 0,
        timeout: Optional[float] = None,
    ) -> Any:
        """
        Fetch a single value from the first column of the first row.

        Example::

            count = await db.fetch_val("SELECT COUNT(*) FROM users")
        """
        try:
            async with self.pool.acquire() as conn:
                return await conn.fetchval(query, *args, column=column, timeout=timeout)
        except Exception:
            POSTGRES_QUERY_FAILURES_TOTAL.labels(operation="fetch_val").inc()
            logger.exception("postgres.fetch_val_failed")
            raise

    async def fetch_many(
        self,
        query: str,
        *args: Any,
        chunk_size: int = 1000,
        timeout: Optional[float] = None,
    ):
        """
        Iterate over results in chunks (cursor-based). Yields lists of records.

        Useful for large result sets that shouldn't be loaded into memory all at once.

        Example::

            async for chunk in db.fetch_many("SELECT * FROM market_data WHERE symbol = $1", "AAPL", chunk_size=5000):
                process(chunk)
        """
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                async for chunk in conn.cursor(query, *args, prefetch=chunk_size):
                    yield chunk

    # ------------------------------------------------------------------
    # Transaction support
    # ------------------------------------------------------------------

    @asynccontextmanager
    async def transaction(self):
        """
        Context manager for database transactions.

        Example::

            async with db.transaction():
                await db.execute("UPDATE portfolios SET total_value = $1 WHERE id = $2", val, pid)
                await db.execute("INSERT INTO transactions (...) VALUES (...)", ...)
        """
        if self._pool is None:
            raise RuntimeError("Database pool not initialised")
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                yield conn

    async def execute_in_transaction(
        self,
        statements: List[Tuple[str, tuple]],
    ) -> List[str]:
        """
        Execute multiple statements in a single transaction.

        Args:
            statements: List of (query, args) tuples.

        Returns:
            List of status strings from each statement.

        Example::

            results = await db.execute_in_transaction([
                ("INSERT INTO users (id, email) VALUES ($1, $2)", ("usr_1", "a@b.com")),
                ("INSERT INTO portfolios (user_id, name) VALUES ($1, $2)", ("usr_1", "Main")),
            ])
        """
        statuses: List[str] = []
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                for query, args in statements:
                    try:
                        status = await conn.execute(query, *args)
                        statuses.append(status)
                    except Exception:
                        POSTGRES_QUERY_FAILURES_TOTAL.labels(operation="transaction_execute").inc()
                        logger.exception("postgres.transaction_execute_failed")
                        raise
        return statuses

    # ------------------------------------------------------------------
    # Schema / utility
    # ------------------------------------------------------------------

    async def table_exists(self, table_name: str) -> bool:
        """Check whether a table exists in the public schema."""
        result = await self.fetch_val(
            """
            SELECT EXISTS (
                SELECT FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name = $1
            )
            """,
            table_name,
        )
        return bool(result)

    async def get_pool_status(self) -> Dict[str, Any]:
        """Return connection pool statistics."""
        if self._pool is None:
            return {"status": "not initialised"}

        return {
            "status": "healthy",
            "min_size": self._pool.get_min_size(),
            "max_size": self._pool.get_max_size(),
            "idle_size": self._pool.get_idle_size(),
            "size": self._pool.get_size(),
            "freed": self._pool.get_freed(),
        }


# ---------------------------------------------------------------------------
# Module-level singleton (fallback when app.state.db is not available)
# ---------------------------------------------------------------------------

_db_manager: Optional[DatabaseManager] = None


def get_db_manager() -> DatabaseManager:
    """Return (or lazily create) the module-level DatabaseManager singleton."""
    global _db_manager
    if _db_manager is None:
        _db_manager = DatabaseManager()
    return _db_manager


# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------

async def get_db(request: Request) -> DatabaseManager:
    """
    FastAPI dependency that yields the DatabaseManager instance.

    Reads ``request.app.state.db`` which is set during the app lifespan startup.
    Falls back to the module-level singleton (useful for tests / CLI scripts).

    Usage::

        @router.get("/example")
        async def example(db: DatabaseManager = Depends(get_db)):
            rows = await db.fetch_all("SELECT * FROM users")
    """
    # Prefer the pool initialised during lifespan
    db: Optional[DatabaseManager] = getattr(
        getattr(getattr(request, "app", None), "state", None), "db", None
    )

    if db is None:
        db = get_db_manager()

    yield db
