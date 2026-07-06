"""Market data provider abstraction and Polygon.io implementation."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
import json
import logging
import time
from typing import Any
from urllib import error, parse, request

from backend.config.settings import get_settings

logger = logging.getLogger(__name__)


def _is_missing_api_key(token: str | None) -> bool:
    if not token:
        return True
    clean = token.strip().lower()
    return clean in {
        "",
        "your_key",
        "your_real_key",
        "your_polygon_key",
        "your_polygon_api_key_here",
        "your_real_polygon_api_key_here",
    }


class MarketDataProvider(ABC):
    """Provider contract for market quotes, company metadata, news, and search."""

    @abstractmethod
    def get_quote(self, ticker: str) -> dict[str, Any] | None:
        """Return a normalized quote for ``ticker``."""

    @abstractmethod
    def get_company_profile(self, ticker: str) -> dict[str, Any] | None:
        """Return normalized company metadata for ``ticker``."""

    @abstractmethod
    def get_news(
        self,
        ticker: str | None = None,
        *,
        limit: int = 10,
        published_after: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return normalized market news articles."""

    @abstractmethod
    def search_ticker(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        """Return normalized ticker search results."""


class PolygonProvider(MarketDataProvider):
    """Polygon.io market data provider with response normalization."""

    base_url = "https://api.polygon.io"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        redis_client: Any | None = None,
        cache_ttl: int = 300,
        timeout: int = 15,
        max_retries: int = 2,
    ) -> None:
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.polygon_api_key
        self.redis = redis_client
        self.cache_ttl = max(1, int(cache_ttl))
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))

        if _is_missing_api_key(self.api_key):
            logger.warning("POLYGON_API_KEY is not configured; live Polygon market data is disabled.")
        else:
            logger.info("Polygon market data provider configured.")

    @property
    def is_configured(self) -> bool:
        return not _is_missing_api_key(self.api_key)

    def get_quote(self, ticker: str) -> dict[str, Any] | None:
        symbol = self._normalize_ticker(ticker)
        cache_key = f"market:quote:{symbol}"
        cached = self._cache_get(cache_key)
        if not self.is_configured:
            return cached

        try:
            data = self._request(f"/v2/aggs/ticker/{parse.quote(symbol)}/prev", {})
            results = data.get("results") if isinstance(data, dict) else None
            if not results:
                return cached
            row = results[0]
            price = self._safe_float(row.get("c"))
            open_price = self._safe_float(row.get("o"))
            change = price - open_price if price is not None and open_price else 0.0
            change_percent = (change / open_price * 100.0) if open_price else 0.0
            quote = {
                "symbol": symbol,
                "price": round(price or 0.0, 4),
                "change": round(change, 4),
                "change_percent": round(change_percent, 4),
                "open": open_price,
                "high": self._safe_float(row.get("h")),
                "low": self._safe_float(row.get("l")),
                "volume": self._safe_float(row.get("v")),
                "timestamp": self._timestamp_ms_to_iso(row.get("t")),
                "source": "polygon",
            }
            self._cache_set(cache_key, quote)
            return quote
        except Exception as exc:
            logger.warning("Polygon quote fetch failed for %s: %s", symbol, exc)
            return cached

    def get_company_profile(self, ticker: str) -> dict[str, Any] | None:
        symbol = self._normalize_ticker(ticker)
        cache_key = f"market:company:{symbol}"
        cached = self._cache_get(cache_key)
        if not self.is_configured:
            return cached

        try:
            data = self._request(f"/v3/reference/tickers/{parse.quote(symbol)}", {})
            raw = data.get("results") if isinstance(data, dict) else None
            if not isinstance(raw, dict):
                return cached
            profile = {
                "symbol": raw.get("ticker", symbol),
                "name": raw.get("name"),
                "exchange": raw.get("primary_exchange"),
                "currency": raw.get("currency_name"),
                "market_cap": raw.get("market_cap"),
                "industry": raw.get("sic_description"),
                "description": raw.get("description"),
                "homepage": raw.get("homepage_url"),
                "locale": raw.get("locale"),
                "market": raw.get("market"),
                "active": raw.get("active"),
                "source": "polygon",
            }
            self._cache_set(cache_key, profile)
            return profile
        except Exception as exc:
            logger.warning("Polygon company profile fetch failed for %s: %s", symbol, exc)
            return cached

    def get_news(
        self,
        ticker: str | None = None,
        *,
        limit: int = 10,
        published_after: str | None = None,
    ) -> list[dict[str, Any]]:
        symbol = self._normalize_ticker(ticker) if ticker else ""
        safe_limit = max(1, min(int(limit or 10), 100))
        cache_key = f"market:news:{symbol or 'general'}:{safe_limit}:{published_after or ''}"
        cached = self._cache_get(cache_key)
        if not self.is_configured:
            return cached or []

        params: dict[str, Any] = {
            "limit": safe_limit,
            "order": "desc",
            "sort": "published_utc",
        }
        if symbol:
            params["ticker"] = symbol
        if published_after:
            params["published_utc.gte"] = published_after

        try:
            data = self._request("/v2/reference/news", params)
            raw_items = data.get("results") if isinstance(data, dict) else None
            if not isinstance(raw_items, list):
                return cached or []
            articles = [self._normalize_news_article(item) for item in raw_items]
            normalized = [article for article in articles if article]
            self._cache_set(cache_key, normalized, ttl=900)
            return normalized
        except Exception as exc:
            logger.warning("Polygon news fetch failed: %s", exc)
            return cached or []

    def search_ticker(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        clean_query = (query or "").strip()
        if not clean_query:
            return []
        safe_limit = max(1, min(int(limit or 10), 100))
        cache_key = f"market:search:{clean_query.upper()}:{safe_limit}"
        cached = self._cache_get(cache_key)
        if not self.is_configured:
            return cached or []

        try:
            data = self._request(
                "/v3/reference/tickers",
                {"search": clean_query, "active": "true", "limit": safe_limit},
            )
            raw_items = data.get("results") if isinstance(data, dict) else None
            if not isinstance(raw_items, list):
                return cached or []
            results = [
                {
                    "symbol": item.get("ticker"),
                    "name": item.get("name"),
                    "exchange": item.get("primary_exchange"),
                    "market": item.get("market"),
                    "locale": item.get("locale"),
                    "currency": item.get("currency_name"),
                    "active": item.get("active"),
                    "source": "polygon",
                }
                for item in raw_items
            ]
            self._cache_set(cache_key, results)
            return results
        except Exception as exc:
            logger.warning("Polygon ticker search failed for %s: %s", clean_query, exc)
            return cached or []

    def get_historical_aggregates(
        self,
        ticker: str,
        *,
        start: str,
        end: str,
        multiplier: int = 1,
        timespan: str = "day",
    ) -> list[dict[str, Any]]:
        """Return Polygon aggregate bars in normalized OHLCV form."""
        symbol = self._normalize_ticker(ticker)
        cache_key = f"market:history:{symbol}:{multiplier}:{timespan}:{start}:{end}"
        cached = self._cache_get(cache_key)
        if not self.is_configured:
            return cached or []

        try:
            data = self._request(
                f"/v2/aggs/ticker/{parse.quote(symbol)}/range/{multiplier}/{timespan}/{start}/{end}",
                {"adjusted": "true", "sort": "asc", "limit": 50000},
            )
            raw_items = data.get("results") if isinstance(data, dict) else None
            if not isinstance(raw_items, list):
                return cached or []
            bars = [
                {
                    "timestamp": self._timestamp_ms_to_iso(item.get("t")),
                    "Open": self._safe_float(item.get("o")),
                    "High": self._safe_float(item.get("h")),
                    "Low": self._safe_float(item.get("l")),
                    "Close": self._safe_float(item.get("c")),
                    "Volume": self._safe_float(item.get("v")),
                    "Adj Close": self._safe_float(item.get("c")),
                    "Symbol": symbol,
                    "Source": "polygon",
                }
                for item in raw_items
            ]
            self._cache_set(cache_key, bars, ttl=900)
            return bars
        except Exception as exc:
            logger.warning("Polygon historical fetch failed for %s: %s", symbol, exc)
            return cached or []

    def _request(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("POLYGON_API_KEY is not configured")

        request_params = dict(params)
        request_params["apiKey"] = self.api_key
        url = f"{self.base_url}{path}?{parse.urlencode(request_params)}"
        last_error: Exception | None = None

        for attempt in range(self.max_retries + 1):
            try:
                with request.urlopen(url, timeout=self.timeout) as response:
                    body = response.read().decode("utf-8")
                    data = json.loads(body)
                    if isinstance(data, dict) and data.get("status") == "ERROR":
                        raise RuntimeError(str(data.get("error") or data.get("message") or "Polygon error"))
                    return data
            except error.HTTPError as exc:
                last_error = exc
                if exc.code == 429:
                    logger.warning("Polygon rate limit reached for %s", path)
                if exc.code not in {408, 409, 425, 429, 500, 502, 503, 504}:
                    raise
            except (error.URLError, TimeoutError, json.JSONDecodeError, RuntimeError) as exc:
                last_error = exc

            if attempt < self.max_retries:
                time.sleep(2 ** attempt)

        raise RuntimeError(f"Polygon request failed for {path}: {last_error}")

    def _cache_get(self, key: str) -> Any | None:
        if self.redis is None:
            return None
        try:
            raw = self.redis.get(key)
            if raw is None:
                return None
            if hasattr(raw, "__await__"):
                return None
            return json.loads(raw)
        except Exception:
            logger.debug("Market data cache read failed for key=%s", key)
            return None

    def _cache_set(self, key: str, value: Any, ttl: int | None = None) -> None:
        if self.redis is None:
            return
        try:
            self.redis.setex(key, ttl or self.cache_ttl, json.dumps(value))
        except Exception:
            logger.debug("Market data cache write failed for key=%s", key)

    @staticmethod
    def _normalize_ticker(ticker: str | None) -> str:
        return (ticker or "").strip().upper()

    @staticmethod
    def _safe_float(value: Any) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _timestamp_ms_to_iso(value: Any) -> str:
        try:
            return datetime.fromtimestamp(float(value) / 1000.0, tz=timezone.utc).isoformat()
        except (TypeError, ValueError, OSError):
            return ""

    @staticmethod
    def _normalize_news_article(raw: dict[str, Any]) -> dict[str, Any] | None:
        title = (raw.get("title") or "").strip()
        url = raw.get("article_url") or raw.get("amp_url") or ""
        if not title:
            return None
        publisher = raw.get("publisher") if isinstance(raw.get("publisher"), dict) else {}
        tickers = raw.get("tickers") if isinstance(raw.get("tickers"), list) else []
        published = raw.get("published_utc") or ""
        article_id = raw.get("id") or f"polygon:{abs(hash(f'{url}:{title}:{published}'))}"
        summary = raw.get("description") or ""
        content = f"{title}. {summary}".strip()
        return {
            "article_id": str(article_id),
            "title": title,
            "source": publisher.get("name") or "Polygon",
            "url": url,
            "published_at": published,
            "content": content,
            "summary": summary,
            "tickers": [str(t).upper() for t in tickers],
            "source_type": "polygon",
            "image_url": raw.get("image_url"),
        }


def get_market_data_provider(*, redis_client: Any | None = None) -> MarketDataProvider:
    return PolygonProvider(redis_client=redis_client)


def period_to_date_range(period: str) -> tuple[str, str]:
    """Convert common period strings into Polygon date range strings."""
    now = datetime.now(timezone.utc).date()
    period = (period or "1y").lower()
    amount = 1
    unit = period[-1:]
    try:
        amount = int(period[:-1])
    except ValueError:
        if period == "ytd":
            return f"{now.year}-01-01", now.isoformat()
        if period == "max":
            return "2000-01-01", now.isoformat()

    if unit == "d":
        start = now - timedelta(days=amount)
    elif unit == "w":
        start = now - timedelta(weeks=amount)
    elif unit == "m":
        start = now - timedelta(days=amount * 31)
    elif unit == "y":
        start = now - timedelta(days=amount * 365)
    else:
        start = now - timedelta(days=365)
    return start.isoformat(), now.isoformat()


def interval_to_polygon(interval: str) -> tuple[int, str]:
    clean = (interval or "1d").lower()
    unit = clean[-1:]
    try:
        amount = max(1, int(clean[:-1]))
    except ValueError:
        amount = 1
    if unit == "m":
        return amount, "minute"
    if unit == "h":
        return amount, "hour"
    if unit == "w":
        return amount, "week"
    if unit == "d":
        return amount, "day"
    return 1, "day"
