"""
Pipeline scheduler using Prefect 3.x.

Defines Prefect flows for each data pipeline, configures cron-like
schedules, and handles error notifications.

Schedules:
  - Market vectors: every 15 minutes
  - News ingestion: every 1 hour
  - Cleanup: daily at 02:00 IST
  - Staleness/reindex: weekly on Sunday at 03:00 IST

Usage (development)::

    python -m pipelines.scheduled.scheduler

Usage (production / Prefect server)::

    python -m pipelines.scheduled.scheduler
    prefect worker start --pool rag-work-pool
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import smtplib
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Optional

from prefect import flow, task, get_run_logger
from prefect.tasks import exponential_backoff

from backend.config.settings import (
    DATA_RETENTION_DAYS,
    MARKET_INGEST_INTERVAL_MIN,
    NEWSAPI_KEY,
    NEWS_INGEST_INTERVAL_MIN,
    TIMESCALEDB_URL,
    WEAVIATE_URL,
)
from pipelines.prefect_flows import (
    financial_memory_maintenance_flow,
    monthly_financial_memory_summary_flow,
    portfolio_refresh_flow,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Prefect API URL (set via env var or in settings)
PREFECT_API_URL = os.environ.get(
    "PREFECT_API_URL", "http://localhost:4200/api"
)

# Notification settings
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
NOTIFICATION_EMAIL = os.environ.get("NOTIFICATION_EMAIL", "")

PGVECTOR_URL = os.environ.get(
    "PGVECTOR_URL",
    "postgresql://postgres:postgres@localhost:5432/financial_brain_rag",
)

_MARKET_SCHEDULE_MIN = max(1, min(59, int(MARKET_INGEST_INTERVAL_MIN)))
_NEWS_SCHEDULE_MIN = max(1, min(59, int(NEWS_INGEST_INTERVAL_MIN)))
_MARKET_INTERVAL = f"{_MARKET_SCHEDULE_MIN}m"
WORK_POOL_NAME = os.environ.get("PREFECT_WORK_POOL", "rag-work-pool")


# ---------------------------------------------------------------------------
# Notification helpers
# ---------------------------------------------------------------------------

def send_error_notification(
    flow_name: str,
    error_message: str,
    run_id: Optional[str] = None,
) -> None:
    """Send an email notification on pipeline failure.

    Falls back silently if SMTP is not configured.
    """
    if not SMTP_USER or not NOTIFICATION_EMAIL:
        logger.warning(
            "SMTP not configured. Skipping error notification for flow '%s'.",
            flow_name,
        )
        return

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"[ALERT] Pipeline Failure: {flow_name}"
        msg["From"] = SMTP_USER
        msg["To"] = NOTIFICATION_EMAIL

        timestamp = datetime.now(timezone.utc).isoformat()
        run_info = f"\nRun ID: {run_id}" if run_id else ""
        body = (
            f"A pipeline failure occurred:\n\n"
            f"Flow: {flow_name}\n"
            f"Timestamp (UTC): {timestamp}{run_info}\n\n"
            f"Error:\n{error_message}\n\n"
            f"Check the Prefect UI for details: {PREFECT_API_URL}"
        )
        msg.attach(MIMEText(body, "plain"))

        with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.sendmail(SMTP_USER, NOTIFICATION_EMAIL, msg.as_string())

        logger.info("Error notification sent for flow '%s'.", flow_name)
    except Exception as exc:
        logger.error("Failed to send error notification: %s", exc)


# ---------------------------------------------------------------------------
# Market Data Flow
# ---------------------------------------------------------------------------

@task(
    name="fetch_market_data",
    retries=3,
    retry_delay_seconds=exponential_backoff(backoff_factor=10),
)
def fetch_market_data_task(
    period: str = "1d",
    interval: str = _MARKET_INTERVAL,
) -> dict[str, int]:
    """Fetch latest market data for all tracked Indian symbols."""
    log = get_run_logger()
    log.info("Starting market data fetch (period=%s, interval=%s).", period, interval)

    from pipelines.market_data.ingestion import MarketDataIngestionPipeline

    pipeline = MarketDataIngestionPipeline(
        db_url=TIMESCALEDB_URL,
        adjust_prices=True,
    )
    rows = pipeline.scheduled_ingest_trading_hours(period=period)

    log.info("Market data fetch complete. Rows ingested: %d", rows)
    return {"rows_ingested": rows}


@task(name="daily_market_snapshot")
def daily_market_snapshot_task() -> dict[str, int]:
    """Take a daily snapshot of all tracked symbols at end of day."""
    log = get_run_logger()
    log.info("Taking daily market snapshot.")

    from pipelines.market_data.ingestion import MarketDataIngestionPipeline

    pipeline = MarketDataIngestionPipeline(
        db_url=TIMESCALEDB_URL,
        adjust_prices=True,
    )

    data = pipeline.fetch_all_indian_symbols(period="1d", interval="1d", parallel=True)
    rows = pipeline.bulk_ingest_to_timescaledb(data) if pipeline._engine else sum(len(df) for df in data.values())

    log.info("Daily snapshot complete. Rows: %d", rows)
    return {"rows_ingested": rows}


@flow(
    name="Market Data Ingestion",
    description="Fetches and stores market data for Indian equities during trading hours.",
    log_prints=True,
)
def market_data_flow(
    period: str = "1d",
    interval: str = _MARKET_INTERVAL,
) -> dict[str, Any]:
    """Main market data ingestion flow.

    Designed to run every 15 minutes during NSE trading hours.
    """
    result = fetch_market_data_task(period=period, interval=interval)
    return result


@task(
    name="store_market_vectors",
    retries=2,
    retry_delay_seconds=exponential_backoff(backoff_factor=30),
)
def store_market_vectors_task(period: str = "1d", interval: str = "15m") -> dict[str, int]:
    """Fetch fresh market rows and store market vectors in Weaviate."""
    from pipelines.market_data.ingestion import run_market_ingestion

    stored = run_market_ingestion(period=period, interval=interval)
    return {"stored_weaviate": stored}


@flow(
    name="market_ingestion_flow",
    description="Fetches fresh market data and stores market vectors in Weaviate.",
    log_prints=True,
)
def market_ingestion_flow(
    period: str = "1d",
    interval: str = "15m",
) -> dict[str, Any]:
    """Scheduled market vector refresh flow."""
    log = get_run_logger()
    log.info("Market ingestion started")
    try:
        result = store_market_vectors_task(period=period, interval=interval)
        stored = result.get("stored_weaviate", 0)
        log.info("Market ingestion completed. Stored %d documents", stored)
        return {"stored_weaviate": stored, "status": "success"}
    except Exception as exc:
        log.error("Market ingestion failed: %s", exc)
        send_error_notification("market_ingestion_flow", str(exc))
        return {"stored_weaviate": 0, "status": "failed", "error": str(exc)}


@flow(
    name="Daily Market Snapshot",
    description="End-of-day market data snapshot for all tracked symbols.",
    log_prints=True,
)
def daily_snapshot_flow() -> dict[str, Any]:
    """Daily EOD snapshot flow. Run at 16:00 IST."""
    return daily_market_snapshot_task()


# ---------------------------------------------------------------------------
# News Ingestion Flow
# ---------------------------------------------------------------------------

@task(
    name="fetch_newsapi",
    retries=2,
    retry_delay_seconds=exponential_backoff(backoff_factor=15),
)
def fetch_newsapi_task(queries: list[str]) -> list[dict]:
    """Fetch articles from NewsAPI."""
    from pipelines.news_ingestion.fetcher import NewsIngestionPipeline

    pipeline = NewsIngestionPipeline(
        newsapi_key=NEWSAPI_KEY,
        db_url=TIMESCALEDB_URL,
        weaviate_url=WEAVIATE_URL,
    )
    all_articles = []
    for query in queries:
        articles = pipeline.fetch_from_newsapi(query, page_size=20)
        all_articles.extend(articles)
    return all_articles


@task(
    name="fetch_rss_feeds",
    retries=2,
    retry_delay_seconds=exponential_backoff(backoff_factor=10),
)
def fetch_rss_task(feeds: list[str]) -> list[dict]:
    """Fetch articles from RSS feeds."""
    from pipelines.news_ingestion.fetcher import NewsIngestionPipeline

    pipeline = NewsIngestionPipeline(
        newsapi_key=NEWSAPI_KEY,
        db_url=TIMESCALEDB_URL,
        weaviate_url=WEAVIATE_URL,
    )
    return pipeline.fetch_from_rss(feeds=feeds, max_articles_per_feed=30)


@task(name="analyze_and_store_news")
def analyze_and_store_news_task(articles: list[dict]) -> dict[str, int]:
    """Run sentiment analysis and store articles."""
    from pipelines.common.weaviate_client import ensure_schema
    from pipelines.news_ingestion.fetcher import NewsIngestionPipeline

    ensure_schema(WEAVIATE_URL)
    pipeline = NewsIngestionPipeline(
        newsapi_key=NEWSAPI_KEY,
        db_url=TIMESCALEDB_URL,
        weaviate_url=WEAVIATE_URL,
    )
    articles = pipeline.analyze_sentiment_batch(articles)
    articles = pipeline._deduplicate_articles(articles)
    stored_db = pipeline.store_articles_db(articles)
    stored_wv = pipeline.store_articles_weaviate(articles)
    return {"analyzed": len(articles), "stored_db": stored_db, "stored_weaviate": stored_wv}


@flow(
    name="News Ingestion",
    description="Fetches financial news from NewsAPI and RSS feeds, runs sentiment analysis.",
    log_prints=True,
)
def news_ingestion_flow(
    queries: Optional[list[str]] = None,
    rss_feeds: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Main news ingestion flow.

    Runs every 30 minutes during market hours, hourly otherwise.
    """
    default_queries = [
        "Nifty 50 Sensex today",
        "RBI monetary policy",
        "Indian stock market earnings",
        "SEBI regulations",
        "India banking sector",
        "Indian IT companies",
        "Reliance TCS HDFC Bank",
    ]

    log = get_run_logger()
    log.info("News ingestion started")
    try:
        target_queries = queries or default_queries
        target_feeds = rss_feeds  # Will use defaults if None

        newsapi_articles = fetch_newsapi_task(target_queries)
        rss_articles = fetch_rss_task(target_feeds) if target_feeds else []
        all_articles = newsapi_articles + rss_articles

        if not all_articles:
            log.info("News ingestion completed. No articles fetched")
            return {"newsapi": 0, "rss": len(rss_articles), "total": 0, "analyzed": 0}

        result = analyze_and_store_news_task(all_articles)
        result["newsapi"] = len(newsapi_articles)
        result["rss"] = len(rss_articles)
        result["total"] = len(all_articles)
        log.info("News ingestion completed. Stored %d documents", result.get("stored_weaviate", 0))
        return result
    except Exception as exc:
        log.error("News ingestion failed: %s", exc)
        send_error_notification("news_ingestion_flow", str(exc))
        return {"newsapi": 0, "rss": 0, "total": 0, "analyzed": 0, "stored_weaviate": 0, "error": str(exc)}


