"""
Prefect flows for AI Financial Brain automation.

Tasks:
- Portfolio pricing refresh (every 15 minutes)
- Portfolio snapshots (daily)
- Risk recalculation (daily)
- Bill reminders (daily)
"""

import hashlib
import json
import logging
import os
from datetime import datetime, timedelta
from decimal import Decimal
from prefect import flow, task
import asyncpg

logger = logging.getLogger(__name__)


@task(name="refresh_portfolio_prices")
async def refresh_portfolio_prices(db_url: str) -> dict:
    """Refresh current prices for all holdings across all users."""
    conn = await asyncpg.connect(db_url)
    
    try:
        # Get all unique symbols
        symbols = await conn.fetch("SELECT DISTINCT symbol FROM holdings WHERE quantity > 0")
        symbols = [row["symbol"] for row in symbols]
        
        if not symbols:
            return {"status": "no_symbols", "updated": 0}

        # Fetch live prices
        prices = await _fetch_live_prices(symbols)

        # Update holdings
        updated_count = 0
        for symbol, price in prices.items():
            await conn.execute(
                """
                UPDATE holdings 
                SET current_price = $1, market_value = quantity * $1, updated_at = NOW()
                WHERE symbol = $2
                """,
                Decimal(str(price)), symbol
            )
            updated_count += len(symbols)  # Approximate

        logger.info(f"Portfolio prices refreshed: {updated_count} holdings updated")
        return {"status": "success", "updated": updated_count}

    finally:
        await conn.close()


@task(name="create_portfolio_snapshots")
async def create_portfolio_snapshots(db_url: str) -> dict:
    """Create daily portfolio snapshots for all users."""
    conn = await asyncpg.connect(db_url)
    
    try:
        # Get all users with holdings
        users = await conn.fetch(
            """
            SELECT DISTINCT user_id FROM holdings WHERE quantity > 0
            """
        )

        snapshot_count = 0
        for user_row in users:
            user_id = user_row["user_id"]
            
            # Calculate portfolio value
            result = await conn.fetchrow(
                """
                SELECT 
                    SUM(market_value) as total_value,
                    COUNT(*) as holdings_count
                FROM holdings
                WHERE user_id = $1 AND quantity > 0
                """,
                user_id
            )

            total_value = result["total_value"] or Decimal("0.00")
            holdings_count = result["holdings_count"] or 0

            await conn.execute(
                """
                INSERT INTO portfolio_snapshots (id, user_id, timestamp, total_value, holdings_count)
                VALUES (gen_random_uuid(), $1, NOW(), $2, $3)
                """,
                user_id, total_value, holdings_count
            )
            snapshot_count += 1

        logger.info(f"Portfolio snapshots created: {snapshot_count} snapshots")
        return {"status": "success", "snapshots_created": snapshot_count}

    finally:
        await conn.close()


@task(name="recalculate_risk")
async def recalculate_risk(db_url: str) -> dict:
    """Recalculate risk metrics for all portfolios."""
    # This would integrate with the RiskAnalyzer service
    logger.info("Risk recalculation task started")
    return {"status": "success", "portfolios_analyzed": 0}


@task(name="send_bill_reminders")
async def send_bill_reminders(db_url: str) -> dict:
    """Send reminders for upcoming bills."""
    conn = await asyncpg.connect(db_url)
    
    try:
        tomorrow = (datetime.now() + timedelta(days=1)).date()
        
        # Get upcoming bills
        upcoming = await conn.fetch(
            """
            SELECT id, user_id, merchant, amount, due_date
            FROM expenses
            WHERE due_date = $1 AND status = 'pending'
            """,
            tomorrow
        )

        reminder_count = len(upcoming)
        
        # In production, would send email/SMS notifications here
        for bill in upcoming:
            logger.info(
                f"Bill reminder: {bill['user_id']} - {bill['merchant']} "
                f"₹{bill['amount']} due {bill['due_date']}"
            )

        return {"status": "success", "reminders_sent": reminder_count}

    finally:
        await conn.close()


