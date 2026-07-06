"""
Weaviate vector store client for financial documents.

Manages:
  - **FinancialDocumentChunk**: bill chunks, receipt chunks, invoice chunks, etc.

Uses the Weaviate v4 Python client (``weaviate-client>=4.9``).
"""

from __future__ import annotations

import logging
import hashlib
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import weaviate
from weaviate.classes.config import Configure, DataType, Property, VectorDistances
from weaviate.classes.query import Filter, MetadataQuery

from backend.config.settings import WEAVIATE_URL

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# Collection schemas
# ──────────────────────────────────────────────────────────────

FINANCIAL_DOCUMENT_CHUNK_PROPERTIES = [
    Property(name="text", data_type=DataType.TEXT, description="Chunk text content for vector search"),
    Property(name="user_id", data_type=DataType.TEXT, description="User ID (mandatory for isolation)"),
    Property(name="document_id", data_type=DataType.TEXT, description="Parent document ID"),
    Property(name="chunk_id", data_type=DataType.TEXT, description="Unique chunk identifier"),
    Property(name="file_id", data_type=DataType.TEXT, description="File ID from storage"),
    Property(name="merchant", data_type=DataType.TEXT, description="Merchant/vendor name"),
    Property(name="amount", data_type=DataType.NUMBER, description="Transaction amount"),
    Property(name="category", data_type=DataType.TEXT, description="Expense category"),
    Property(name="document_type", data_type=DataType.TEXT, description="Type: bill/receipt/invoice/csv"),
    Property(name="source_type", data_type=DataType.TEXT, description="Source: upload/api/import"),
    Property(name="created_at", data_type=DataType.TEXT, description="Chunk creation timestamp ISO-8601"),
    Property(name="document_date", data_type=DataType.TEXT, description="Document date YYYY-MM-DD"),
    Property(name="metadata", data_type=DataType.TEXT, description="JSON stringified metadata"),
    Property(name="checksum", data_type=DataType.TEXT, description="SHA-256 for deduplication"),
    Property(name="archived", data_type=DataType.BOOL, description="Whether the chunk has reduced retrieval priority"),
    Property(name="retrieval_priority", data_type=DataType.NUMBER, description="Conversational ranking multiplier"),
]


