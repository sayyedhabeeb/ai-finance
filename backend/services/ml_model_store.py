"""Utilities for loading Phase 5 ML artifacts and cached market history."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = PROJECT_ROOT / "models"
GARCH_MODEL_PATH = MODELS_DIR / "garch" / "model.pkl"
FINBERT_MODEL_DIR = MODELS_DIR / "finbert"
ISOLATION_FOREST_DIR = MODELS_DIR / "isolation_forest"
PATCHTST_MODEL_DIR = MODELS_DIR / "patchtst"
MARKET_HISTORY_PATH = MODELS_DIR / "market_history.csv"


def model_path_status() -> dict[str, bool]:
    """Return availability flags for all Phase 5 model artifacts."""
    try:
        return {
            "garch": GARCH_MODEL_PATH.exists(),
            "finbert": (FINBERT_MODEL_DIR / "config.json").exists(),
            "isolation_forest": (ISOLATION_FOREST_DIR / "detector.pkl").exists(),
            "patchtst": (PATCHTST_MODEL_DIR / "config.json").exists()
            and (PATCHTST_MODEL_DIR / "model.pt").exists()
            and (PATCHTST_MODEL_DIR / "preprocessor.npz").exists(),
            "market_history": MARKET_HISTORY_PATH.exists(),
        }
    except Exception as exc:
        logger.error("Could not inspect model paths: %s", exc)
        return {
            "garch": False,
            "finbert": False,
            "isolation_forest": False,
            "patchtst": False,
            "market_history": False,
        }


def load_market_history() -> pd.DataFrame:
    """Load cached market history produced during Phase 5 artifact training."""
    try:
        if not MARKET_HISTORY_PATH.exists():
            return pd.DataFrame()
        df = pd.read_csv(MARKET_HISTORY_PATH, parse_dates=["date"])
        return df.sort_values(["symbol", "date"]).reset_index(drop=True)
    except Exception as exc:
        logger.error("Could not load market history: %s", exc)
        return pd.DataFrame()


def normalize_symbol(symbol: Optional[str]) -> str:
    """Normalize user/entity ticker text to the local market-history symbol format."""
    try:
        value = (symbol or "").strip().upper()
        aliases = {
            "RELIANCE": "RELIANCE.NS",
            "INFY": "INFY.NS",
            "INFOSYS": "INFY.NS",
            "TCS": "TCS.NS",
            "HDFC": "HDFCBANK.NS",
            "HDFCBANK": "HDFCBANK.NS",
        }
        if value in aliases:
            return aliases[value]
        if value and "." not in value and value.isalpha():
            return f"{value}.NS"
        return value
    except Exception as exc:
        logger.error("Could not normalize symbol: %s", exc)
        return ""


def get_close_prices(symbol: Optional[str], limit: int = 252) -> list[float]:
    """Return cached close prices for a symbol, newest window limited by ``limit``."""
    try:
        df = load_market_history()
        if df.empty:
            return []
        normalized = normalize_symbol(symbol)
        if not normalized:
            return []
        subset = df[df["symbol"] == normalized].sort_values("date")
        values = subset["close"].dropna().astype(float).tail(limit).tolist()
        return values
    except Exception as exc:
        logger.error("Could not load close prices: %s", exc)
        return []


def get_returns_data(symbols: Optional[list[str]] = None, limit: int = 252) -> dict[str, list[float]]:
    """Return cached daily return series for the requested symbols."""
    try:
        df = load_market_history()
        if df.empty:
            return {}
        requested = symbols or []
        results: dict[str, list[float]] = {}
        for symbol in requested:
            normalized = normalize_symbol(symbol)
            subset = df[df["symbol"] == normalized].sort_values("date")
            if subset.empty:
                continue
            returns = subset["close"].astype(float).pct_change().dropna().tail(limit).tolist()
            if returns:
                results[normalized] = returns
        return results
    except Exception as exc:
        logger.error("Could not load return data: %s", exc)
        return {}