async def _fetch_live_prices(symbols: list) -> dict:
    """Fetch live prices for symbols from Polygon."""
    from backend.services.market_data_provider import get_market_data_provider

    prices = {}
    provider = get_market_data_provider()
    for symbol in symbols:
        quote = provider.get_quote(symbol)
        if quote and quote.get("price") is not None:
            prices[symbol] = float(quote["price"])
    return prices


@flow(name="portfolio_refresh_flow", description="Refresh portfolio prices and metrics")
async def portfolio_refresh_flow(db_url: str = os.getenv("DATABASE_URL", "")):
    """Main flow: refresh portfolio prices every 15 minutes."""
    result = await refresh_portfolio_prices(db_url)
    return result


@flow(name="daily_portfolio_maintenance", description="Daily portfolio maintenance tasks")
async def daily_portfolio_maintenance_flow(db_url: str = os.getenv("DATABASE_URL", "")):
    """Main flow: daily maintenance (snapshots, reminders, risk recalc)."""
    snapshots = await create_portfolio_snapshots(db_url)
    reminders = await send_bill_reminders(db_url)
    risk = await recalculate_risk(db_url)
    
    return {
        "snapshots": snapshots,
        "reminders": reminders,
        "risk": risk,
    }


# ────────────────────────────────────────────────────────────────
# Financial Document Memory Automation Tasks
# ────────────────────────────────────────────────────────────────


@task(name="index_pending_documents")
async def index_pending_documents(db_url: str) -> dict:
    """Index newly uploaded documents in Weaviate for semantic search."""
    conn = await asyncpg.connect(db_url)
    
    try:
        pending_chunks = await conn.fetch(
            """
            SELECT fdc.id, fdc.document_id, fdc.user_id, fdc.chunk_text,
                   fdc.metadata, fdc.checksum, fdc.retrieval_priority,
                   fd.file_id, fd.document_type, fd.upload_timestamp
            FROM financial_document_chunks fdc
            JOIN financial_documents fd ON fd.id = fdc.document_id
            WHERE fdc.embedding_id IS NULL
              AND fdc.archived_at IS NULL
              AND fd.ocr_status = 'completed'
            LIMIT 100
            """
        )
        
        indexed_count = 0
        failed_count = 0
        from backend.rag.financial.weaviate_client import FinancialWeaviateClient

        with FinancialWeaviateClient() as weaviate:
            for chunk in pending_chunks:
                try:
                    checksum = chunk["checksum"] or hashlib.sha256(
                        chunk["chunk_text"].encode("utf-8")
                    ).hexdigest()
                    raw_metadata = chunk["metadata"] or {}
                    if isinstance(raw_metadata, str):
                        metadata = json.loads(raw_metadata)
                    else:
                        metadata = dict(raw_metadata)
                    metadata.update(
                        {
                            "file_id": chunk["file_id"],
                            "document_type": chunk["document_type"],
                            "document_date": chunk["upload_timestamp"].date().isoformat(),
                            "checksum": checksum,
                            "retrieval_priority": float(chunk["retrieval_priority"] or 1.0),
                        }
                    )
                    weaviate.insert_chunk(
                        user_id=chunk["user_id"],
                        document_id=str(chunk["document_id"]),
                        chunk_id=str(chunk["id"]),
                        text=chunk["chunk_text"],
                        metadata=metadata,
                    )
                    await conn.execute(
                        """
                        UPDATE financial_document_chunks
                        SET embedding_id = $1, checksum = $2
                        WHERE id = $3
                        """,
                        str(chunk["id"]),
                        checksum,
                        chunk["id"],
                    )
                    indexed_count += 1
                except Exception:
                    failed_count += 1
                    logger.exception("Failed to index chunk %s", chunk["id"])

        await conn.execute(
            """
            UPDATE financial_documents fd
            SET embedding_id = fd.id::text
            WHERE fd.embedding_id IS NULL
              AND NOT EXISTS (
                  SELECT 1 FROM financial_document_chunks fdc
                  WHERE fdc.document_id = fd.id AND fdc.embedding_id IS NULL
              )
            """
        )
        
        status = "success" if failed_count == 0 else "partial_failure"
        logger.info("Indexed %s financial chunks; failed=%s", indexed_count, failed_count)
        return {"status": status, "indexed": indexed_count, "failed": failed_count}
        
    except Exception as exc:
        logger.exception("Document indexing failed")
        return {"status": "error", "error": str(exc)}
    finally:
        await conn.close()


