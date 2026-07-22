"""Financial document RAG module."""

from .weaviate_client import FINANCIAL_DOCUMENT_CHUNK_PROPERTIES, FinancialWeaviateClient

__all__ = [
    "FinancialWeaviateClient",
    "FINANCIAL_DOCUMENT_CHUNK_PROPERTIES",
]
