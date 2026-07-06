"""
Market data ingestion pipeline.

Fetches OHLCV aggregate data from Polygon.io, applies cleaning / adjustment logic, and bulk-writes into TimescaleDB.

Typical usage::

    pipeline = MarketDataIngestionPipeline()
    df = pipeline.fetch_stock_data("AAPL", period="1y")
    pipeline.bulk_ingest_to_timescaledb({"AAPL": df})
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Popular market symbols tracked by default
# ---------------------------------------------------------------------------

INDIAN_MARKET_SYMBOLS: list[str] = [
    "AAPL",
    "MSFT",
    "GOOGL",
    "NVDA",
    "TSLA",
    "AMD",
    "META",
    "AMZN",
    "JPM",
    "V",
    "UNH",
    "XOM",
    "SPY",
    "QQQ",
]

# Sector mapping for default tracked symbols
_SYMBOL_SECTOR_MAP: dict[str, str] = {
    "AAPL": "TECHNOLOGY",
    "MSFT": "TECHNOLOGY",
    "GOOGL": "COMMUNICATION_SERVICES",
    "NVDA": "TECHNOLOGY",
    "TSLA": "CONSUMER_DISCRETIONARY",
    "AMD": "TECHNOLOGY",
    "META": "COMMUNICATION_SERVICES",
    "AMZN": "CONSUMER_DISCRETIONARY",
    "JPM": "FINANCIALS",
    "V": "FINANCIALS",
    "UNH": "HEALTHCARE",
    "XOM": "ENERGY",
    "SPY": "ETF",
    "QQQ": "ETF",
}


class MarketDataIngestionPipeline:
    """Ingests market data from Polygon.io.

    Provides methods for fetching single and multiple stock OHLCV data,
    cleaning/normalising it, and bulk-inserting into TimescaleDB.

    Parameters
    ----------
    db_url : str or None
        PostgreSQL / TimescaleDB connection string.  If *None*, writes
        are disabled and data is returned in-memory only.
    adjust_prices : bool
        Whether to adjust for splits and dividends (default ``True``).
    """

    def __init__(
        self,
        db_url: Optional[str] = None,
        adjust_prices: bool = True,
    ) -> None:
        self._db_url = db_url
        self._adjust_prices = adjust_prices
        self._engine = None
        if db_url:
            self._init_db_engine(db_url)

    # ------------------------------------------------------------------
    # Database helpers
    # ------------------------------------------------------------------

    def _init_db_engine(self, db_url: str) -> None:
        """Create a SQLAlchemy engine for TimescaleDB."""
        try:
            from sqlalchemy import create_engine

            self._engine = create_engine(
                db_url,
                pool_size=10,
                max_overflow=20,
                pool_recycle=3600,
                pool_pre_ping=True,
            )
            logger.info("TimescaleDB engine initialised.")
        except Exception as exc:
            logger.error("Failed to initialise DB engine: %s", exc)
            self._engine = None

    def _ensure_market_data_table(self) -> None:
        """Create the ``market_data`` hypertable if it does not exist."""
        if self._engine is None:
            return
        create_sql = """
        CREATE TABLE IF NOT EXISTS market_data (
            symbol    TEXT        NOT NULL,
            timestamp TIMESTAMPTZ NOT NULL,
            open      DOUBLE PRECISION,
            high      DOUBLE PRECISION,
            low       DOUBLE PRECISION,
            close     DOUBLE PRECISION,
            volume    BIGINT,
            adj_close DOUBLE PRECISION,
            sector    TEXT,
            source    TEXT        DEFAULT 'polygon',
            CONSTRAINT pk_market_data PRIMARY KEY (symbol, timestamp)
        );

        SELECT create_hypertable('market_data', 'timestamp',
            if_not_exists => TRUE, migrate_data => TRUE);
        """
        try:
            with self._engine.begin() as conn:
                # Create basic table first (TimescaleDB extension may need the table)
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS market_data (
                        symbol    TEXT        NOT NULL,
                        timestamp TIMESTAMPTZ NOT NULL,
                        open      DOUBLE PRECISION,
                        high      DOUBLE PRECISION,
                        low       DOUBLE PRECISION,
                        close     DOUBLE PRECISION,
                        volume    BIGINT,
                        adj_close DOUBLE PRECISION,
                        sector    TEXT,
                        source    TEXT        DEFAULT 'polygon',
                        CONSTRAINT pk_market_data PRIMARY KEY (symbol, timestamp)
                    );
                    """
                )
                # Try to convert to hypertable (ignores if already done)
                try:
                    conn.execute(
                        "SELECT create_hypertable('market_data', 'timestamp', "
                        "if_not_exists => TRUE, migrate_data => TRUE);"
                    )
                except Exception:
                    pass  # Already a hypertable or extension not loaded
            logger.info("market_data table ready.")
        except Exception as exc:
            logger.error("Failed to create market_data table: %s", exc)

    # ------------------------------------------------------------------
    # Data fetching
    # ------------------------------------------------------------------

    def fetch_stock_data(
        self,
        symbol: str,
        period: str = "1y",
        interval: str = "1d",
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch OHLCV data for a single stock symbol via Polygon.

        Parameters
        ----------
        symbol : str
            Market ticker symbol (e.g. ``"AAPL"``).
        period : str
            Data period: ``"1d"``, ``"5d"``, ``"1mo"``, ``"3mo"``,
            ``"6mo"``, ``"1y"``, ``"2y"``, ``"5y"``, ``"10y"``,
            ``"ytd"``, ``"max"``.  Ignored when *start* is provided.
        interval : str
            Data interval: ``"1m"``, ``"2m"``, ``"5m"``, ``"15m"``,
            ``"30m"``, ``"60m"``, ``"90m"``, ``"1h"``, ``"1d"``,
            ``"5d"``, ``"1wk"``, ``"1mo"``, ``"3mo"``.
        start : str or None
            Start date (``YYYY-MM-DD``).  Overrides *period*.
        end : str or None
            End date (``YYYY-MM-DD``).  Defaults to today.

        Returns
        -------
        pd.DataFrame
            DataFrame with columns ``[Open, High, Low, Close, Volume]``
            and a timezone-aware ``DatetimeIndex``.  May include
            ``Adj Close`` if prices are adjusted.

        Raises
        ------
        RuntimeError
            If Polygon fails to return data after retries.
        """
        from backend.services.market_data_provider import (
            get_market_data_provider,
            interval_to_polygon,
            period_to_date_range,
        )

        provider = get_market_data_provider()
        if start:
            from_date = start
            to_date = end or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        else:
            from_date, to_date = period_to_date_range(period)
        multiplier, timespan = interval_to_polygon(interval)

        bars = provider.get_historical_aggregates(
            symbol,
            start=from_date,
            end=to_date,
            multiplier=multiplier,
            timespan=timespan,
        )
        if not bars:
            raise RuntimeError(f"Failed to fetch data for {symbol} from Polygon")

        df = pd.DataFrame(bars)
        df = self._clean_stock_data(df, symbol)
        logger.info(
            "Fetched %d rows for %s [%s] from Polygon.",
            len(df),
            symbol,
            interval,
        )
        return df
    def fetch_from_polygon(
        self,
        symbol: str,
        start_date: str,
        end_date: Optional[str] = None,
        interval: str = "1d",
    ) -> pd.DataFrame:
        """Compatibility wrapper for callers that need explicit date bounds."""
        return self.fetch_stock_data(
            symbol,
            interval=interval,
            start=start_date,
            end=end_date,
        )

    def fetch_multiple_stocks(
        self,
        symbols: list[str],
        period: str = "1y",
        interval: str = "1d",
        start: Optional[str] = None,
        end: Optional[str] = None,
        parallel: bool = True,
        max_workers: int = 5,
    ) -> dict[str, pd.DataFrame]:
        """Fetch data for multiple symbols, optionally in parallel.

        Parameters
        ----------
        symbols : list[str]
            Market ticker symbols.
        period, interval, start, end :
            Passed to :meth:`fetch_stock_data`.
        parallel : bool
            Use thread pool for concurrent requests.
        max_workers : int
            Max threads when *parallel* is ``True``.

        Returns
        -------
        dict[str, pd.DataFrame]
            Mapping of symbol -> cleaned OHLCV DataFrame.
        """
        results: dict[str, pd.DataFrame] = {}

        if not parallel or len(symbols) <= 1:
            for sym in symbols:
                try:
                    results[sym] = self.fetch_stock_data(
                        sym, period=period, interval=interval, start=start, end=end
                    )
                except Exception as exc:
                    logger.error("Failed to fetch %s: %s", sym, exc)
            return results

        from concurrent.futures import ThreadPoolExecutor, as_completed

        def _fetch_one(sym: str) -> tuple[str, Optional[pd.DataFrame]]:
            try:
                return sym, self.fetch_stock_data(
                    sym, period=period, interval=interval, start=start, end=end
                )
            except Exception as exc:
                logger.error("Failed to fetch %s: %s", sym, exc)
                return sym, None

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(_fetch_one, sym): sym for sym in symbols}
            for future in as_completed(futures):
                sym, df = future.result()
                if df is not None:
                    results[sym] = df

        logger.info(
            "Fetched data for %d/%d symbols.", len(results), len(symbols)
        )
        return results

    # ------------------------------------------------------------------
    # Data cleaning
    # ------------------------------------------------------------------

    def _clean_stock_data(self, df: pd.DataFrame, symbol: str) -> pd.DataFrame:
        """Clean and normalise a raw OHLCV DataFrame.

        Steps:
        1. Ensure timezone-aware DatetimeIndex.
        2. Strip whitespace from column names.
        3. Forward-fill small gaps, drop large gaps (> 5 consecutive NaNs).
        4. Remove rows where all OHLCV values are NaN.
        5. Clamp negative prices/volumes to 0.
        6. Add symbol and sector metadata columns.
        7. Detect and flag potential corporate actions (split/dividend)
           by checking for > 20 % single-day price moves.
        """
        if df.empty:
            return df

        # 1. Timezone-aware index
        if df.index.tz is None:
            df.index = df.index.tz_localize("Asia/Kolkata")
        else:
            df.index = df.index.tz_convert("Asia/Kolkata")

        # 2. Column names
        df.columns = [c.strip() for c in df.columns]

        # 3. Handle missing values
        ohlcv_cols = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in df.columns]
        if ohlcv_cols:
            # Forward-fill up to 3 consecutive NaN rows (weekends/holidays)
            df[ohlcv_cols] = df[ohlcv_cols].ffill(limit=3)
            # Back-fill up to 1 row
            df[ohlcv_cols] = df[ohlcv_cols].bfill(limit=1)
            # Drop rows where Close is still NaN
            df = df.dropna(subset=["Close"] if "Close" in df.columns else [])

        # 4. Remove entirely empty rows
        df = df.dropna(how="all")

        # 5. Clamp negatives
        for col in ["Open", "High", "Low", "Close", "Adj Close", "Volume"]:
            if col in df.columns:
                df[col] = df[col].clip(lower=0)

        # Ensure High >= Low (correct data errors)
        if "High" in df.columns and "Low" in df.columns:
            mask = df["High"] < df["Low"]
            if mask.any():
                logger.warning(
                    "Correcting %d rows where High < Low for %s.", mask.sum(), symbol
                )
                df.loc[mask, ["High", "Low"]] = df.loc[mask, ["Low", "High"]].values

        # 6. Metadata columns
        df["Symbol"] = symbol
        df["Sector"] = _SYMBOL_SECTOR_MAP.get(symbol, "UNKNOWN")
        df["Source"] = "polygon"

        # 7. Corporate action detection flag
        if "Close" in df.columns:
            pct_change = df["Close"].pct_change().abs()
            df["CorporateActionFlag"] = (pct_change > 0.20).astype(int)

        # Reset index to column for DB insertion
        df = df.reset_index()
        df.rename(columns={"index": "timestamp", "Date": "timestamp"}, inplace=True)
        if "timestamp" not in df.columns and df.columns[0] not in ohlcv_cols:
            df.rename(columns={df.columns[0]: "timestamp"}, inplace=True)

        return df

    # ------------------------------------------------------------------
    # Bulk ingestion to TimescaleDB
    # ------------------------------------------------------------------

    def bulk_ingest_to_timescaledb(self, data: dict[str, pd.DataFrame]) -> int:
        """Write multiple symbol DataFrames into TimescaleDB.

        Uses upsert (``INSERT … ON CONFLICT``) so that re-ingesting
 overlapping date ranges is safe.

        Parameters
        ----------
        data : dict[str, pd.DataFrame]
            Mapping of symbol -> OHLCV DataFrame.

        Returns
        -------
        int
            Total number of rows successfully inserted/upserted.
        """
        if self._engine is None:
            logger.error("No database connection. Set db_url when initialising.")
            return 0

        self._ensure_market_data_table()

        total_rows = 0
        for symbol, df in data.items():
            rows = self._upsert_symbol(symbol, df)
            total_rows += rows

        logger.info("Bulk ingest complete: %d total rows for %d symbols.", total_rows, len(data))
        return total_rows

    def _upsert_symbol(self, symbol: str, df: pd.DataFrame) -> int:
        """Upsert a single symbol's DataFrame into ``market_data``."""
        if df.empty:
            return 0

        try:
            # Normalise column names for DB
            col_map = {
                "timestamp": "timestamp",
                "Timestamp": "timestamp",
                "Date": "timestamp",
                "Open": "open",
                "High": "high",
                "Low": "low",
                "Close": "close",
                "Volume": "volume",
                "Adj Close": "adj_close",
                "Sector": "sector",
                "Source": "source",
            }
            db_df = df.rename(columns={k: v for k, v in col_map.items() if k in df.columns})

            # Ensure required columns
            if "symbol" not in db_df.columns:
                db_df["symbol"] = symbol
            if "sector" not in db_df.columns:
                db_df["sector"] = _SYMBOL_SECTOR_MAP.get(symbol, "UNKNOWN")
            if "source" not in db_df.columns:
                db_df["source"] = "polygon"

            # Convert timestamp to datetime
            if "timestamp" in db_df.columns:
                db_df["timestamp"] = pd.to_datetime(db_df["timestamp"], utc=True)

            # Select only the columns we need
            target_cols = [
                "symbol", "timestamp", "open", "high", "low", "close",
                "volume", "adj_close", "sector", "source",
            ]
            available_cols = [c for c in target_cols if c in db_df.columns]
            db_df = db_df[available_cols]

            # Drop fully duplicate rows
            db_df = db_df.drop_duplicates(subset=["symbol", "timestamp"], keep="last")

            # Upsert using pandas to_sql with a temp table approach
            with self._engine.begin() as conn:
                # Write to temp table
                temp_table = f"temp_market_data_{symbol.replace('.', '_').lower()}"
                db_df.to_sql(temp_table, conn, if_exists="replace", index=False)

                # Upsert from temp table
                merge_sql = f"""
                INSERT INTO market_data (symbol, timestamp, open, high, low, close,
                                         volume, adj_close, sector, source)
                SELECT symbol, timestamp, open, high, low, close,
                       volume, adj_close, sector, source
                FROM {temp_table}
                ON CONFLICT (symbol, timestamp) DO UPDATE SET
                    open      = EXCLUDED.open,
                    high      = EXCLUDED.high,
                    low       = EXCLUDED.low,
                    close     = EXCLUDED.close,
                    volume    = EXCLUDED.volume,
                    adj_close = EXCLUDED.adj_close,
                    sector    = EXCLUDED.sector,
                    source    = EXCLUDED.source;
                """
                conn.execute(merge_sql)

                # Drop temp table
                conn.execute(f"DROP TABLE IF EXISTS {temp_table};")

            n_rows = len(db_df)
            logger.info("Upserted %d rows for %s.", n_rows, symbol)
            return n_rows

        except Exception as exc:
            logger.error("Failed to upsert %s: %s", symbol, exc)
            return 0

    # ------------------------------------------------------------------
    # Convenience: fetch latest data for all tracked symbols
    # ------------------------------------------------------------------

    def fetch_all_indian_symbols(
        self,
        period: str = "1y",
        interval: str = "1d",
        parallel: bool = True,
    ) -> dict[str, pd.DataFrame]:
        """Fetch data for all symbols in :data:`INDIAN_MARKET_SYMBOLS`.

        Returns
        -------
        dict[str, pd.DataFrame]
            Mapping of symbol -> OHLCV DataFrame.
        """
        return self.fetch_multiple_stocks(
            symbols=INDIAN_MARKET_SYMBOLS,
            period=period,
            interval=interval,
            parallel=parallel,
        )

    # ------------------------------------------------------------------
    # Scheduled ingestion helpers (used by PipelineScheduler)
    # ------------------------------------------------------------------

    def scheduled_ingest_trading_hours(self, period: str = "1d") -> int:
        """Ingest recent Polygon aggregate rows for all tracked symbols."""
        data = self.fetch_all_indian_symbols(period=period, interval="15m", parallel=True)
        if self._engine:
            return self.bulk_ingest_to_timescaledb(data)
        return sum(len(df) for df in data.values())

    def historical_backfill(
        self,
        symbols: Optional[list[str]] = None,
        start_date: str = "2020-01-01",
        end_date: Optional[str] = None,
    ) -> int:
        """Backfill historical data for specified symbols.

        Parameters
        ----------
        symbols : list[str] or None
            Symbols to backfill.  Defaults to :data:`INDIAN_MARKET_SYMBOLS`.
        start_date : str
            Start date in ``YYYY-MM-DD`` format.
        end_date : str or None
            End date.  Defaults to today.

        Returns
        -------
        int
            Total rows inserted.
        """
        target_symbols = symbols or INDIAN_MARKET_SYMBOLS
        data = self.fetch_multiple_stocks(
            symbols=target_symbols,
            start=start_date,
            end=end_date,
            parallel=True,
        )
        if self._engine:
            return self.bulk_ingest_to_timescaledb(data)
        return sum(len(df) for df in data.values())


def _market_row_to_text(symbol: str, row: pd.Series) -> str:
    timestamp = pd.to_datetime(row.get("timestamp", ""), errors="coerce")
    date_text = timestamp.strftime("%Y-%m-%d %H:%M %Z") if not pd.isna(timestamp) else ""
    open_price = _safe_float(row.get("Open"))
    high_price = _safe_float(row.get("High"))
    low_price = _safe_float(row.get("Low"))
    close_price = _safe_float(row.get("Close"))
    volume = _safe_float(row.get("Volume"))
    sector = str(row.get("Sector", "UNKNOWN"))
    intraday_change = None
    if open_price and close_price:
        intraday_change = ((close_price - open_price) / open_price) * 100
    direction = "flat"
    if intraday_change is not None and intraday_change > 0.25:
        direction = "upward"
    elif intraday_change is not None and intraday_change < -0.25:
        direction = "downward"
    change_text = f"{intraday_change:.2f}% move from open" if intraday_change is not None else "unknown intraday move"
    return (
        f"{symbol} closed at {close_price:.2f} INR on {date_text} with a {change_text}. "
        f"The session traded between {low_price:.2f} and {high_price:.2f} INR after opening at "
        f"{open_price:.2f} INR, with volume {volume:.0f}. "
        f"Market momentum was {direction} for the {sector} sector."
    )


def _safe_float(value: Any) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0.0
    if np.isnan(parsed) or np.isinf(parsed):
        return 0.0
    return parsed


def _market_doc_id(symbol: str, timestamp: pd.Timestamp, content: str) -> str:
    timestamp_text = timestamp.isoformat() if not pd.isna(timestamp) else ""
    digest = hashlib.sha256(f"{symbol}:{timestamp_text}:{content}".encode("utf-8")).hexdigest()
    return f"market:{digest}"


def run_market_ingestion(
    symbols: Optional[list[str]] = None,
    period: str = "5d",
    interval: str = "1d",
) -> int:
    """Manual runner that fetches market rows and ingests them into Weaviate."""
    from backend.config.settings import WEAVIATE_URL
    from backend.rag.embeddings.embedder import EmbeddingService
    from backend.rag.market.ingestion_pipeline import MarketDocumentIngestionPipeline
    from backend.rag.market.weaviate_client import MarketWeaviateClient

    market_pipeline = MarketDataIngestionPipeline()
    data = market_pipeline.fetch_multiple_stocks(
        symbols=symbols or INDIAN_MARKET_SYMBOLS,
        period=period,
        interval=interval,
        parallel=True,
    )
    fetched_rows = sum(len(df) for df in data.values() if df is not None and not df.empty)
    logger.info("Fetched %d market rows for RAG ingestion.", fetched_rows)
    if fetched_rows == 0:
        raise RuntimeError("Market ingestion fetched 0 rows; aborting vector storage.")

    total_chunks = 0
    generated_docs = 0
    with MarketWeaviateClient(weaviate_url=WEAVIATE_URL) as wv:
        wv.ensure_collections_exist()
        rag_pipeline = MarketDocumentIngestionPipeline(
            weaviate_client=wv,
            embedder=EmbeddingService(),
        )
        try:
            for symbol, df in data.items():
                if df.empty:
                    continue
                for _, row in df.iterrows():
                    timestamp = pd.to_datetime(row.get("timestamp", ""), errors="coerce")
                    date_text = timestamp.strftime("%Y-%m-%d") if not pd.isna(timestamp) else ""
                    content = _market_row_to_text(symbol, row)
                    doc_id = _market_doc_id(symbol, timestamp, content)
                    generated_docs += 1
                    total_chunks += rag_pipeline.ingest_text(
                        content,
                        metadata={
                            "title": f"{symbol} OHLCV {date_text}",
                            "doc_id": doc_id,
                            "source": "market_data_manual_runner",
                            "doc_type": "csv_data",
                            "ticker_symbols": [symbol],
                            "entity": symbol.replace(".NS", "").replace(".BO", ""),
                            "category": "market",
                            "sector": row.get("Sector", "UNKNOWN"),
                            "date": date_text,
                        },
                    )
        finally:
            rag_pipeline.close()

    if total_chunks == 0:
        raise RuntimeError("Manual market RAG ingestion generated docs but stored 0 vectors.")
    logger.info("Generated %d market docs.", generated_docs)
    logger.info("Stored %d market vectors.", total_chunks)
    return total_chunks


if __name__ == "__main__":
    run_market_ingestion()