@task(name="cleanup_old_documents")
async def cleanup_old_documents(db_url: str, retention_days: int = 365) -> dict:
    """Archive old financial documents and lower their retrieval priority."""
    conn = await asyncpg.connect(db_url)
    
    try:
        cutoff_date = datetime.now() - timedelta(days=retention_days)
        result = await conn.execute(
            """
            UPDATE financial_documents
            SET archived_at = COALESCE(archived_at, NOW()), retrieval_priority = 0.25
            WHERE upload_timestamp < $1 AND archived_at IS NULL
            """,
            cutoff_date
        )
        await conn.execute(
            """
            UPDATE financial_document_chunks fdc
            SET archived_at = COALESCE(fdc.archived_at, NOW()), retrieval_priority = 0.25
            FROM financial_documents fd
            WHERE fdc.document_id = fd.id AND fd.archived_at IS NOT NULL
            """
        )
        archived_count = int(result.split()[-1])
        logger.info("Archived %s old documents older than %s days", archived_count, retention_days)
        return {"status": "success", "archived": archived_count}
        
    except Exception as exc:
        logger.exception("Document cleanup failed")
        return {"status": "error", "error": str(exc)}
    finally:
        await conn.close()


@task(name="generate_document_summary")
async def generate_document_summary(db_url: str) -> dict:
    """Generate monthly financial document summary for all users."""
    conn = await asyncpg.connect(db_url)
    
    try:
        from datetime import datetime
        
        current_month = datetime.now().strftime("%Y-%m")
        
        # Get all users
        users = await conn.fetch("SELECT DISTINCT user_id FROM financial_documents")
        
        summary_count = 0
        
        for user_row in users:
            user_id = user_row['user_id']
            
            try:
                # Get this month's documents
                month_docs = await conn.fetch(
                    """
                    SELECT COUNT(*) as count, SUM((extracted_data->>'amount')::numeric) as total_amount
                    FROM financial_documents
                    WHERE user_id = $1 AND to_char(upload_timestamp, 'YYYY-MM') = $2
                    """,
                    user_id, current_month
                )
                
                if month_docs and month_docs[0]['count'] > 0:
                    summary_count += 1
                    logger.info(
                        f"User {user_id}: {month_docs[0]['count']} documents, "
                        f"₹{month_docs[0]['total_amount']} in {current_month}"
                    )
            except Exception:
                logger.exception("Failed to summarize documents for user %s", user_id)
        
        logger.info(f"Generated summaries for {summary_count} users")
        return {"status": "success", "users_summarized": summary_count}
        
    except Exception as exc:
        logger.exception("Summary generation failed")
        return {"status": "error", "error": str(exc)}
    finally:
        await conn.close()