# ---------------------------------------------------------------------------
# RAG Update Flow
# ---------------------------------------------------------------------------

@task(
    name="update_market_rag",
    retries=2,
    retry_delay_seconds=exponential_backoff(backoff_factor=30),
)
def update_market_rag_task() -> dict[str, int]:
    """Update market RAG with new research reports and filings."""
    from pipelines.common.weaviate_client import ensure_schema
    from pipelines.rag_updates.updater import RAGUpdatePipeline

    ensure_schema(WEAVIATE_URL)
    with RAGUpdatePipeline(weaviate_url=WEAVIATE_URL) as updater:
        return updater.update_market_rag()


@task(
    name="update_personal_finance_rag",
    retries=2,
    retry_delay_seconds=exponential_backoff(backoff_factor=30),
)
def update_personal_finance_rag_task() -> dict[str, int]:
    """Update personal finance RAG with new tax rules and regulations."""
    from pipelines.rag_updates.updater import RAGUpdatePipeline

    with RAGUpdatePipeline(pgvector_url=PGVECTOR_URL) as updater:
        return updater.update_personal_finance_rag()


@task(name="detect_stale_documents")
def detect_stale_task(
    collection: str = "market",
    max_age_days: int = DATA_RETENTION_DAYS,
) -> list[dict]:
    """Detect stale documents in a collection."""
    from pipelines.rag_updates.updater import RAGUpdatePipeline

    with RAGUpdatePipeline(weaviate_url=WEAVIATE_URL, pgvector_url=PGVECTOR_URL) as updater:
        return updater.detect_stale_documents(collection=collection, max_age_days=max_age_days)


