"""Build Phase 5 ML artifacts from real market data.

This script downloads recent NSE market history, trains/saves the lightweight
local artifacts used by the running agents, and logs training runs to MLflow
when the local MLflow server is available.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
MODELS_DIR = PROJECT_ROOT / "models"
MARKET_HISTORY_PATH = MODELS_DIR / "market_history.csv"
TRACKING_URI = "http://localhost:5000"
TICKERS = ["RELIANCE.NS", "INFY.NS", "TCS.NS"]


def _configure_mlflow() -> None:
    """Configure MLflow tracking if MLflow is importable."""
    try:
        import mlflow

        mlflow.set_tracking_uri(TRACKING_URI)
    except Exception as exc:
        logger.warning("MLflow tracking unavailable: %s", exc)


def _download_market_data() -> pd.DataFrame:
    """Download market data from Yahoo Finance and return long-form OHLCV rows."""
    try:
        import yfinance as yf

        raw = yf.download(TICKERS, period="2y", auto_adjust=True, progress=False, threads=False)
        if raw.empty:
            raise RuntimeError("Downloaded market data was empty.")

        frames: list[pd.DataFrame] = []
        for ticker in TICKERS:
            ticker_df = pd.DataFrame(
                {
                    "date": raw.index,
                    "symbol": ticker,
                    "open": raw[("Open", ticker)].astype(float).values,
                    "high": raw[("High", ticker)].astype(float).values,
                    "low": raw[("Low", ticker)].astype(float).values,
                    "close": raw[("Close", ticker)].astype(float).values,
                    "volume": raw[("Volume", ticker)].fillna(0).astype(float).values,
                }
            ).dropna()
            if not ticker_df.empty:
                frames.append(ticker_df)

        if not frames:
            raise RuntimeError("No ticker data was available after cleanup.")
        result = pd.concat(frames, ignore_index=True)
        MODELS_DIR.mkdir(exist_ok=True)
        result.to_csv(MARKET_HISTORY_PATH, index=False)
        return result
    except Exception as exc:
        logger.error("Market data download failed: %s", exc)
        raise


def _train_garch(history: pd.DataFrame) -> None:
    """Train and save the GARCH artifact from cached market returns."""
    try:
        import mlflow

        from backend.ml_models.risk.garch import GARCHRiskModeler

        close = history[history["symbol"] == "INFY.NS"].sort_values("date")["close"].astype(float)
        returns = close.pct_change().dropna()
        modeler = GARCHRiskModeler(mean="Constant")
        modeler.fit_model(
            returns,
            model_type="GARCH",
            show_warning=False,
            mlflow_experiment="Phase5-GARCH",
            mlflow_run_name="garch_infy_daily_returns",
        )
        artifact_dir = MODELS_DIR / "garch"
        artifact_dir.mkdir(exist_ok=True)
        modeler.save(str(artifact_dir / "model.pkl"))
        try:
            mlflow.set_experiment("Phase5-GARCH")
            with mlflow.start_run(run_name="garch_artifact_manifest"):
                mlflow.log_artifact(str(artifact_dir / "model.pkl"), artifact_path="garch")
        except Exception as exc:
            logger.warning("GARCH artifact MLflow logging failed: %s", exc)
    except Exception as exc:
        logger.error("GARCH artifact build failed: %s", exc)
        raise


def _train_isolation_forest(history: pd.DataFrame) -> None:
    """Train and save the Isolation Forest artifact from multi-asset returns."""
    try:
        from backend.ml_models.anomaly.isolation_forest import FinancialAnomalyDetector

        pivot = history.pivot(index="date", columns="symbol", values="close").sort_index()
        returns = pivot.pct_change().dropna()
        detector = FinancialAnomalyDetector(contamination=0.05, mlflow_experiment="Phase5-IsolationForest")
        detector.detect_anomalies(returns, fit=True)
        artifact_dir = MODELS_DIR / "isolation_forest"
        detector.save(str(artifact_dir))
    except Exception as exc:
        logger.error("Isolation Forest artifact build failed: %s", exc)
        raise


def _train_patchtst(history: pd.DataFrame) -> None:
    """Train and save the PatchTST artifact from INFY OHLCV history."""
    try:
        from backend.ml_models.forecasting.patchtst import PatchTSTForecaster

        df = history[history["symbol"] == "INFY.NS"].copy().sort_values("date")
        df = df.set_index("date")[["open", "high", "low", "close", "volume"]]
        forecaster = PatchTSTForecaster(
            context_length=64,
            forecast_horizon=30,
            patch_len=8,
            stride=4,
            d_model=32,
            n_heads=4,
            n_layers=1,
            d_ff=64,
            dropout=0.1,
            batch_size=16,
            learning_rate=1e-3,
            device="cpu",
            mlflow_experiment=None,
        )
        history_info = forecaster.train(df, n_epochs=3, val_split=0.2, patience=2, verbose=False)
        artifact_dir = MODELS_DIR / "patchtst"
        forecaster.save(str(artifact_dir))
        with open(artifact_dir / "training_history.json", "w", encoding="utf-8") as fh:
            json.dump(history_info, fh, indent=2)
        try:
            import mlflow

            mlflow.set_experiment("Phase5-PatchTST")
            with mlflow.start_run(run_name="patchtst_infy_30d"):
                if history_info.get("train_loss"):
                    mlflow.log_metric("final_train_loss", float(history_info["train_loss"][-1]))
                if history_info.get("val_loss"):
                    mlflow.log_metric("final_val_loss", float(history_info["val_loss"][-1]))
                mlflow.log_params(
                    {
                        "context_length": 64,
                        "forecast_horizon": 30,
                        "d_model": 32,
                        "n_layers": 1,
                        "ticker": "INFY.NS",
                    }
                )
                mlflow.log_artifacts(str(artifact_dir), artifact_path="patchtst")
        except Exception as exc:
            logger.warning("PatchTST MLflow artifact logging failed: %s", exc)
    except Exception as exc:
        logger.error("PatchTST artifact build failed: %s", exc)
        raise


def main() -> None:
    """Build all local Phase 5 artifacts."""
    logging.basicConfig(level=logging.INFO)
    _configure_mlflow()
    history = _download_market_data()
    _train_garch(history)
    _train_isolation_forest(history)
    _train_patchtst(history)
    print("Phase 5 artifacts built successfully.")


if __name__ == "__main__":
    main()
