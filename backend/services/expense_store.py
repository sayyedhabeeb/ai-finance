"""
Expense Store - saves and retrieves expenses from PostgreSQL.
Standalone service, no dependency on other project services.
"""
import logging
from datetime import date, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS expenses (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(255) NOT NULL,
    merchant VARCHAR(500) DEFAULT 'Unknown',
    amount DECIMAL(12,2) DEFAULT 0.00,
    income DECIMAL(12,2) DEFAULT 0.00,
    category VARCHAR(100) DEFAULT 'general',
    date DATE DEFAULT CURRENT_DATE,
    items JSONB DEFAULT '[]'::jsonb,
    payment_method VARCHAR(100) DEFAULT 'unknown',
    raw_text TEXT DEFAULT '',
    confidence FLOAT DEFAULT 0.0,
    source VARCHAR(100) DEFAULT 'manual',
    uploaded_at TIMESTAMP DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_exp_user_date ON expenses(user_id, date DESC);
CREATE INDEX IF NOT EXISTS idx_exp_merchant ON expenses(user_id, merchant);
CREATE INDEX IF NOT EXISTS idx_exp_category ON expenses(user_id, category);
"""


async def ensure_table(db_pool) -> bool:
    """Create the expenses table if it does not already exist."""
    try:
        async with db_pool.acquire() as conn:
            await conn.execute(CREATE_TABLE_SQL)
        logger.info("Expenses table ready")
        return True
    except Exception as exc:
        logger.error("Could not create expenses table: %s", exc)
        return False


async def save_expense(db_pool, expense: dict) -> dict:
    """Save a single expense to PostgreSQL and return the saved expense."""
    try:
        import json

        async with db_pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO expenses
                    (id, user_id, merchant, amount, income, category, date,
                     items, payment_method, raw_text, confidence, source, uploaded_at)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,NOW())
                ON CONFLICT (id) DO NOTHING
                """,
                expense.get("id", ""),
                expense.get("user_id", "anonymous"),
                expense.get("merchant", "Unknown")[:500],
                float(expense.get("amount", 0)),
                float(expense.get("income", 0)),
                expense.get("category", "general"),
                expense.get("date", str(date.today())),
                json.dumps(expense.get("items", [])),
                expense.get("payment_method", "unknown"),
                expense.get("raw_text", "")[:2000],
                float(expense.get("confidence", 0)),
                expense.get("source", "manual"),
            )
        logger.info("Saved expense: %s Rs.%s", expense.get("merchant"), expense.get("amount"))
        return expense
    except Exception as exc:
        logger.error("Failed to save expense: %s", exc)
        expense["save_error"] = str(exc)
        return expense


async def search_expenses(
    db_pool,
    user_id: str,
    query: Optional[str] = None,
    category: Optional[str] = None,
    days_back: int = 90,
    limit: int = 50,
) -> list:
    """Search past expenses for a user with optional keyword and category filters."""
    try:
        import json

        since_date = date.today() - timedelta(days=days_back)
        params = [user_id, since_date]
        where_clauses = ["user_id = $1", "date >= $2"]
        param_idx = 3

        if query:
            where_clauses.append(f"(merchant ILIKE ${param_idx} OR raw_text ILIKE ${param_idx})")
            params.append(f"%{query}%")
            param_idx += 1

        if category:
            where_clauses.append(f"category = ${param_idx}")
            params.append(category)
            param_idx += 1

        params.append(limit)
        sql = f"""
            SELECT id, user_id, merchant, amount, income, category,
                   date::text, items::text, payment_method, confidence, source, uploaded_at::text
            FROM expenses
            WHERE {' AND '.join(where_clauses)}
            ORDER BY date DESC, uploaded_at DESC
            LIMIT ${param_idx}
        """

        async with db_pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)

        results = []
        for row in rows:
            exp = dict(row)
            try:
                exp["items"] = json.loads(exp.get("items", "[]"))
            except Exception:
                exp["items"] = []
            results.append(exp)

        return results
    except Exception as exc:
        logger.error("Expense search failed: %s", exc)
        return []


async def get_expense_summary(db_pool, user_id: str, days_back: int = 30) -> dict:
    """Get spending summary by category for the given period."""
    try:
        since_date = date.today() - timedelta(days=days_back)
        async with db_pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT category,
                       COUNT(*) as count,
                       SUM(amount) as total_spend,
                       SUM(income) as total_income
                FROM expenses
                WHERE user_id = $1 AND date >= $2
                GROUP BY category
                ORDER BY total_spend DESC
                """,
                user_id,
                since_date,
            )

        summary = {
            "period_days": days_back,
            "categories": [dict(row) for row in rows],
            "total_spend": sum(float(row["total_spend"] or 0) for row in rows),
            "total_income": sum(float(row["total_income"] or 0) for row in rows),
        }
        summary["net_savings"] = summary["total_income"] - summary["total_spend"]
        return summary
    except Exception as exc:
        logger.error("Summary query failed: %s", exc)
        return {
            "period_days": days_back,
            "categories": [],
            "total_spend": 0,
            "total_income": 0,
            "net_savings": 0,
        }