@task(name="rebuild_embeddings")
def rebuild_embeddings_task(doc_ids: list[str], collection: str = "market") -> int:
    """Rebuild embeddings for specified documents."""
    from pipelines.rag_updates.updater import RAGUpdatePipeline

    with RAGUpdatePipeline(weaviate_url=WEAVIATE_URL, pgvector_url=PGVECTOR_URL) as updater:
        return updater.rebuild_embeddings(doc_ids=doc_ids, collection=collection)


@task(name="cleanup_old_documents")
def cleanup_old_documents_task(
    retention_days: int = DATA_RETENTION_DAYS,
) -> dict[str, int]:
    """Cleanup old vector documents beyond retention window."""
    from backend.services.retriever import cleanup_old_documents

    return {
        "market_preserved": cleanup_old_documents("MarketDocuments", retention_days=retention_days),
        "news_preserved": cleanup_old_documents("NewsDocuments", retention_days=retention_days),
    }


@flow(
    name="RAG Update",
    description="Daily update of RAG documents for market and personal finance.",
    log_prints=True,
)
def rag_update_flow() -> dict[str, Any]:
    """Main RAG update flow.  Run daily at 02:00 IST."""
    # Update market RAG
    market_stats = update_market_rag_task()

    # Update personal finance RAG
    pf_stats = update_personal_finance_rag_task()
    cleanup_stats = cleanup_old_documents_task(retention_days=DATA_RETENTION_DAYS)

    return {
        "market": market_stats,
        "personal_finance": pf_stats,
        "cleanup": cleanup_stats,
    }


