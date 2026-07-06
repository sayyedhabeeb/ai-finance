"""Financial document RAG module."""

from .weaviate_client import FinancialWeaviateClient, FINANCIAL_DOCUMENT_CHUNK_PROPERTIES

__all__ = [
    "FinancialWeaviateClient",
    "FINANCIAL_DOCUMENT_CHUNK_PROPERTIES",
]