@task(name="store_monthly_financial_summaries")
async def store_monthly_financial_summaries(db_url: str) -> dict:
    """Store grounded monthly expense and document summaries."""
    conn = await asyncpg.connect(db_url)
    try:
        month_start = datetime.now().date().replace(day=1)
        if month_start.month == 12:
            month_end = month_start.replace(year=month_start.year + 1, month=1)
        else:
            month_end = month_start.replace(month=month_start.month + 1)

        users = await conn.fetch(
            """
            SELECT DISTINCT user_id FROM expenses
            UNION
            SELECT DISTINCT user_id FROM financial_documents
            """
        )
        summary_count = 0
        for user_row in users:
            user_id = user_row["user_id"]
            document_count = await conn.fetchval(
                """
                SELECT COUNT(*) FROM financial_documents
                WHERE user_id = $1 AND upload_timestamp >= $2 AND upload_timestamp < $3
                """,
                user_id,
                month_start,
                month_end,
            )
            category_rows = await conn.fetch(
                """
                SELECT COALESCE(category, 'Uncategorized') AS category,
                       COALESCE(SUM(amount), 0) AS total
                FROM expenses
                WHERE user_id = $1 AND created_at >= $2 AND created_at < $3
                GROUP BY COALESCE(category, 'Uncategorized')
                ORDER BY total DESC
                """,
                user_id,
                month_start,
                month_end,
            )
            categories = {row["category"]: float(row["total"]) for row in category_rows}
            expense_total = sum(categories.values())
            expense_count = await conn.fetchval(
                """
                SELECT COUNT(*) FROM expenses
                WHERE user_id = $1 AND created_at >= $2 AND created_at < $3
                """,
                user_id,
                month_start,
                month_end,
            )
            lines = [f"{month_start.strftime('%B %Y')} Summary:"]
            lines.extend(f"{category} Rs.{amount:,.2f}" for category, amount in categories.items())
            lines.append(f"Uploaded reports {int(document_count or 0)}")
            await conn.execute(
                """
                INSERT INTO monthly_financial_summaries (
                    id, user_id, summary_month, expense_total, expense_count,
                    document_count, category_totals, summary_text
                )
                VALUES (gen_random_uuid(), $1, $2, $3, $4, $5, $6::jsonb, $7)
                ON CONFLICT (user_id, summary_month) DO UPDATE
                SET expense_total = EXCLUDED.expense_total,
                    expense_count = EXCLUDED.expense_count,
                    document_count = EXCLUDED.document_count,
                    category_totals = EXCLUDED.category_totals,
                    summary_text = EXCLUDED.summary_text,
                    updated_at = NOW()
                """,
                user_id,
                month_start,
                Decimal(str(expense_total)),
                int(expense_count or 0),
                int(document_count or 0),
                json.dumps(categories),
                "\n".join(lines),
            )
            summary_count += 1
        logger.info("Stored %s monthly financial summaries", summary_count)
        return {"status": "success", "users_summarized": summary_count}
    finally:
        await conn.close()


@task(name="deduplicate_financial_chunks")
async def deduplicate_financial_chunks(db_url: str) -> dict:
    """Archive repeated chunks while preserving their historical records."""
    conn = await asyncpg.connect(db_url)
    try:
        rows = await conn.fetch(
            "SELECT id, chunk_text FROM financial_document_chunks WHERE checksum IS NULL"
        )
        for row in rows:
            await conn.execute(
                "UPDATE financial_document_chunks SET checksum = $1 WHERE id = $2",
                hashlib.sha256(row["chunk_text"].encode("utf-8")).hexdigest(),
                row["id"],
            )
        result = await conn.execute(
            """
            WITH ranked AS (
                SELECT id, ROW_NUMBER() OVER (
                    PARTITION BY user_id, checksum ORDER BY created_at DESC, id DESC
                ) AS row_num
                FROM financial_document_chunks
                WHERE checksum IS NOT NULL
            )
            UPDATE financial_document_chunks fdc
            SET archived_at = COALESCE(fdc.archived_at, NOW()), retrieval_priority = 0.10
            FROM ranked
            WHERE fdc.id = ranked.id AND ranked.row_num > 1 AND fdc.archived_at IS NULL
            """
        )
        archived_count = int(result.split()[-1])
        logger.info("Archived %s duplicate financial chunks", archived_count)
        return {"status": "success", "archived_duplicates": archived_count}
    finally:
        await conn.close()


@flow(name="financial_memory_maintenance", description="Daily financial document memory maintenance")
async def financial_memory_maintenance_flow(db_url: str = os.getenv("DATABASE_URL", "")):
    """Main flow: daily financial document maintenance and indexing."""
    indexing = await index_pending_documents(db_url)
    cleanup = await cleanup_old_documents(db_url, retention_days=365)
    deduplication = await deduplicate_financial_chunks(db_url)
    
    return {
        "indexing": indexing,
        "cleanup": cleanup,
        "deduplication": deduplication,
    }


@flow(name="monthly_financial_memory_summary", description="Store monthly financial memory summaries")
async def monthly_financial_memory_summary_flow(db_url: str = os.getenv("DATABASE_URL", "")):
    return await store_monthly_financial_summaries(db_url)


if __name__ == "__main__":
    import asyncio
    db_url = os.getenv("DATABASE_URL")
    
    # Run portfolio refresh
    asyncio.run(portfolio_refresh_flow(db_url))
    
    # Run daily maintenance
    asyncio.run(daily_portfolio_maintenance_flow(db_url))
    
    # Run financial memory maintenance
    asyncio.run(financial_memory_maintenance_flow(db_url))