@flow(
    name="cleanup_flow",
    description="Removes stale RAG vectors beyond the retention window.",
    log_prints=True,
)
def cleanup_flow(retention_days: int = DATA_RETENTION_DAYS) -> dict[str, Any]:
    """Daily retention cleanup flow."""
    log = get_run_logger()
    log.info("Cleanup started")
    try:
        result = cleanup_old_documents_task(retention_days=retention_days)
        log.info("Cleanup completed. market_preserved=%s news_preserved=%s", result.get("market_preserved", 0), result.get("news_preserved", 0))
        return {"status": "success", **result}
    except Exception as exc:
        log.error("Cleanup failed: %s", exc)
        send_error_notification("cleanup_flow", str(exc))
        return {"status": "failed", "market_preserved": 0, "news_preserved": 0, "error": str(exc)}


@flow(
    name="Staleness Detection and Rebuild",
    description="Weekly staleness detection and embedding rebuild.",
    log_prints=True,
)
def staleness_rebuild_flow(
    max_age_days: int = DATA_RETENTION_DAYS,
) -> dict[str, Any]:
    """Weekly flow to detect stale documents and rebuild their embeddings."""
    log = get_run_logger()
    log.info("Staleness rebuild started")
    try:
        stale_market = detect_stale_task(collection="market", max_age_days=max_age_days)
        market_rebuilt = 0
        if stale_market:
            market_ids = [d["doc_id"] for d in stale_market]
            market_rebuilt = rebuild_embeddings_task(doc_ids=market_ids, collection="market")

        stale_pf = detect_stale_task(collection="personal_finance", max_age_days=max_age_days)
        pf_rebuilt = 0
        if stale_pf:
            pf_ids = [d["doc_id"] for d in stale_pf]
            pf_rebuilt = rebuild_embeddings_task(doc_ids=pf_ids, collection="personal_finance")

        result = {
            "stale_market": len(stale_market),
            "rebuilt_market": market_rebuilt,
            "stale_personal_finance": len(stale_pf),
            "rebuilt_personal_finance": pf_rebuilt,
        }
        log.info("Staleness rebuild completed: %s", result)
        return result
    except Exception as exc:
        log.error("Staleness rebuild failed: %s", exc)
        send_error_notification("staleness_rebuild_flow", str(exc))
        return {"stale_market": 0, "rebuilt_market": 0, "stale_personal_finance": 0, "rebuilt_personal_finance": 0, "error": str(exc)}


