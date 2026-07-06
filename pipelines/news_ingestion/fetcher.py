"""
Financial news ingestion pipeline.

Aggregates articles from:
  - Polygon.io market news (requires API key)
  - RSS feeds: Moneycontrol, Economic Times, LiveMint, Reuters India

Applies FinBERT sentiment analysis on ingestion and stores results
in the database + Weaviate for RAG retrieval.

Typical usage::

    pipeline = NewsIngestionPipeline()
    articles = pipeline.fetch_from_polygon()
    pipeline.analyze_and_store(articles)
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import urllib.error
import urllib.parse
import urllib.request
from bs4 import BeautifulSoup

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")

from backend.config.settings import POLYGON_API_KEY as SETTINGS_POLYGON_API_KEY
from backend.config.settings import GNEWS_API_KEY as SETTINGS_GNEWS_API_KEY
from backend.config.settings import TIMESCALEDB_URL, WEAVIATE_URL

logger = logging.getLogger(__name__)
POLYGON_API_KEY = SETTINGS_POLYGON_API_KEY or os.getenv("POLYGON_API_KEY", "")
GNEWS_API_KEY = SETTINGS_GNEWS_API_KEY or os.getenv("GNEWS_API_KEY", "")


def _is_missing_news_key(token: str | None) -> bool:
    if not token:
        return True
    clean_token = token.strip().lower()
    return clean_token in {
        "your_key",
        "your_real_key",
        "your_polygon_key",
        "your_gnews_key",
        "your_polygon_api_key_here",
        "your_real_polygon_api_key_here",
        "your_real_gnews_key_here",
        "",
    }


def _mask_key(token: str | None) -> str:
    if not token:
        return "<missing>"
    token = token.strip()
    if len(token) <= 8:
        return "***"
    return f"{token[:4]}...{token[-4:]}"


def fetch_polygon_news(api_key: str | None = None, *, limit: int = 10) -> list[dict[str, Any]]:
    """Fetch and normalize market news from Polygon.io."""
    from backend.services.market_data_provider import PolygonProvider

    token = api_key or os.getenv("POLYGON_API_KEY") or POLYGON_API_KEY
    token = token.strip().strip('"').strip("'") if token else ""
    if _is_missing_news_key(token):
        logger.warning("POLYGON_API_KEY is missing or placeholder. Skipping fetch.")
        return []

    provider = PolygonProvider(api_key=token)
    return provider.get_news(limit=limit)


def fetch_gnews_news(
    api_key: str | None = None,
    *,
    category: str = "business",
    language: str = "en",
    country: str = "in",
    max_articles: int = 10,
    query: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch news from GNews and return raw GNews article dicts."""
    token = api_key or os.getenv("GNEWS_API_KEY") or GNEWS_API_KEY
    token = token.strip().strip('"').strip("'") if token else ""

    print("--- GNEWS DEBUG START ---")
    print(f"Token Length: {len(token)}")
    print(f"Token Masked: {_mask_key(token)}")
    print("--- GNEWS DEBUG END ---")

    if _is_missing_news_key(token):
        logger.warning("GNEWS_API_KEY is missing or placeholder. Skipping fetch.")
        return []

    endpoint = "search" if query else "top-headlines"
    base_url = f"https://gnews.io/api/v4/{endpoint}"
    safe_max = max(1, min(int(max_articles or 10), 100))
    params = {
        "lang": language,
        "country": country,
        "max": safe_max,
        "apikey": token,
    }
    if query:
        params["q"] = query[:200]
    else:
        params["category"] = category

    full_url = f"{base_url}?{urllib.parse.urlencode(params)}"

    try:
        print("Attempting to fetch from GNews via urllib...")
        with urllib.request.urlopen(full_url, timeout=15) as response:
            response_body = response.read().decode("utf-8")
            data = json.loads(response_body)

        print(f"GNews Response Status: {response.status}")
        time.sleep(1)

        if isinstance(data, dict) and data.get("errors"):
            logger.error("GNews API Error: %s", data.get("errors"))
            print(f"GNews API Error: {data.get('errors')}")
            return []

        articles = data.get("articles") if isinstance(data, dict) else None
        if not isinstance(articles, list):
            logger.warning("GNews returned unexpected format: %s", type(data))
            return []
        return articles
    except urllib.error.HTTPError as e:
        response_body = e.read().decode("utf-8", errors="replace")
        print(f"GNews Response Status: {e.code}")
        print(f"GNews Response Body: {response_body[:200]}")
        return []
    except urllib.error.URLError as e:
        logger.error("Network Error (URL): %s", e)
        print(f"Network Error: {e.reason}")
        return []
    except Exception as e:
        logger.error("Unexpected GNews error: %s", e)
        return []


