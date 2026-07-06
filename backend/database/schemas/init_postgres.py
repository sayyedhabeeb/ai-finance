"""
PostgreSQL Schema Initialization.

Creates all tables, indexes, and TimescaleDB hypertables for the
AI Financial Brain platform. Designed to be idempotent (safe to re-run).
"""

import logging

logger = logging.getLogger(__name__)


async def init_database(connection):
    """
    Initialize the full database schema. Accepts an asyncpg connection.

    This function is idempotent: all statements use CREATE TABLE IF NOT EXISTS
    and CREATE INDEX IF NOT EXISTS so they can safely be re-run.
    """
    logger.info("Initializing database schema â€¦")

    # ------------------------------------------------------------------
    # 1. Users
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id              TEXT PRIMARY KEY,
            email           TEXT UNIQUE NOT NULL,
            name            TEXT NOT NULL,
            phone           TEXT,
            risk_profile    TEXT NOT NULL DEFAULT 'moderate'
                            CHECK (risk_profile IN ('conservative', 'moderate', 'aggressive', 'very_aggressive')),
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_users_email ON users (email);
    """)

    # ------------------------------------------------------------------
    # 2. Portfolios
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS portfolios (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            name            TEXT NOT NULL DEFAULT 'Default Portfolio',
            currency        TEXT NOT NULL DEFAULT 'USD' CHECK (length(currency) = 3),
            total_value     DECIMAL(18, 2) NOT NULL DEFAULT 0.00,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_portfolios_user_id ON portfolios (user_id);
    """)

    # ------------------------------------------------------------------
    # 3. Holdings
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS holdings (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            portfolio_id    UUID REFERENCES portfolios (id) ON DELETE CASCADE,
            symbol          TEXT NOT NULL,
            asset_type      TEXT NOT NULL DEFAULT 'equity',
            quantity        DECIMAL(18, 6) NOT NULL,
            buy_price       DECIMAL(18, 4) NOT NULL,
            current_price   DECIMAL(18, 4) DEFAULT NULL,
            market_value    DECIMAL(18, 2) DEFAULT NULL,
            sector          TEXT,
            industry        TEXT,
            exchange        TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_holdings_portfolio_symbol UNIQUE (portfolio_id, symbol)
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_holdings_user_id ON holdings (user_id);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_holdings_symbol ON holdings (symbol);
    """)

    # ------------------------------------------------------------------
    # 4. Transactions
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            portfolio_id    UUID REFERENCES portfolios (id) ON DELETE CASCADE,
            symbol          TEXT NOT NULL,
            transaction_type TEXT NOT NULL CHECK (transaction_type IN ('buy', 'sell', 'dividend', 'transfer')),
            quantity        DECIMAL(18, 6) NOT NULL,
            price           DECIMAL(18, 4) NOT NULL,
            fees            DECIMAL(10, 4) NOT NULL DEFAULT 0.00,
            timestamp       TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_transactions_user_id ON transactions (user_id);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_transactions_symbol ON transactions (symbol);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_transactions_timestamp ON transactions (timestamp DESC);
    """)

    # ------------------------------------------------------------------
    # 4a. Portfolio Snapshots
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS portfolio_snapshots (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            timestamp       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            total_value     DECIMAL(18, 2) NOT NULL,
            cash_balance    DECIMAL(18, 2) NOT NULL DEFAULT 0.00,
            holdings_count  INTEGER NOT NULL
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_portfolio_snapshots_user_ts ON portfolio_snapshots (user_id, timestamp DESC);
    """)

    # ------------------------------------------------------------------
    # 4b. Watchlist
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS watchlist (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            symbol          TEXT NOT NULL,
            added_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_watchlist_user_symbol UNIQUE (user_id, symbol)
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_watchlist_user_id ON watchlist (user_id);
    """)

    # ------------------------------------------------------------------
    # 4c. Expenses / Bills
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS expenses (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            merchant        TEXT NOT NULL,
            amount          DECIMAL(18, 2) NOT NULL,
            category        TEXT,
            frequency       TEXT CHECK (frequency IN ('one-time', 'daily', 'weekly', 'monthly', 'yearly')),
            due_date        DATE,
            recurring_flag  BOOLEAN DEFAULT FALSE,
            status          TEXT DEFAULT 'pending' CHECK (status IN ('pending', 'paid', 'overdue')),
            raw_data        JSONB,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_expenses_user_id ON expenses (user_id);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_expenses_due_date ON expenses (due_date);
    """)
    await connection.execute("""
        ALTER TABLE expenses
            ADD COLUMN IF NOT EXISTS merchant TEXT,
            ADD COLUMN IF NOT EXISTS amount DECIMAL(18, 2) DEFAULT 0.00,
            ADD COLUMN IF NOT EXISTS category TEXT,
            ADD COLUMN IF NOT EXISTS frequency TEXT,
            ADD COLUMN IF NOT EXISTS due_date DATE,
            ADD COLUMN IF NOT EXISTS recurring_flag BOOLEAN DEFAULT FALSE,
            ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'pending',
            ADD COLUMN IF NOT EXISTS raw_data JSONB,
            ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
    """)

    # ------------------------------------------------------------------
    # 5. Financial Goals
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS financial_goals (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            goal_type       TEXT NOT NULL CHECK (goal_type IN (
                'retirement', 'house', 'education', 'emergency_fund',
                'wealth_building', 'income', 'custom'
            )),
            target_amount   DECIMAL(18, 2) NOT NULL,
            current_amount  DECIMAL(18, 2) NOT NULL DEFAULT 0.00,
            target_date     DATE,
            priority        INTEGER NOT NULL DEFAULT 1 CHECK (priority BETWEEN 1 AND 10),
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_financial_goals_user_id ON financial_goals (user_id);
    """)
    await connection.execute("""
        ALTER TABLE financial_goals
            ADD COLUMN IF NOT EXISTS title TEXT,
            ADD COLUMN IF NOT EXISTS description TEXT,
            ADD COLUMN IF NOT EXISTS monthly_contribution DECIMAL(18, 2) NOT NULL DEFAULT 0.00,
            ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'on_track';
    """)

    # ------------------------------------------------------------------
    # 6. Market Data (TimescaleDB hypertable)
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS market_data (
            timestamp       TIMESTAMPTZ NOT NULL,
            symbol          TEXT NOT NULL,
            open            DECIMAL(18, 4) NOT NULL,
            high            DECIMAL(18, 4) NOT NULL,
            low             DECIMAL(18, 4) NOT NULL,
            close           DECIMAL(18, 4) NOT NULL,
            volume          BIGINT NOT NULL DEFAULT 0
        );
    """)

    # Attempt to create TimescaleDB hypertable â€” graceful fallback
    try:
        await connection.execute("""
            SELECT create_hypertable('market_data', 'timestamp',
                chunk_time_interval => INTERVAL '1 day',
                if_not_exists => TRUE
            );
        """)
        logger.info("TimescaleDB hypertable created for market_data")
    except Exception as exc:
        logger.warning(
            "TimescaleDB hypertable creation failed (non-critical, table still usable): %s",
            exc,
        )

    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_market_data_symbol ON market_data (symbol, timestamp DESC);
    """)
    await connection.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_market_data_symbol_ts ON market_data (symbol, timestamp);
    """)

    # ------------------------------------------------------------------
    # 7. News Articles
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS news_articles (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            title           TEXT NOT NULL,
            content         TEXT,
            source          TEXT NOT NULL,
            published_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            tickers         TEXT[] NOT NULL DEFAULT '{}',
            sentiment_score DECIMAL(5, 4),
            embedding_id    TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_news_articles_published ON news_articles (published_at DESC);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_news_articles_tickers ON news_articles USING GIN (tickers);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_news_articles_sentiment ON news_articles (sentiment_score);
    """)

    # ------------------------------------------------------------------
    # 8. Agent Executions (query audit log)
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS agent_executions (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         TEXT NOT NULL,
            query_id        TEXT NOT NULL,
            agent_type      TEXT NOT NULL,
            input_data      JSONB NOT NULL DEFAULT '{}',
            output          JSONB,
            latency_ms      DECIMAL(10, 2),
            status          TEXT NOT NULL DEFAULT 'completed'
                            CHECK (status IN ('pending', 'running', 'completed', 'failed')),
            error_message   TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_agent_executions_user_id ON agent_executions (user_id, created_at DESC);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_agent_executions_query_id ON agent_executions (query_id);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_agent_executions_agent_type ON agent_executions (agent_type);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_agent_executions_created ON agent_executions (created_at DESC);
    """)

    # ------------------------------------------------------------------
    # 9. Financial Documents (memory layer)
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS financial_documents (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            file_id         TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            document_type   TEXT NOT NULL CHECK (document_type IN ('bill', 'invoice', 'receipt', 'expense_sheet', 'bank_statement', 'other')),
            file_format     TEXT NOT NULL CHECK (file_format IN ('pdf', 'png', 'jpg', 'jpeg', 'csv', 'xlsx', 'txt')),
            file_path       TEXT NOT NULL,
            file_size_bytes BIGINT NOT NULL,
            upload_timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            ocr_status      TEXT DEFAULT 'pending' CHECK (ocr_status IN ('pending', 'completed', 'failed')),
            metadata        JSONB,
            extracted_data  JSONB,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_financial_documents_user_id ON financial_documents (user_id, upload_timestamp DESC);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_financial_documents_file_id ON financial_documents (file_id);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_financial_documents_type ON financial_documents (user_id, document_type);
    """)
    await connection.execute("""
        ALTER TABLE financial_documents
            ADD COLUMN IF NOT EXISTS file_hash TEXT,
            ADD COLUMN IF NOT EXISTS embedding_id TEXT,
            ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS retrieval_priority DECIMAL(6, 4) NOT NULL DEFAULT 1.0000;
    """)
    await connection.execute("""
        ALTER TABLE financial_documents
            DROP CONSTRAINT IF EXISTS financial_documents_file_format_check,
            ADD CONSTRAINT financial_documents_file_format_check
            CHECK (file_format IN ('pdf', 'png', 'jpg', 'jpeg', 'csv', 'xlsx', 'txt'));
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_financial_documents_user_priority
        ON financial_documents (user_id, retrieval_priority DESC, upload_timestamp DESC);
    """)
    await connection.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_financial_documents_user_file_hash
        ON financial_documents (user_id, file_hash)
        WHERE file_hash IS NOT NULL;
    """)

    # ------------------------------------------------------------------
    # 9a. Document Chunks (for semantic search)
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS financial_document_chunks (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id     UUID NOT NULL REFERENCES financial_documents (id) ON DELETE CASCADE,
            user_id         TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            chunk_index     INTEGER NOT NULL,
            chunk_text      TEXT NOT NULL,
            metadata        JSONB,
            embedding_id    TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_document_chunks_document_id ON financial_document_chunks (document_id);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_document_chunks_user_id ON financial_document_chunks (user_id);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_document_chunks_embedding ON financial_document_chunks (embedding_id);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_document_chunks_user_created ON financial_document_chunks (user_id, created_at DESC);
    """)
    await connection.execute("""
        ALTER TABLE financial_document_chunks
            ADD COLUMN IF NOT EXISTS checksum TEXT,
            ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS retrieval_priority DECIMAL(6, 4) NOT NULL DEFAULT 1.0000;
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_document_chunks_user_priority
        ON financial_document_chunks (user_id, retrieval_priority DESC, created_at DESC);
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_document_chunks_checksum
        ON financial_document_chunks (user_id, checksum);
    """)

    # ------------------------------------------------------------------
    # 9b. Monthly Financial Memory Summaries
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS monthly_financial_summaries (
            id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id             TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            summary_month       DATE NOT NULL,
            expense_total       DECIMAL(18, 2) NOT NULL DEFAULT 0.00,
            expense_count       INTEGER NOT NULL DEFAULT 0,
            document_count      INTEGER NOT NULL DEFAULT 0,
            category_totals     JSONB NOT NULL DEFAULT '{}',
            summary_text        TEXT NOT NULL,
            archived_at         TIMESTAMPTZ,
            retrieval_priority  DECIMAL(6, 4) NOT NULL DEFAULT 0.5000,
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_monthly_financial_summary UNIQUE (user_id, summary_month)
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_monthly_summaries_user_month
        ON monthly_financial_summaries (user_id, summary_month DESC);
    """)
    
    # Try to enable pgvector for semantic search (optional, graceful fallback)
    try:
        await connection.execute("CREATE EXTENSION IF NOT EXISTS vector;")
        # Add embedding column if pgvector is available
        await connection.execute("""
            ALTER TABLE financial_document_chunks
                ADD COLUMN IF NOT EXISTS embedding vector(1536);
        """)
        await connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_document_chunks_embedding_vector ON financial_document_chunks 
            USING ivfflat (embedding vector_cosine_ops)
            WITH (lists = 100);
        """)
        logger.info("pgvector extension enabled for semantic search")
    except Exception as exc:
        logger.debug("pgvector not available (optional): %s", exc)

    # ------------------------------------------------------------------
    # 9c. User Preferences
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS user_preferences (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            preference_key  TEXT NOT NULL,
            preference_value JSONB NOT NULL DEFAULT '{}',
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_user_preferences UNIQUE (user_id, preference_key)
        );
    """)
    await connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_user_preferences_user_id ON user_preferences (user_id);
    """)

    # ------------------------------------------------------------------
    # 10. Updated-at trigger function (applies to any table with updated_at)
    # ------------------------------------------------------------------
    await connection.execute("""
        CREATE OR REPLACE FUNCTION trigger_set_updated_at()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = NOW();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)

    # Apply triggers
    for table in ("users", "portfolios", "financial_goals", "user_preferences", "holdings", "expenses", "financial_documents", "monthly_financial_summaries"):
        trigger_name = f"trg_{table}_updated_at"
        await connection.execute(f"""
            DO $$ BEGIN
                CREATE TRIGGER {trigger_name}
                    BEFORE UPDATE ON {table}
                    FOR EACH ROW
                    EXECUTE FUNCTION trigger_set_updated_at();
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$;
        """)

    # ------------------------------------------------------------------
    # 11. Continuous aggregates for market_data (TimescaleDB feature)
    # ------------------------------------------------------------------
    try:
        await connection.execute("""
            CREATE MATERIALIZED VIEW IF NOT EXISTS market_data_daily
            WITH (timescaledb.continuous) AS
            SELECT
                time_bucket('1 day', timestamp) AS bucket,
                symbol,
                FIRST(open, timestamp)   AS open,
                MAX(high)                AS high,
                MIN(low)                 AS low,
                LAST(close, timestamp)   AS close,
                SUM(volume)              AS volume
            FROM market_data
            GROUP BY bucket, symbol
            WITH NO DATA;
        """)
        await connection.execute("""
            SELECT add_continuous_aggregate_policy('market_data_daily',
                start_offset => INTERVAL '3 days',
                end_offset   => INTERVAL '1 hour',
                schedule_interval => INTERVAL '1 hour',
                if_not_exists => TRUE
            );
        """)
        logger.info("TimescaleDB continuous aggregate created for market_data_daily")
    except Exception as exc:
        logger.warning("Continuous aggregate creation failed (non-critical): %s", exc)

    logger.info("Database schema initialization complete")


async def seed_demo_data(connection):
    """Compatibility hook retained for callers; financial demo seeding is disabled."""
    raise RuntimeError("Demo financial data seeding is disabled.")


if __name__ == "__main__":
    import asyncio

    import asyncpg

    from backend.config.settings import get_settings

    logging.basicConfig(level=logging.INFO)

    async def main() -> None:
        connection = await asyncpg.connect(get_settings().database_url)
        try:
            await init_database(connection)
        finally:
            await connection.close()

    asyncio.run(main())