# ---------------------------------------------------------------------------
# Master Orchestrator Flow
# ---------------------------------------------------------------------------

@flow(
    name="Master Pipeline Orchestrator",
    description="Orchestrates all data pipelines with dependency management.",
    log_prints=True,
)
def master_orchestrator_flow() -> dict[str, Any]:
    """Master flow that orchestrates all sub-flows.

    Dependencies:
    1. Market data ingestion (parallel with news)
    2. News ingestion (parallel with market data)
    3. RAG update (depends on market data completion)
    4. Staleness detection (depends on RAG update)
    """
    import asyncio

    # Run market data and news ingestion in parallel
    market_future = market_data_flow()
    news_future = news_ingestion_flow()

    # Wait for both to complete
    market_result = market_future
    news_result = news_future

    # Then run RAG update
    rag_result = rag_update_flow()

    return {
        "market_data": market_result,
        "news": news_result,
        "rag_update": rag_result,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# Schedule Builder & CLI Entry Point
# ---------------------------------------------------------------------------

class PipelineScheduler:
    """Schedules all data pipelines using Prefect.

    Provides methods to:
    - Deploy all flows to a Prefect server
    - Configure cron-like schedules
    - Set up flow dependencies

    Parameters
    ----------
    prefect_api_url : str or None
        Prefect server API URL.  Defaults to the ``PREFECT_API_URL``
        environment variable.
    """

    def __init__(
        self,
        prefect_api_url: Optional[str] = None,
    ) -> None:
        self._api_url = prefect_api_url or PREFECT_API_URL

    _MARKET_CRON = "*/15 * * * *"
    _NEWS_CRON = "0 * * * *"
    _PORTFOLIO_CRON = "*/15 * * * *"
    _CLEANUP_CRON = "0 2 * * *"
    _REINDEX_CRON = "0 3 * * 0"
    _MEMORY_CRON = "0 4 * * 0"
    _MONTHLY_SUMMARY_CRON = "0 2 1 * *"

    def get_all_flows(self) -> dict[str, Any]:
        """Return all flow objects with their configurations.

        Returns
        -------
        dict
            Mapping of flow name -> ``{flow, cron, description, tags}``.
        """
        return {
            "market_ingestion_flow": {
                "flow": market_ingestion_flow,
                "cron": self._MARKET_CRON,
                "description": "Fetch fresh market data and update Weaviate every 15 minutes",
                "tags": ["market-data", "rag", "scheduled"],
            },
            "news_ingestion_flow": {
                "flow": news_ingestion_flow,
                "cron": self._NEWS_CRON,
                "description": "Fetch GNews articles and update Weaviate every hour",
                "tags": ["news", "rag", "scheduled"],
            },
            "cleanup_flow": {
                "flow": cleanup_flow,
                "cron": self._CLEANUP_CRON,
                "description": "Daily retention cleanup for stale RAG vectors",
                "tags": ["rag", "cleanup", "daily"],
            },
            "staleness_rebuild_flow": {
                "flow": staleness_rebuild_flow,
                "cron": self._REINDEX_CRON,
                "description": "Weekly staleness detection and embedding rebuild",
                "tags": ["rag", "maintenance", "weekly"],
            },
            "refresh_portfolio_pricing_flow": {
                "flow": portfolio_refresh_flow,
                "cron": self._PORTFOLIO_CRON,
                "description": "Refresh portfolio holdings prices every 15 minutes",
                "tags": ["portfolio", "market-data", "scheduled"],
            },
            "financial_memory_maintenance_flow": {
                "flow": financial_memory_maintenance_flow,
                "cron": self._MEMORY_CRON,
                "description": "Archive, deduplicate, and refresh financial memory chunks weekly",
                "tags": ["financial-memory", "maintenance", "weekly"],
            },
            "monthly_financial_memory_summary_flow": {
                "flow": monthly_financial_memory_summary_flow,
                "cron": self._MONTHLY_SUMMARY_CRON,
                "description": "Store grounded monthly financial summaries",
                "tags": ["financial-memory", "summary", "monthly"],
            },
        }

    def deploy_all(self) -> list[dict[str, Any]]:
        """Deploy all flows to the Prefect server with schedules.

        Returns
        -------
        list[dict]
            Deployment results.
        """
        results = []
        for name, config in self.get_all_flows().items():
            try:
                deployment = self._deploy_flow(name, config)
                results.append({
                    "flow_name": name,
                    "status": "deployed",
                    "deployment_id": getattr(deployment, "id", "unknown"),
                    "cron": config["cron"],
                })
                logger.info("Deployed flow '%s' with schedule '%s'.", name, config["cron"])
            except Exception as exc:
                results.append({
                    "flow_name": name,
                    "status": "failed",
                    "error": str(exc),
                })
                logger.error("Failed to deploy flow '%s': %s", name, exc)

        return results

    def ensure_work_pool(self, name: str = WORK_POOL_NAME) -> None:
        """Create the Prefect process work pool if it does not already exist."""
        inspect_cmd = [sys.executable, "-m", "prefect", "work-pool", "inspect", name]
        create_cmd = [sys.executable, "-m", "prefect", "work-pool", "create", name, "--type", "process"]

        inspected = subprocess.run(inspect_cmd, capture_output=True, text=True)
        if inspected.returncode == 0:
            logger.info("Prefect work pool '%s' already exists.", name)
            return

        created = subprocess.run(create_cmd, capture_output=True, text=True)
        if created.returncode != 0 and "already exists" not in (created.stderr + created.stdout).lower():
            raise RuntimeError((created.stderr or created.stdout).strip())
        logger.info("Prefect work pool '%s' is ready.", name)

    def _deploy_flow(self, name: str, config: dict[str, Any]) -> Any:
        """Deploy a single flow with its schedule configuration."""
        flow_obj = config["flow"]

        self.ensure_work_pool()
        deployment = flow_obj.to_deployment(
            name=name,
            work_pool_name=WORK_POOL_NAME,
            cron=config["cron"],
            paused=False,
            tags=config.get("tags", []),
            description=config.get("description", ""),
            job_variables={"working_dir": "/app"},
        )
        return deployment.apply(work_pool_name=WORK_POOL_NAME)

    def print_schedule_summary(self) -> None:
        """Print a human-readable summary of all pipeline schedules."""
        print("\n" + "=" * 70)
        print("  AI Financial Brain - Pipeline Schedule Summary")
        print("=" * 70)
        for name, config in self.get_all_flows().items():
            print(f"\n  - {name}")
            print(f"     Schedule: {config['cron']}")
            print(f"     Tags: {', '.join(config.get('tags', []))}")
            print(f"     Description: {config.get('description', '')}")
        print("\n" + "=" * 70 + "\n")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    scheduler = PipelineScheduler()
    scheduler.print_schedule_summary()

    # Try to deploy if Prefect server is running
    try:
        results = scheduler.deploy_all()
        print("\nDeployment Results:")
        for r in results:
            status = "OK" if r["status"] == "deployed" else "FAILED"
            print(f"  {status} {r['flow_name']}: {r['status']}")
            if r["status"] == "failed":
                print(f"     Error: {r.get('error', 'Unknown')}")
    except Exception as exc:
        print(f"\nWARNING: Could not deploy to Prefect server: {exc}")
        print("   Make sure the Prefect server is running: prefect server start")
        print("   Or set PREFECT_API_URL environment variable.")