def build_news_text(article: dict[str, Any]) -> str | None:
    headline = article.get("headline") or article.get("title")
    summary = article.get("summary") or article.get("description") or article.get("content")

    if not headline:
        return None

    text = f"{headline}. {summary or ''}"
    return text.strip()


def generate_doc_id(article: dict[str, Any]) -> int:
    title = article.get("headline") or article.get("title", "")
    published = article.get("datetime") or article.get("publishedAt", "")
    return hash(str(title) + str(published))

# ---------------------------------------------------------------------------
# RSS feed URLs for Indian financial news
# ---------------------------------------------------------------------------

DEFAULT_RSS_FEEDS: list[str] = [
    # Moneycontrol
    "https://www.moneycontrol.com/rss/latestnews.xml",
    "https://www.moneycontrol.com/rss/marketreports.xml",
    "https://www.moneycontrol.com/rss/business.xml",
    # Economic Times
    "https://economictimes.indiatimes.com/rssMarkets.xml",
    "https://economictimes.indiatimes.com/rssfeeds/13358312.cms",
    "https://economictimes.indiatimes.com/rssfeeds/1287361747.cms",
    # LiveMint
    "https://www.livemint.com/rss/market",
    "https://www.livemint.com/rss/companies",
    "https://www.livemint.com/rss/economy",
    # Reuters India
    "https://feeds.reuters.com/reuters/businessNews",
    "https://feeds.reuters.com/reuters/INtopNews",
    "https://feeds.reuters.com/reuters/INmarketsNews",
]

# ---------------------------------------------------------------------------
# NSE ticker extraction patterns
# ---------------------------------------------------------------------------

_NSE_TICKER_PATTERNS: list[re.Pattern] = [
    re.compile(r"\b(RELIANCE|TCS|INFY|HDFCBANK|ICICIBANK|SBIN|BHARTIARTL|ITC|KOTAKBANK|LT|"
                r"AXISBANK|BAJFINANCE|MARUTI|SUNPHARMA|TATAMOTORS|WIPRO|ULTRACEMCO|TITAN|"
                r"NESTLEIND|NTPC|POWERGRID|ONGC|JSWSTEEL|ADANIENT|TATASTEEL|HCLTECH|"
                r"COALINDIA|BAJAJFINSV|INDUSINDBK|ASIANPAINT|DRREDDY|TECHM|CIPLA|"
                r"EICHERMOT|GRASIM|HEROMOTOCO|DIVISLAB|BRITANNIA|HINDALCO|UPL|BPCL|"
                r"HDFCLIFE|SBILIFE|M_M|SHREECEM|NIFTY|BANKNIFTY|SENSEX)\b", re.IGNORECASE),
    re.compile(r"\b(NIFTY\s*50|NIFTY\s*BANK|BANK\s*NIFTY|BSE\s*SENSEX)\b", re.IGNORECASE),
]


def _extract_tickers(text: str) -> list[str]:
    """Extract NSE ticker symbols mentioned in text."""
    tickers: set[str] = set()
    for pattern in _NSE_TICKER_PATTERNS:
        matches = pattern.findall(text)
        for m in matches:
            token = re.sub(r"\s+", "", m.upper())
            if token in {"NIFTY50"}:
                token = "NIFTY"
            elif token in {"NIFTYBANK", "BANKNIFTY"}:
                token = "BANKNIFTY"
            elif token == "BSESENSEX":
                token = "SENSEX"
            tickers.add(token)
    return sorted(tickers)


