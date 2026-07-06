"""Deterministic financial query parsing for precise RAG routing."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ParsedQuery:
    entity: str = ""
    ticker: str = ""
    index: str = ""
    query_type: str = "general"
    is_financial: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_COMPANY_ALIASES: dict[str, list[str]] = {
    "RELIANCE": ["reliance", "reliance industries", "ril"],
    "HDFCBANK": ["hdfc bank", "hdfcbank", "hdfc"],
    "TCS": ["tcs", "tata consultancy"],
    "INFY": ["infosys", "infy"],
    "ICICIBANK": ["icici bank", "icicibank"],
    "SBIN": ["sbi", "state bank of india", "sbin"],
    "BHARTIARTL": ["airtel", "bharti airtel", "bhartiartl"],
    "ITC": ["itc"],
    "KOTAKBANK": ["kotak bank", "kotakbank"],
    "LT": ["larsen", "larsen and toubro", "l&t"],
    "AXISBANK": ["axis bank", "axisbank"],
    "BAJFINANCE": ["bajaj finance", "bajfinance"],
    "MARUTI": ["maruti", "maruti suzuki"],
    "SUNPHARMA": ["sun pharma", "sunpharma"],
    "TATAMOTORS": ["tata motors", "tatamotors"],
    "WIPRO": ["wipro"],
    "HCLTECH": ["hcl tech", "hcltech", "hcl technologies"],
    "HEROMOTOCO": ["hero motocorp", "heromotoco"],
    "ONGC": ["ongc"],
    "ADANIENT": ["adani enterprises", "adanient"],
    "TATASTEEL": ["tata steel", "tatasteel"],
}

_INDEX_ALIASES: dict[str, list[str]] = {
    "NIFTY": ["nifty", "nifty 50", "nifty50", "nse nifty"],
    "BANKNIFTY": ["bank nifty", "banknifty", "nifty bank"],
    "SENSEX": ["sensex", "bse sensex"],
    "FINNIFTY": ["finnifty", "financial services index"],
}

_DIRECT_TICKER_RE = re.compile(r"\b([A-Z]{2,12})(?:\.(?:NS|BO))?\b")
_CASUAL_GENERAL_RE = re.compile(r"^\s*(hi|hello|hey|thanks|thank you)\s*[!.]?\s*$", re.I)

_MARKET_WORDS = {
    "buy", "sell", "hold", "stock", "stocks", "share", "shares", "price",
    "outlook", "technical", "analysis", "target", "support", "resistance",
    "volume", "rsi", "macd", "moving average", "valuation", "earnings",
    "profit", "quarter", "market", "markets",
}
_NEWS_WORDS = {
    "news", "sentiment", "headline", "headlines", "article", "articles",
    "this week", "today", "latest", "event", "announcement",
}
_PORTFOLIO_WORDS = {
    "portfolio", "portfolios", "holding", "holdings", "allocation",
    "rebalance", "rebalancing", "diversify", "diversification", "optimize",
    "optimise", "asset mix", "weights", "weight",
}
_RISK_WORDS = {
    "risk", "var", "value at risk", "drawdown", "volatility", "beta",
    "sharpe", "sortino", "stress test", "hedge", "downside",
}
_PERSONAL_WORDS = {
    "budget", "save", "savings", "emi", "insurance", "tax", "bill", "receipt",
    "expense", "income", "salary", "loan", "mortgage", "medicine", "drug",
    "payment", "invoice", "spent", "buy", "purchase",
}


def parse_query(query: str) -> ParsedQuery:
    """Parse entity, ticker/index, and route class using deterministic rules."""
    raw = query or ""
    normalized = _normalize(raw)
    if not normalized or _CASUAL_GENERAL_RE.match(raw):
        return ParsedQuery(query_type="general")

    entity, ticker = _find_company(normalized, raw)
    index = _find_index(normalized)
    if index and not entity:
        entity = index
        ticker = index

    has_entity = bool(entity or ticker or index)
    query_type = _classify(normalized, has_entity=has_entity)
    return ParsedQuery(
        entity=entity or ticker or index,
        ticker=ticker or index,
        index=index,
        query_type=query_type,
        is_financial=query_type in {
            "market",
            "news",
            "market_news",
            "portfolio",
            "risk",
            "personal_finance",
        }
        or has_entity,
    )


def entity_aliases(entity: str) -> list[str]:
    key = (entity or "").upper().replace(".NS", "").replace(".BO", "")
    if key in _COMPANY_ALIASES:
        return [key, *[alias.upper() for alias in _COMPANY_ALIASES[key]]]
    if key in _INDEX_ALIASES:
        return [key, *[alias.upper() for alias in _INDEX_ALIASES[key]]]
    return [key] if key else []


def _normalize(query: str) -> str:
    return re.sub(r"\s+", " ", query.lower()).strip()


def _find_company(normalized: str, raw: str) -> tuple[str, str]:
    padded = f" {normalized} "
    for ticker, aliases in _COMPANY_ALIASES.items():
        for alias in sorted(aliases, key=len, reverse=True):
            pattern = rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])"
            if re.search(pattern, padded):
                return ticker, ticker

    for match in _DIRECT_TICKER_RE.findall(raw):
        ticker = match.upper()
        if ticker in _COMPANY_ALIASES:
            return ticker, ticker
    return "", ""


def _find_index(normalized: str) -> str:
    padded = f" {normalized} "
    for index, aliases in _INDEX_ALIASES.items():
        for alias in sorted(aliases, key=len, reverse=True):
            pattern = rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])"
            if re.search(pattern, padded):
                return index
    return ""


def _classify(normalized: str, *, has_entity: bool) -> str:
    has_market = _has_any(normalized, _MARKET_WORDS)
    has_news = _has_any(normalized, _NEWS_WORDS)
    has_portfolio = _has_any(normalized, _PORTFOLIO_WORDS)
    has_risk = _has_any(normalized, _RISK_WORDS)
    has_personal = _has_any(normalized, _PERSONAL_WORDS)
    advice_intent = has_entity and _has_any(
        normalized, {"should i buy", "buy", "sell", "hold", "right now", "now"}
    )
    if has_portfolio:
        return "portfolio"
    if has_risk:
        return "risk"
    if has_personal and not has_entity:
        return "personal_finance"
    if has_market and has_news:
        return "market_news"
    if advice_intent:
        return "market_news"
    if has_news:
        return "news"
    if has_market or has_entity:
        return "market"
    if has_personal:
        return "personal_finance"
    return "general"


def _has_any(text: str, phrases: set[str]) -> bool:
    return any(_has_phrase(text, phrase) for phrase in phrases)


def _has_phrase(text: str, phrase: str) -> bool:
    if " " in phrase:
        return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text) is not None
    return re.search(rf"\b{re.escape(phrase)}\b", text) is not None
