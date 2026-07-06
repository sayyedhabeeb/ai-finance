"""AI Financial Brain data pipeline package.

Exports are loaded lazily to avoid importing heavy optional dependencies
unless the specific pipeline is requested.
"""
from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "MarketDataIngestionPipeline",
    "NewsIngestionPipeline",
    "RAGUpdatePipeline",
    "PipelineScheduler",
]


def __getattr__(name: str) -> Any:
    if name == "MarketDataIngestionPipeline":
        return import_module("pipelines.market_data.ingestion").MarketDataIngestionPipeline
    if name == "NewsIngestionPipeline":
        return import_module("pipelines.news_ingestion.fetcher").NewsIngestionPipeline
    if name == "RAGUpdatePipeline":
        return import_module("pipelines.rag_updates.updater").RAGUpdatePipeline
    if name == "PipelineScheduler":
        return import_module("pipelines.scheduled.scheduler").PipelineScheduler
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

