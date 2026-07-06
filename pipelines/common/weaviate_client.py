"""Minimal Weaviate schema client for pipeline bootstrap tasks.

This module focuses on one responsibility: ensuring required classes exist.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from backend.config.settings import WEAVIATE_URL

logger = logging.getLogger(__name__)


_MARKET_DOCUMENTS_CLASS: dict[str, Any] = {
    "class": "MarketDocuments",
    "description": "Market research reports, filings, and analysis chunks.",
    "vectorizer": "none",
    "properties": [
        {"name": "content", "dataType": ["text"], "description": "Full chunk content"},
        {"name": "title", "dataType": ["text"], "description": "Document title"},
        {"name": "source", "dataType": ["text"], "description": "Source URL or path"},
        {"name": "docType", "dataType": ["text"], "description": "Document type"},
        {"name": "date", "dataType": ["text"], "description": "Document date (YYYY-MM-DD)"},
        {"name": "tickerSymbols", "dataType": ["text[]"], "description": "Related ticker symbols"},
        {"name": "sector", "dataType": ["text"], "description": "Sector label"},
        {"name": "sentimentScore", "dataType": ["number"], "description": "Sentiment score"},
        {"name": "text", "dataType": ["text"], "description": "Alias text field for retrieval"},
        {"name": "checksum", "dataType": ["text"], "description": "Checksum for deduplication"},
        {"name": "docId", "dataType": ["text"], "description": "Document identifier"},
        {"name": "chunkIndex", "dataType": ["number"], "description": "Chunk index"},
    ],
}

_NEWS_DOCUMENTS_CLASS: dict[str, Any] = {
    "class": "NewsDocuments",
    "description": "News articles and commentary chunks for market sentiment/RAG.",
    "vectorizer": "none",
    "properties": [
        {"name": "content", "dataType": ["text"], "description": "Article content"},
        {"name": "title", "dataType": ["text"], "description": "Article title"},
        {"name": "source", "dataType": ["text"], "description": "Publisher/source"},
        {"name": "publishDate", "dataType": ["text"], "description": "Publish date (YYYY-MM-DD)"},
        {"name": "tickers", "dataType": ["text[]"], "description": "Related ticker symbols"},
        {"name": "sentiment", "dataType": ["number"], "description": "Sentiment score"},
        {"name": "summary", "dataType": ["text"], "description": "Article summary"},
        {"name": "text", "dataType": ["text"], "description": "Alias text field for retrieval"},
        {"name": "checksum", "dataType": ["text"], "description": "Checksum for deduplication"},
        {"name": "docId", "dataType": ["text"], "description": "Document identifier"},
        {"name": "chunkIndex", "dataType": ["number"], "description": "Chunk index"},
    ],
}

_REQUIRED_CLASSES: list[dict[str, Any]] = [
    _MARKET_DOCUMENTS_CLASS,
    _NEWS_DOCUMENTS_CLASS,
]


class WeaviateSchemaClient:
    """Small REST client for Weaviate schema bootstrap operations."""

    def __init__(self, weaviate_url: str = WEAVIATE_URL, timeout_seconds: float = 20.0) -> None:
        self._base_url = weaviate_url.rstrip("/")
        self._timeout = timeout_seconds

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        with httpx.Client(timeout=self._timeout) as client:
            response = client.request(method=method, url=f"{self._base_url}{path}", **kwargs)
            response.raise_for_status()
            return response

    def get_schema(self) -> dict[str, Any]:
        """Fetch full schema from ``/v1/schema``."""
        return self._request("GET", "/v1/schema").json()

    def ensure_schema(self) -> list[str]:
        """Ensure ``MarketDocuments`` and ``NewsDocuments`` classes exist.

        Returns
        -------
        list[str]
            Names of classes created during this call.
        """
        schema = self.get_schema()
        classes = schema.get("classes", [])
        existing = {cls.get("class") for cls in classes if isinstance(cls, dict)}

        created: list[str] = []
        for class_def in _REQUIRED_CLASSES:
            class_name = class_def["class"]
            if class_name in existing:
                continue

            self._request("POST", "/v1/schema", json=class_def)
            created.append(class_name)
            logger.info("Created Weaviate class: %s", class_name)

        if created:
            logger.info("Weaviate schema ensured. Created: %s", created)
        else:
            logger.info("Weaviate schema already up to date.")
        return created


def ensure_schema(weaviate_url: str = WEAVIATE_URL) -> list[str]:
    """Convenience helper to bootstrap required Weaviate classes."""
    return WeaviateSchemaClient(weaviate_url=weaviate_url).ensure_schema()
