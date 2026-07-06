from __future__ import annotations

import asyncio
from decimal import Decimal
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from backend.services.market_data_provider import PolygonProvider
from backend.services.portfolio_service import PortfolioService
from backend.portfolio.optimization.rebalancer import PortfolioRebalancer


def test_polygon_quote_is_normalized(monkeypatch):
    provider = PolygonProvider(api_key="test-key")

    def fake_request(path, params):
        assert path == "/v2/aggs/ticker/AAPL/prev"
        return {"results": [{"o": 100.0, "h": 112.0, "l": 99.0, "c": 110.0, "v": 1234, "t": 1710000000000}]}

    monkeypatch.setattr(provider, "_request", fake_request)

    quote = provider.get_quote("aapl")

    assert quote["symbol"] == "AAPL"
    assert quote["price"] == 110.0
    assert quote["change"] == 10.0
    assert quote["change_percent"] == 10.0
    assert quote["source"] == "polygon"


def test_polygon_company_profile_is_normalized(monkeypatch):
    provider = PolygonProvider(api_key="test-key")

    monkeypatch.setattr(
        provider,
        "_request",
        lambda path, params: {
            "results": {
                "ticker": "AAPL",
                "name": "Apple Inc.",
                "primary_exchange": "XNAS",
                "currency_name": "usd",
                "sic_description": "Electronic Computers",
            }
        },
    )

    profile = provider.get_company_profile("AAPL")

    assert profile["symbol"] == "AAPL"
    assert profile["name"] == "Apple Inc."
    assert profile["exchange"] == "XNAS"
    assert profile["industry"] == "Electronic Computers"
    assert profile["source"] == "polygon"


def test_polygon_news_is_normalized(monkeypatch):
    provider = PolygonProvider(api_key="test-key")

    monkeypatch.setattr(
        provider,
        "_request",
        lambda path, params: {
            "results": [
                {
                    "id": "abc",
                    "title": "Apple shares rise",
                    "description": "AAPL gained after results.",
                    "article_url": "https://example.com/aapl",
                    "published_utc": "2026-07-01T12:00:00Z",
                    "publisher": {"name": "Example News"},
                    "tickers": ["AAPL"],
                }
            ]
        },
    )

    articles = provider.get_news(ticker="AAPL", limit=1)

    assert articles == [
        {
            "article_id": "abc",
            "title": "Apple shares rise",
            "source": "Example News",
            "url": "https://example.com/aapl",
            "published_at": "2026-07-01T12:00:00Z",
            "content": "Apple shares rise. AAPL gained after results.",
            "summary": "AAPL gained after results.",
            "tickers": ["AAPL"],
            "source_type": "polygon",
            "image_url": None,
        }
    ]


class FakeDB:
    def __init__(self):
        self.updated = []

    async def fetch_all(self, query, *params):
        return [
            {"id": "h1", "symbol": "AAPL", "quantity": Decimal("2"), "buy_price": Decimal("100")},
            {"id": "h2", "symbol": "MSFT", "quantity": Decimal("3"), "buy_price": Decimal("200")},
        ]

    async def execute(self, query, *params):
        self.updated.append(params)
        return "UPDATE 1"


def test_portfolio_valuation_uses_market_provider(monkeypatch):
    class FakeProvider:
        def get_quote(self, symbol):
            return {"price": 150.0 if symbol == "AAPL" else 250.0}

    monkeypatch.setattr(
        "backend.services.market_data_provider.get_market_data_provider",
        lambda: FakeProvider(),
    )
    db = FakeDB()
    service = PortfolioService(db)

    result = asyncio.run(service.refresh_market_prices())

    assert result == {"status": "success", "updated": 2}
    assert db.updated[0][0] == Decimal("150.0")
    assert db.updated[0][1] == Decimal("300.0")
    assert db.updated[1][0] == Decimal("250.0")
    assert db.updated[1][1] == Decimal("750.0")


def test_rebalance_recommendation_generation_still_returns_trades():
    rebalancer = PortfolioRebalancer(max_turnover=1.0)
    result = rebalancer.generate_rebalancing_trades(
        current_weights={"AAPL": 0.9, "MSFT": 0.1},
        target_weights={"AAPL": 0.5, "MSFT": 0.5},
        total_value=1000.0,
        prices={"AAPL": 100.0, "MSFT": 100.0},
    )

    assert result["trades"]
    assert {trade.symbol for trade in result["trades"]} == {"AAPL", "MSFT"}