def _clean_html_text(raw_html: str) -> str:
    """Strip HTML tags and normalise whitespace."""
    text = BeautifulSoup(raw_html, "html.parser").get_text(separator=" ", strip=True)
    text = html.unescape(text)
    # Collapse whitespace
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _generate_article_id(url: str, title: str) -> str:
    """Deterministic ID from URL + title."""
    raw = f"{url}:{title}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class NewsIngestionPipeline:
    """Fetches financial news from multiple sources.

    Parameters
    ----------
    newsapi_key : str or None
        Deprecated compatibility parameter retained for existing callers.
    db_url : str or None
        PostgreSQL connection string.  If ``None``, DB storage is disabled.
    weaviate_url : str or None
        Weaviate URL for storing news vectors.  If ``None``, Weaviate storage
        is disabled.
    sentiment_analyzer : Any or None
        Pre-initialised :class:`FinBERTSentimentAnalyzer` instance.
        If ``None``, a new instance will be created on first use.
    """

    def __init__(
        self,
        newsapi_key: Optional[str] = None,
        db_url: Optional[str] = None,
        weaviate_url: Optional[str] = None,
        sentiment_analyzer: Any = None,
    ) -> None:
        self._newsapi_key = newsapi_key
        self._polygon_api_key = os.getenv("POLYGON_API_KEY") or POLYGON_API_KEY
        self._gnews_api_key = os.getenv("GNEWS_API_KEY") or GNEWS_API_KEY
        self._db_url = db_url if db_url is not None else TIMESCALEDB_URL
        self._weaviate_url = weaviate_url if weaviate_url is not None else WEAVIATE_URL
        self._sentiment_analyzer = sentiment_analyzer
        self._db_engine = None
        self._http_headers = {"User-Agent": "AI-Financial-Brain-NewsBot/1.0"}

        if self._db_url:
            self._init_db(self._db_url)

    def close(self) -> None:
        """Close HTTP client and DB connections."""
        if self._db_engine:
            self._db_engine.dispose()

    def __enter__(self) -> "NewsIngestionPipeline":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Database helpers
    # ------------------------------------------------------------------

    def _init_db(self, db_url: str) -> None:
        """Create SQLAlchemy engine and ensure the news table exists."""
        try:
            from sqlalchemy import create_engine

            self._db_engine = create_engine(
                db_url, pool_size=5, max_overflow=10, pool_recycle=3600
            )
            self._ensure_news_table()
            logger.info("News DB engine initialised.")
        except Exception as exc:
            logger.error("Failed to init news DB: %s", exc)
            self._db_engine = None

    def _ensure_news_table(self) -> None:
        """Create the ``news_articles`` table if it doesn't exist."""
        if self._db_engine is None:
            return
        from sqlalchemy import text

        sql = """
        CREATE TABLE IF NOT EXISTS news_articles (
            article_id   TEXT PRIMARY KEY,
            title        TEXT NOT NULL,
            source       TEXT,
            url          TEXT UNIQUE,
            published_at TIMESTAMPTZ,
            content      TEXT,
            summary      TEXT,
            tickers      TEXT[],
            sentiment    TEXT,
            sentiment_score FLOAT,
            source_type  TEXT DEFAULT 'rss',
            ingested_at  TIMESTAMPTZ DEFAULT NOW()
        );

        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS title TEXT;
        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS source TEXT;
        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS url TEXT;
        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ;
        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS content TEXT;
        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS summary TEXT;
        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS tickers TEXT[];
        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS sentiment TEXT;
        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS sentiment_score FLOAT;
        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS source_type TEXT DEFAULT 'rss';
        ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS ingested_at TIMESTAMPTZ DEFAULT NOW();

        CREATE INDEX IF NOT EXISTS idx_news_published ON news_articles(published_at DESC);
        CREATE INDEX IF NOT EXISTS idx_news_tickers ON news_articles USING GIN(tickers);
        CREATE INDEX IF NOT EXISTS idx_news_sentiment ON news_articles(sentiment);
        """
        try:
            with self._db_engine.begin() as conn:
                conn.execute(text(sql))
            logger.info("news_articles table ready.")
        except Exception as exc:
            logger.error("Failed to create news_articles table: %s", exc)

    # ------------------------------------------------------------------
    # Polygon fetching
    # ------------------------------------------------------------------

    def fetch_from_polygon(self) -> list[dict[str, Any]]:
        """Fetch normalized Polygon market news."""
        articles = fetch_polygon_news(self._polygon_api_key, limit=20)
        logger.info("Polygon returned %d valid articles.", len(articles))
        return articles

    def fetch_from_gnews(
        self,
        query: str | None = None,
        max_articles: int = 10,
        category: str = "business",
    ) -> list[dict[str, Any]]:
        """Fetch and normalise GNews articles."""
        articles: list[dict[str, Any]] = []
        for item in fetch_gnews_news(
            self._gnews_api_key,
            query=query,
            max_articles=max_articles,
            category=category,
        ):
            article = self._normalise_gnews_article(item)
            if article:
                articles.append(article)
        logger.info("GNews returned %d valid articles.", len(articles))
        return articles

    def fetch_from_newsapi(
        self,
        query: str,
        language: str = "en",
        page_size: int = 100,
        sort_by: str = "publishedAt",
        domains: Optional[list[str]] = None,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Deprecated compatibility wrapper; use GNews when configured."""
        _ = (language, sort_by, domains, from_date, to_date)
        if not _is_missing_news_key(self._gnews_api_key):
            return self.fetch_from_gnews(query=query, max_articles=min(page_size, 10))
        return self.fetch_from_polygon()

    def _normalise_polygon_article(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        """Compatibility normalizer for already-normalized Polygon articles."""
        text = build_news_text(raw)
        if not text:
            return None
        article = dict(raw)
        article.setdefault("source_type", "polygon")
        article.setdefault("source", "Polygon")
        article.setdefault("content", text)
        article.setdefault("tickers", _extract_tickers(text))
        article.setdefault("article_id", _generate_article_id(article.get("url", ""), article.get("title", "")))
        return article

    def _normalise_gnews_article(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        """Normalise a raw GNews article dict."""
        text = build_news_text(raw)
        if not text:
            return None

        title = (raw.get("title") or "").strip()
        url = raw.get("url") or ""
        source_data = raw.get("source") or {}
        if isinstance(source_data, dict):
            source = source_data.get("name") or source_data.get("url") or "GNews"
        else:
            source = "GNews"

        tickers = _extract_tickers(text)

        published = raw.get("publishedAt", "")

        return {
            "article_id": _generate_article_id("", f"{title}:{published}"),
            "title": title,
            "source": source,
            "url": url,
            "published_at": published,
            "content": text,
            "summary": raw.get("description") or raw.get("content", ""),
            "tickers": tickers,
            "source_type": "gnews",
        }

    # ------------------------------------------------------------------
    # RSS feed fetching
    # ------------------------------------------------------------------

    def fetch_from_rss(
        self,
        feeds: Optional[list[str]] = None,
        max_articles_per_feed: int = 50,
    ) -> list[dict[str, Any]]:
        """Fetch and parse articles from RSS/Atom feeds.

        Parameters
        ----------
        feeds : list[str] or None
            List of RSS feed URLs.  Defaults to :data:`DEFAULT_RSS_FEEDS`.
        max_articles_per_feed : int
            Maximum number of articles to parse per feed.

        Returns
        -------
        list[dict]
            Normalised article dicts.
        """
        target_feeds = feeds or DEFAULT_RSS_FEEDS
        all_articles: list[dict[str, Any]] = []

        for feed_url in target_feeds:
            try:
                articles = self._parse_rss_feed(feed_url, max_articles_per_feed)
                all_articles.extend(articles)
                logger.info(
                    "RSS feed '%s': %d articles parsed.",
                    feed_url,
                    len(articles),
                )
            except Exception as exc:
                logger.error("Failed to parse RSS feed '%s': %s", feed_url, exc)

        logger.info("Total articles from RSS: %d", len(all_articles))
        return all_articles

    def _parse_rss_feed(
        self, feed_url: str, max_articles: int
    ) -> list[dict[str, Any]]:
        """Parse a single RSS/Atom feed and return normalised articles."""
        request = urllib.request.Request(feed_url, headers=self._http_headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            response_text = response.read().decode("utf-8", errors="replace")

        soup = BeautifulSoup(response_text, "xml")
        articles: list[dict[str, Any]] = []

        # Determine feed type (RSS 2.0 vs Atom)
        entries = soup.find_all("item")
        feed_type = "rss"
        if not entries:
            entries = soup.find_all("entry")
            feed_type = "atom"

        source_domain = urlparse(feed_url).netloc.replace("www.", "")

        for entry in entries[:max_articles]:
            try:
                article = self._parse_rss_entry(entry, feed_type, source_domain)
                if article:
                    articles.append(article)
            except Exception as exc:
                logger.debug("Failed to parse RSS entry: %s", exc)
                continue

        return articles

    def _parse_rss_entry(
        self, entry: Any, feed_type: str, source_domain: str
    ) -> dict[str, Any] | None:
        """Parse a single RSS/Atom <item> or <entry> element."""
        # Title
        title_tag = entry.find("title")
        title = title_tag.get_text(strip=True) if title_tag else ""

        # URL / Link
        if feed_type == "atom":
            link_tag = entry.find("link")
            url = link_tag.get("href", "") if link_tag else ""
        else:
            link_tag = entry.find("link")
            url = link_tag.get_text(strip=True) if link_tag else ""

        if not url:
            return None

        # Published date
        if feed_type == "atom":
            pub_tag = entry.find("published") or entry.find("updated")
        else:
            pub_tag = entry.find("pubDate") or entry.find("dc:date")
        published = pub_tag.get_text(strip=True) if pub_tag else ""

        # Content / Description
        content_tag = entry.find("content:encoded") or entry.find("content")
        desc_tag = entry.find("description")
        summary_text = ""
        full_content = ""

        if content_tag:
            raw_content = content_tag.get_text() if content_tag.string else str(content_tag)
            full_content = _clean_html_text(raw_content)
            summary_text = full_content[:500]

        if desc_tag and not full_content:
            raw_desc = desc_tag.get_text() if desc_tag.string else str(desc_tag)
            summary_text = _clean_html_text(raw_desc)[:500]
            full_content = summary_text

        if not title and not full_content:
            return None

        article_id = _generate_article_id(url, title)
        tickers = _extract_tickers(f"{title} {full_content}")

        # Map source domain to friendly name
        source_map = {
            "moneycontrol.com": "Moneycontrol",
            "economictimes.indiatimes.com": "Economic Times",
            "livemint.com": "LiveMint",
            "feeds.reuters.com": "Reuters India",
        }
        source_name = source_map.get(source_domain, source_domain)

        return {
            "article_id": article_id,
            "title": title,
            "source": source_name,
            "url": url,
            "published_at": published,
            "content": full_content,
            "summary": summary_text,
            "tickers": tickers,
            "source_type": "rss",
        }

    # ------------------------------------------------------------------
    # Sentiment analysis
    # ------------------------------------------------------------------

    def _get_sentiment_analyzer(self) -> Any:
        """Lazy-initialise the FinBERT sentiment analyzer."""
        if self._sentiment_analyzer is not None:
            return self._sentiment_analyzer

        try:
            from backend.ml_models.sentiment.finbert import FinBERTSentimentAnalyzer

            self._sentiment_analyzer = FinBERTSentimentAnalyzer()
            logger.info("FinBERT sentiment analyzer initialised.")
            return self._sentiment_analyzer
        except Exception as exc:
            logger.error(
                "Failed to initialise FinBERT: %s. "
                "Sentiment analysis will use simple heuristic.",
                exc,
            )
            return None

    def analyze_sentiment_batch(
        self, articles: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Run FinBERT sentiment analysis on a batch of articles.

        Modifies each article dict in-place, adding ``sentiment`` and
        ``sentiment_score`` fields.

        Parameters
        ----------
        articles : list[dict]
            Normalised article dicts.

        Returns
        -------
        list[dict]
            The same list, enriched with sentiment data.
        """
        analyzer = self._get_sentiment_analyzer()

        if analyzer is None:
            # Fallback: simple keyword-based heuristic
            return self._heuristic_sentiment(articles)

        # Build text for each article (title + summary for speed)
        texts = []
        for art in articles:
            combined = f"{art.get('title', '')} {art.get('summary', '')}"
            texts.append(combined.strip())

        if not texts:
            return articles

        # Batch analyze
        try:
            results = analyzer.analyze_batch(texts)
            for article, result in zip(articles, results):
                article["sentiment"] = result["label"]
                article["sentiment_score"] = result["normalized_score"]
        except Exception as exc:
            logger.error("FinBERT batch analysis failed: %s", exc)
            articles = self._heuristic_sentiment(articles)

        return articles

    def _heuristic_sentiment(
        self, articles: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Fallback sentiment using simple keyword matching."""
        bullish_words = {
            "surge", "jump", "rally", "gain", "profit", "growth", "beat",
            "upgrade", "outperform", "strong", "record", "bullish", "soar",
            "boost", "improve", "exceed", "positive", "optimistic",
        }
        bearish_words = {
            "drop", "fall", "decline", "loss", "crash", "slump", "miss",
            "downgrade", "underperform", "weak", "bearish", "plunge",
            "cut", "reduce", "warning", "negative", "risk", "debt",
        }

        for article in articles:
            text = f"{article.get('title', '')} {article.get('content', '')}".lower()
            words = set(re.findall(r"\b\w+\b", text))
            bull_count = len(words & bullish_words)
            bear_count = len(words & bearish_words)
            total = bull_count + bear_count

            if total == 0:
                article["sentiment"] = "neutral"
                article["sentiment_score"] = 0.5
            elif bull_count > bear_count:
                article["sentiment"] = "positive"
                article["sentiment_score"] = min(1.0, 0.5 + (bull_count - bear_count) * 0.1)
            elif bear_count > bull_count:
                article["sentiment"] = "negative"
                article["sentiment_score"] = max(0.0, 0.5 - (bear_count - bull_count) * 0.1)
            else:
                article["sentiment"] = "neutral"
                article["sentiment_score"] = 0.5

        return articles

    # ------------------------------------------------------------------
    # Storage
    # ------------------------------------------------------------------

    def store_articles_db(self, articles: list[dict[str, Any]]) -> int:
        """Insert articles into the PostgreSQL ``news_articles`` table.

        Uses upsert to handle re-ingestion gracefully.

        Returns
        -------
        int
            Number of articles stored.
        """
        if self._db_engine is None or not articles:
            return 0

        stored = 0
        from sqlalchemy import text

        for article in articles:
            try:
                with self._db_engine.begin() as conn:
                    conn.execute(
                        text(
                            """
                        INSERT INTO news_articles
                            (article_id, title, source, url, published_at,
                             content, summary, tickers, sentiment,
                             sentiment_score, source_type)
                        VALUES
                            (:article_id, :title, :source, :url, :published_at,
                             :content, :summary, :tickers, :sentiment,
                             :sentiment_score, :source_type)
                        ON CONFLICT (article_id) DO UPDATE SET
                            sentiment = EXCLUDED.sentiment,
                            sentiment_score = EXCLUDED.sentiment_score,
                            content = COALESCE(EXCLUDED.content, news_articles.content),
                            summary = COALESCE(EXCLUDED.summary, news_articles.summary);
                        """
                        ),
                        {
                            "article_id": article["article_id"],
                            "title": article.get("title", "")[:500],
                            "source": article.get("source", ""),
                            "url": article.get("url", "")[:1000],
                            "published_at": article.get("published_at"),
                            "content": article.get("content", ""),
                            "summary": article.get("summary", ""),
                            "tickers": article.get("tickers", []),
                            "sentiment": article.get("sentiment", "neutral"),
                            "sentiment_score": float(article.get("sentiment_score", 0.5)),
                            "source_type": article.get("source_type", "rss"),
                        },
                    )
                stored += 1
            except Exception as exc:
                logger.error(
                    "Failed to store article '%s': %s",
                    article.get("article_id", "?"),
                    exc,
                )

        logger.info("Stored %d/%d articles in DB.", stored, len(articles))
        return stored

    def store_articles_weaviate(self, articles: list[dict[str, Any]]) -> int:
        """Store articles in Weaviate for RAG retrieval.

        Returns
        -------
        int
            Number of articles stored.
        """
        if not self._weaviate_url or not articles:
            return 0

        try:
            from backend.rag.embeddings.embedder import EmbeddingService
            from backend.rag.market.ingestion_pipeline import MarketDocumentIngestionPipeline
            from backend.rag.market.weaviate_client import MarketWeaviateClient

            documents: list[dict[str, Any]] = []
            for article in articles:
                content = article.get("content") or article.get("summary", "")
                if not content.strip():
                    continue
                title = article.get("title", "")
                print("Stored news doc:", title)
                source_type = article.get("source_type", "news")
                documents.append(
                    {
                        "content": content,
                        "title": title,
                        "doc_id": article.get("article_id", ""),
                        "source": source_type if source_type in {"polygon", "gnews"} else article.get("url") or article.get("source", ""),
                        "url": article.get("url", ""),
                        "date": str(article.get("published_at", ""))[:10],
                        "ticker_symbols": article.get("tickers", []),
                        "entity": (article.get("tickers") or [""])[0],
                        "category": "news",
                        "sentiment_score": float(article.get("sentiment_score", 0.5)),
                        "summary": article.get("summary", ""),
                        "source_type": source_type,
                    }
                )

            print(f"Prepared {len(documents)} news docs for ingestion")

            with MarketWeaviateClient(weaviate_url=self._weaviate_url) as wv:
                wv.ensure_collections_exist()
                pipeline = MarketDocumentIngestionPipeline(
                    weaviate_client=wv,
                    embedder=EmbeddingService(),
                    chunking_strategy="news",
                )
                try:
                    stored = pipeline.ingest_batch(documents, doc_type="news_article")
                finally:
                    pipeline.close()

            if stored == 0:
                logger.warning("News RAG ingestion stored 0 docs in Weaviate.")
            logger.info("Stored %d news chunks in Weaviate.", stored)
            print("News ingestion completed")
            return stored
        except Exception as exc:
            logger.error("Weaviate storage failed: %s", exc)
            return 0

    # ------------------------------------------------------------------
    # Combined pipeline
    # ------------------------------------------------------------------

    def run_full_pipeline(
        self,
        queries: Optional[list[str]] = None,
        rss_feeds: Optional[list[str]] = None,
    ) -> dict[str, int]:
        """Run the full ingestion pipeline: fetch → analyze → store.

        Parameters
        ----------
        queries : list[str] or None
            Optional GNews search terms. If omitted, GNews business headlines
            are fetched when ``GNEWS_API_KEY`` is configured.
        rss_feeds : list[str] or None
            RSS feeds to scrape.  Defaults to :data:`DEFAULT_RSS_FEEDS`.

        Returns
        -------
        dict
            Counts: ``{gnews: int, polygon: int, rss: int, analyzed: int,
            stored_db: int, stored_weaviate: int}``.
        """
        all_articles: list[dict[str, Any]] = []

        # 1. Fetch from configured news API
        gnews_articles: list[dict[str, Any]] = []
        if not _is_missing_news_key(self._gnews_api_key):
            if queries:
                for query in queries:
                    gnews_articles.extend(self.fetch_from_gnews(query=query, max_articles=10))
            else:
                gnews_articles = self.fetch_from_gnews(max_articles=10)
        gnews_articles = self._deduplicate_articles(gnews_articles)
        all_articles.extend(gnews_articles)
        gnews_count = len(gnews_articles)

        polygon_articles: list[dict[str, Any]] = []
        if not gnews_articles and not _is_missing_news_key(self._polygon_api_key):
            polygon_articles = self.fetch_from_polygon()
        all_articles.extend(polygon_articles)
        all_articles = self._deduplicate_articles(all_articles)
        polygon_count = len(polygon_articles)

        # 2. Fetch from RSS
        rss_count = 0
        rss_articles = self.fetch_from_rss(feeds=rss_feeds, max_articles_per_feed=30)
        all_articles.extend(rss_articles)
        all_articles = self._deduplicate_articles(all_articles)
        rss_count = len(rss_articles)

        # 3. Sentiment analysis
        all_articles = self.analyze_sentiment_batch(all_articles)

        # 4. Store in DB
        stored_db = self.store_articles_db(all_articles)

        # 5. Store in Weaviate
        stored_wv = self.store_articles_weaviate(all_articles)

        logger.info(
            "Full pipeline: gnews=%d, polygon=%d, rss=%d, total=%d, db=%d, weaviate=%d",
            gnews_count,
            polygon_count,
            rss_count,
            len(all_articles),
            stored_db,
            stored_wv,
        )

        return {
            "gnews": gnews_count,
            "polygon": polygon_count,
            "newsapi": 0,
            "rss": rss_count,
            "total": len(all_articles),
            "analyzed": len(all_articles),
            "stored_db": stored_db,
            "stored_weaviate": stored_wv,
        }

    @staticmethod
    def _deduplicate_articles(
        articles: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Deduplicate articles by article_id, keeping the one with most content."""
        seen: dict[str, dict[str, Any]] = {}
        for art in articles:
            aid = art.get("article_id", "")
            if not aid:
                continue
            existing = seen.get(aid)
            if existing is None or len(art.get("content", "")) > len(
                existing.get("content", "")
            ):
                seen[aid] = art
        return list(seen.values())


def run_news_ingestion():
    # 1. FETCH FIRST (prefer GNews when configured)
    pipeline = NewsIngestionPipeline()
    source_name = "GNews" if not _is_missing_news_key(pipeline._gnews_api_key) else "Polygon"
    print(f"Step 1: Fetching news from {source_name}...")
    articles = (
        pipeline.fetch_from_gnews(max_articles=10)
        if source_name == "GNews"
        else pipeline.fetch_from_polygon()
    )

    if not articles:
        print("RESULT: Failed to fetch news. Check API Key or Network.")
        pipeline.close()
        return

    print(f"Step 1 Success: Fetched {len(articles)} articles.")

    # 2. PREPARE DATA
    docs = []
    seen_ids = set()

    print("Step 2: Processing articles...")
    for article in articles:
        doc_id = article.get("article_id") or str(generate_doc_id(article))
        if doc_id in seen_ids:
            continue
        seen_ids.add(doc_id)

        text = article.get("content") or build_news_text(article)
        if not text:
            continue

        docs.append({
            "content": text,
            "title": article.get("title") or article.get("headline", ""),
            "date": article.get("published_at") or article.get("datetime", ""),
            "source": article.get("source_type", source_name.lower()),
            "doc_id": str(doc_id),
            "ticker_symbols": article.get("tickers", []),
            "entity": (article.get("tickers") or [""])[0],
            "category": "news",
        })

    print(f"Step 2 Success: Prepared {len(docs)} documents.")

    # 3. INGESTION (Try-Catch for Weaviate Crash)
    print("Step 3: Starting Ingestion to Weaviate...")
    try:
        # Heavy imports happen here
        from backend.rag.embeddings.embedder import EmbeddingService
        from backend.rag.market.ingestion_pipeline import MarketDocumentIngestionPipeline
        from backend.rag.market.weaviate_client import MarketWeaviateClient

        with MarketWeaviateClient(weaviate_url=WEAVIATE_URL) as wv:
            wv.ensure_collections_exist()
            pipeline = MarketDocumentIngestionPipeline(
                weaviate_client=wv,
                embedder=EmbeddingService(),
                chunking_strategy="news",
            )
            try:
                ingested = pipeline.ingest_batch(docs, doc_type="news_article")
                print(f"Step 3 Success: Ingested {ingested} documents.")
            finally:
                pipeline.close()

    except ImportError as e:
        print(f"\n!!! INGESTION FAILED !!!")
        print(f"Missing Library: {e}")
        print(f"{source_name} fetch worked, but Weaviate cannot be imported.")
    except Exception as e:
        print(f"\n!!! INGESTION CRASHED !!!")
        print(f"Error: {e}")
        print(f"{source_name} fetch worked, but the Ingestion Pipeline crashed (likely Weaviate/Httpx issue).")
    finally:
        pipeline.close()


def run_full_news_ingestion() -> dict[str, int]:
    """Run Polygon/RSS news ingestion into DB and embedded Weaviate storage."""
    pipeline = NewsIngestionPipeline()
    try:
        return pipeline.run_full_pipeline()
    finally:
        pipeline.close()


if __name__ == "__main__":
    run_news_ingestion()