class FinancialWeaviateClient:
    """Manages Weaviate vector store for financial documents.

    Parameters
    ----------
    weaviate_url:
        Weaviate REST/gRPC URL.
    api_key:
        Weaviate API key (``None`` for local unauthenticated).
    """

    def __init__(
        self,
        weaviate_url: str | None = None,
        api_key: str | None = None,
    ) -> None:
        self._url = weaviate_url or WEAVIATE_URL
        self._api_key = api_key
        self._client: weaviate.WeaviateClient | None = None

    # ── Connection lifecycle ────────────────────────────────

    def connect(self) -> None:
        """Establish a connection to Weaviate."""
        try:
            headers: dict[str, str] = {}

            if self._api_key:
                self._client = weaviate.connect_to_weaviate_cloud(
                    cluster_url=self._url,
                    auth_credentials=weaviate.auth.AuthApiKey(self._api_key),
                    headers=headers,
                )
            else:
                parsed = urlparse(self._url) if self._url else None
                host = parsed.hostname if parsed and parsed.hostname else "localhost"
                port = parsed.port if parsed and parsed.port else 8080
                self._client = weaviate.connect_to_local(
                    host=host,
                    port=port,
                    grpc_port=50051,
                    headers=headers,
                    skip_init_checks=True,
                )

            self._client.connect()
            logger.info("Connected to Weaviate at %s", self._url or "localhost:8080")
        except Exception as exc:
            logger.error("Failed to connect to Weaviate: %s", exc)
            raise

    def close(self) -> None:
        """Close the Weaviate connection."""
        if self._client is not None:
            self._client.close()
            self._client = None
            logger.info("Weaviate connection closed.")

    @property
    def client(self) -> weaviate.WeaviateClient:
        """Return the active Weaviate client, raising if not connected."""
        if self._client is None:
            raise RuntimeError("Weaviate client is not connected. Call connect() first.")
        return self._client

    def __enter__(self) -> "FinancialWeaviateClient":
        self.connect()
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    # ── Collection management ───────────────────────────────

    def ensure_collections_exist(self) -> None:
        """Create FinancialDocumentChunk collection if it does not exist."""
        self.create_collection("FinancialDocumentChunk", FINANCIAL_DOCUMENT_CHUNK_PROPERTIES)
        self._ensure_collection_properties("FinancialDocumentChunk", FINANCIAL_DOCUMENT_CHUNK_PROPERTIES)
        logger.info("Ensured FinancialDocumentChunk collection exists.")

    def create_collection(
        self,
        name: str,
        properties: list[Property],
        vectorizer: str = "none",
        distance_metric: VectorDistances = VectorDistances.COSINE,
    ) -> None:
        """Create a Weaviate collection with the given schema.

        Parameters
        ----------
        name:
            Collection name.
        properties:
            List of ``Property`` objects defining the schema.
        vectorizer:
            Vectorizer module (``"none"`` for pre-computed embeddings).
        distance_metric:
            Vector distance metric.
        """
        try:
            if self.client.collections.exists(name):
                logger.debug("Collection '%s' already exists.", name)
                return

            vector_index_config = Configure.VectorIndex.hnsw(distance_metric=distance_metric)
            vectorizer_config = Configure.Vectorizer.none()

            self.client.collections.create(
                name=name,
                properties=properties,
                vectorizer_config=vectorizer_config,
                vector_index_config=vector_index_config,
                generative_config=None,
            )
            logger.info("Created collection '%s' with %d properties.", name, len(properties))
        except Exception as exc:
            logger.error("Failed to create collection '%s': %s", name, exc)
            raise

    def _ensure_collection_properties(
        self, name: str, expected_properties: list[Property]
    ) -> None:
        """Ensure all expected properties exist in the collection.

        Adds missing properties without removing existing ones.

        Parameters
        ----------
        name:
            Collection name.
        expected_properties:
            List of expected ``Property`` objects.
        """
        try:
            collection = self.client.collections.get(name)
            config = collection.config.get()
            existing_names = {p.name for p in getattr(config, "properties", [])}

            for prop in expected_properties:
                if prop.name not in existing_names:
                    collection.config.add_property(prop)
                    logger.info("Added property '%s' to collection '%s'.", prop.name, name)
        except Exception as exc:
            logger.warning("Could not ensure properties for '%s': %s", name, exc)

    def insert_chunk(
        self,
        user_id: str,
        document_id: str,
        chunk_id: str,
        text: str,
        vector: list[float] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Insert a financial document chunk into the collection.

        Parameters
        ----------
        user_id:
            User ID (mandatory for isolation).
        document_id:
            Parent document ID.
        chunk_id:
            Unique chunk identifier.
        text:
            Chunk text content.
        vector:
            Pre-computed embedding vector (optional).
        metadata:
            Dictionary with merchant, amount, category, etc.
        """
        if metadata is None:
            metadata = {}

        import json
        from datetime import datetime

        try:
            collection = self.client.collections.get("FinancialDocumentChunk")
            checksum = metadata.get("checksum") or hashlib.sha256(text.encode("utf-8")).hexdigest()
            if collection.query.fetch_object_by_id(str(chunk_id)):
                logger.debug("Financial chunk '%s' already indexed.", chunk_id)
                return
            if vector is None:
                from backend.rag.embeddings.embedder import EmbeddingService

                vector = EmbeddingService().embed_text(text)
            
            payload = {
                "user_id": user_id,
                "document_id": str(document_id),
                "chunk_id": str(chunk_id),
                "text": text,
                "file_id": metadata.get("file_id", ""),
                "merchant": metadata.get("merchant", ""),
                "amount": float(metadata.get("amount") or 0.0),
                "category": metadata.get("category", ""),
                "document_type": metadata.get("document_type", "bill"),
                "source_type": metadata.get("source_type", "upload"),
                "created_at": datetime.utcnow().isoformat(),
                "document_date": metadata.get("document_date", ""),
                "metadata": json.dumps(metadata),
                "checksum": checksum,
                "archived": bool(metadata.get("archived", False)),
                "retrieval_priority": float(metadata.get("retrieval_priority", 1.0)),
            }
            
            if vector:
                collection.data.insert(
                    uuid=str(chunk_id),
                    properties=payload,
                    vector=vector,
                )
            else:
                collection.data.insert(uuid=str(chunk_id), properties=payload)
            
            logger.debug(
                "Inserted chunk '%s' for user '%s' into FinancialDocumentChunk.",
                chunk_id,
                user_id,
            )
        except Exception as exc:
            logger.error(
                "Failed to insert chunk '%s' for user '%s': %s",
                chunk_id,
                user_id,
                exc,
            )
            raise

    def search_chunks(
        self,
        user_id: str,
        query_vector: list[float],
        limit: int = 10,
        where_filter: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Search financial document chunks by vector similarity.

        Filters results by user_id for security.

        Parameters
        ----------
        user_id:
            User ID (mandatory).
        query_vector:
            Query embedding vector.
        limit:
            Maximum results to return.
        where_filter:
            Additional filter conditions (e.g., merchant, category).

        Returns
        -------
        List of matched chunks with metadata.
        """
        try:
            collection = self.client.collections.get("FinancialDocumentChunk")

            # Build filter: always filter by user_id for isolation
            filters = Filter.by_property("user_id").equal(user_id)
            
            # Add optional merchant filter
            if where_filter and where_filter.get("merchant"):
                filters = filters & Filter.by_property("merchant").equal(where_filter["merchant"])
            
            # Add optional category filter
            if where_filter and where_filter.get("category"):
                filters = filters & Filter.by_property("category").equal(where_filter["category"])

            results = collection.query.near_vector(
                near_vector=query_vector,
                limit=limit,
                filters=filters,
                return_metadata=MetadataQuery(distance=True),
                return_properties=["text", "user_id", "chunk_id", "file_id", "merchant", "amount", "category", "document_date", "metadata", "archived", "retrieval_priority"],
            )

            output: list[dict[str, Any]] = []
            for obj in results.objects:
                props = obj.properties
                output.append({
                    "id": obj.uuid,
                    "text": props.get("text", ""),
                    "user_id": props.get("user_id", ""),
                    "chunk_id": props.get("chunk_id", ""),
                    "file_id": props.get("file_id", ""),
                    "merchant": props.get("merchant", ""),
                    "amount": props.get("amount"),
                    "category": props.get("category", ""),
                    "document_date": props.get("document_date", ""),
                    "metadata": props.get("metadata", "{}"),
                    "archived": props.get("archived", False),
                    "retrieval_priority": props.get("retrieval_priority", 1.0),
                    "distance": obj.metadata.distance if obj.metadata else None,
                })

            logger.debug(
                "Search returned %d chunks for user '%s'.",
                len(output),
                user_id,
            )
            return output
        except Exception as exc:
            logger.error(
                "Failed to search chunks for user '%s': %s",
                user_id,
                exc,
            )
            return []

    def delete_user_chunks(self, user_id: str) -> int:
        """Delete all chunks for a user (e.g., on account deletion).

        Parameters
        ----------
        user_id:
            User ID to delete.

        Returns
        -------
        Number of deleted chunks.
        """
        try:
            collection = self.client.collections.get("FinancialDocumentChunk")
            
            # Delete all objects matching user_id
            result = collection.data.delete_many(
                where=Filter.by_property("user_id").equal(user_id)
            )

            deleted_count = getattr(result, "successful", getattr(result, "number_deleted", 0))
            logger.info("Deleted %d chunks for user '%s'.", deleted_count, user_id)
            return deleted_count
        except Exception as exc:
            logger.error("Failed to delete chunks for user '%s': %s", user_id, exc)
            return 0
