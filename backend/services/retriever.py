"""Shared retrieval service for agent-side RAG context."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

from backend.config.settings import (
    DATA_RETENTION_DAYS,
    RAG_CACHE_TTL,
    RAG_DEFAULT_DAYS,
    RAG_TOP_K,
    WEAVIATE_URL,
    get_settings,
)
from backend.rag.embeddings.embedder import EmbeddingService
from backend.rag.market.weaviate_client import MarketWeaviateClient
from backend.rag.models import RetrievalResult
from backend.observability.metrics import (
    RETRIEVAL_EMPTY_TOTAL,
    RETRIEVAL_LATENCY_SECONDS,
    WEAVIATE_QUERY_LATENCY_SECONDS,
)
from backend.services.query_parser import entity_aliases, parse_query

logger = logging.getLogger(__name__)


def _safe_int(value: Any, default: int, minimum: int = 1) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, parsed)


def _collection_date_field(collection: str) -> str | None:
    if collection == "MarketDocuments":
        return "date"
    if collection == "NewsDocuments":
        return "publishDate"
    return None


def _freshness_filters(collection: str, days: int) -> dict[str, Any] | None:
    if collection == "NewsDocuments":
        return None

    field = _collection_date_field(collection)
    if field is None:
        return None

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    return {field: {"$gte": cutoff}}


MIN_RELEVANCE_SCORE = 0.34
MIN_ENTITY_RELEVANCE_SCORE = 0.42


def _cache_key(collection: str, query: str, top_k: int, days: int, entity: str = "") -> str:
    digest = hashlib.sha256(query.strip().lower().encode("utf-8")).hexdigest()
    return f"rag:v3:{collection}:{digest}:{top_k}:{days}:{entity.upper()}"


@lru_cache(maxsize=1)
def _get_cache_client() -> Any | None:
    settings = get_settings()
    redis_url = getattr(settings, "redis_url", "")
    if not redis_url:
        logger.warning("Retriever cache disabled: REDIS_URL is not configured.")
        return None

    try:
        import redis

        client = redis.Redis.from_url(redis_url, decode_responses=True)
        client.ping()
        return client
    except Exception as exc:
        logger.warning("Retriever cache disabled: %s", exc)
        return None


@lru_cache(maxsize=1)
def _get_embedder() -> EmbeddingService:
    return EmbeddingService()


def _cache_get(key: str) -> list[dict[str, Any]] | None:
    client = _get_cache_client()
    if client is None:
        return None

    try:
        raw = client.get(key)
        if raw:
            loaded = json.loads(raw)
            if isinstance(loaded, list):
                return loaded
    except Exception:
        logger.debug("Retriever cache read failed for key=%s", key)
    return None


def _cache_set(key: str, value: list[dict[str, Any]]) -> None:
    client = _get_cache_client()
    if client is None:
        return

    ttl = _safe_int(RAG_CACHE_TTL, 120)
    try:
        client.setex(key, ttl, json.dumps(value))
    except Exception:
        logger.debug("Retriever cache write failed for key=%s", key)


def _result_to_dict(item: RetrievalResult) -> dict[str, Any]:
    return {
        "doc_id": item.doc_id,
        "chunk_id": item.chunk_id,
        "title": item.title,
        "source": item.source,
        "content": item.content,
        "score": item.score,
        "doc_type": item.doc_type,
        "metadata": item.metadata,
        "highlight": item.highlight,
    }


def _result_date_key(item: RetrievalResult) -> str:
    metadata = item.metadata or {}
    return str(metadata.get("date", ""))


def _normalise_ticker(value: Any) -> str:
    return str(value or "").upper().replace(".NS", "").replace(".BO", "").strip()


def _metadata_tickers(item: RetrievalResult) -> set[str]:
    metadata = item.metadata or {}
    raw = (
        metadata.get("tickerSymbols")
        or metadata.get("tickers")
        or metadata.get("ticker")
        or metadata.get("entity")
        or []
    )
    if isinstance(raw, str):
        raw_values = [raw]
    else:
        raw_values = list(raw) if isinstance(raw, (list, tuple, set)) else []
    return {_normalise_ticker(value) for value in raw_values if _normalise_ticker(value)}


def _query_terms(query: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-zA-Z0-9]+", query.lower())
        if len(token) > 2
    }


def _keyword_overlap(query: str, item: RetrievalResult) -> float:
    terms = _query_terms(query)
    if not terms:
        return 0.0
    text = f"{item.title} {item.content}".lower()
    matched = sum(1 for term in terms if term in text)
    return matched / max(1, len(terms))


def _freshness_score(item: RetrievalResult) -> float:
    raw_date = _result_date_key(item)[:10]
    try:
        dt = datetime.fromisoformat(raw_date).replace(tzinfo=timezone.utc)
    except ValueError:
        return 0.0
    age_days = max(0, (datetime.now(timezone.utc) - dt).days)
    return max(0.0, 1.0 - (age_days / 30.0))


def _matches_entity(item: RetrievalResult, entity: str) -> bool:
    if not entity:
        return True
    aliases = {_normalise_ticker(alias) for alias in entity_aliases(entity)}
    tickers = _metadata_tickers(item)
    if tickers and aliases.intersection(tickers):
        return True
    haystack = f"{item.title} {item.content}".upper()
    return any(alias and alias in haystack for alias in aliases)


def _build_entity_filters(collection: str, parsed: Any) -> dict[str, Any] | None:
    ticker = _normalise_ticker(getattr(parsed, "ticker", ""))
    if not ticker:
        return None

    ticker_values = sorted({ticker, f"{ticker}.NS", f"{ticker}.BO"})
    if collection == "MarketDocuments":
        return {"tickerSymbols": {"$in": ticker_values}}
    if collection == "NewsDocuments":
        return {"tickers": {"$in": ticker_values}}
    return None


def _merge_filters(*filters: dict[str, Any] | None) -> dict[str, Any] | None:
    present = [item for item in filters if item]
    if not present:
        return None
    if len(present) == 1:
        return present[0]
    return {"$and": present}


def _rerank_and_filter(
    results: list[RetrievalResult],
    query: str,
    entity: str,
    top_k: int,
) -> tuple[list[RetrievalResult], int]:
    threshold = MIN_ENTITY_RELEVANCE_SCORE if entity else MIN_RELEVANCE_SCORE
    accepted: list[RetrievalResult] = []
    rejected = 0

    for item in results:
        if entity and not _matches_entity(item, entity):
            rejected += 1
            continue
        hybrid_score = (
            0.55 * float(item.score or 0.0)
            + 0.30 * _keyword_overlap(query, item)
            + 0.15 * _freshness_score(item)
        )
        item.score = max(0.0, min(1.0, hybrid_score))
        if item.score >= threshold:
            accepted.append(item)
        else:
            rejected += 1

    accepted.sort(key=lambda item: (item.score, _result_date_key(item)), reverse=True)
    return accepted[:top_k], rejected


def retrieve(
    collection: str,
    query: str,
    top_k: int | None = 5,
    days: int | None = 7,
    query_info: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Retrieve top-k relevant documents from the target collection."""
    start = time.perf_counter()
    if not query or not query.strip():
        RETRIEVAL_EMPTY_TOTAL.labels(collection=collection).inc()
        RETRIEVAL_LATENCY_SECONDS.labels(collection=collection, status="empty_query").observe(
            time.perf_counter() - start
        )
        return []

    collection_name = collection
    resolved_top_k = _safe_int(top_k or RAG_TOP_K or 5, 5)
    resolved_days = _safe_int(days or RAG_DEFAULT_DAYS or 7, 7)
    parsed = parse_query(query)
    if query_info:
        parsed = parse_query(query)
        explicit_tickers = query_info.get("tickers") or []
        explicit_ticker = explicit_tickers[0] if explicit_tickers else ""
        entity_override = (
            query_info.get("entity")
            or query_info.get("ticker")
            or query_info.get("index")
            or explicit_ticker
        )
        ticker_override = (
            query_info.get("ticker")
            or query_info.get("entity")
            or query_info.get("index")
            or explicit_ticker
        )
        if entity_override or ticker_override:
            from dataclasses import replace

            parsed = replace(
                parsed,
                entity=str(entity_override or parsed.entity).upper(),
                ticker=str(ticker_override or parsed.ticker).upper(),
            )

    cache_key = _cache_key(collection_name, query, resolved_top_k, resolved_days, parsed.entity)

    cached = _cache_get(cache_key)
    if cached is not None:
        RETRIEVAL_LATENCY_SECONDS.labels(collection=collection_name, status="cache_hit").observe(
            time.perf_counter() - start
        )
        return cached

    try:
        filters = _merge_filters(
            _freshness_filters(collection_name, resolved_days),
            _build_entity_filters(collection_name, parsed),
        )
        if parsed.entity:
            logger.info("Detected entity: %s", parsed.entity)
            logger.info("Filtered retrieval to ticker %s", parsed.ticker or parsed.entity)
        embedder = _get_embedder()
        query_vector: list[float] | None = None
        try:
            query_vector = embedder.embed_text(query)
        except Exception as exc:
            logger.warning("Embedding unavailable; falling back to BM25 retrieval: %s", exc)

        with MarketWeaviateClient(weaviate_url=WEAVIATE_URL) as wv:
            if query_vector is not None:
                try:
                    wv_start = time.perf_counter()
                    results = wv.hybrid_search(
                        query=query,
                        collection_name=collection_name,
                        query_vector=query_vector,
                        alpha=0.65,
                        filters=filters,
                        limit=resolved_top_k * 3,
                    )
                    WEAVIATE_QUERY_LATENCY_SECONDS.labels(
                        operation="hybrid_search",
                        collection=collection_name,
                        status="success",
                    ).observe(time.perf_counter() - wv_start)
                except Exception as exc:
                    WEAVIATE_QUERY_LATENCY_SECONDS.labels(
                        operation="hybrid_search",
                        collection=collection_name,
                        status="failure",
                    ).observe(time.perf_counter() - wv_start if "wv_start" in locals() else 0)
                    logger.warning(
                        "Hybrid retrieval failed for %s: %s",
                        collection_name,
                        exc,
                        exc_info=True,
                    )
                    results = []

                results, rejected = _rerank_and_filter(
                    results, query, parsed.entity, resolved_top_k
                )
                if not results:
                    logger.warning("Hybrid retrieval returned weak docs for %s; falling back to BM25.", collection_name)
                    wv_start = time.perf_counter()
                    results = wv.search(
                        query=query,
                        collection_name=collection_name,
                        query_vector=None,
                        filters=filters,
                        limit=resolved_top_k * 3,
                    )
                    WEAVIATE_QUERY_LATENCY_SECONDS.labels(
                        operation="bm25_search",
                        collection=collection_name,
                        status="success",
                    ).observe(time.perf_counter() - wv_start)
                    results, bm25_rejected = _rerank_and_filter(
                        results, query, parsed.entity, resolved_top_k
                    )
                    rejected += bm25_rejected
            else:
                wv_start = time.perf_counter()
                results = wv.search(
                    query=query,
                    collection_name=collection_name,
                    query_vector=None,
                    filters=filters,
                    limit=resolved_top_k * 3,
                )
                WEAVIATE_QUERY_LATENCY_SECONDS.labels(
                    operation="bm25_search",
                    collection=collection_name,
                    status="success",
                ).observe(time.perf_counter() - wv_start)
                results, rejected = _rerank_and_filter(
                    results, query, parsed.entity, resolved_top_k
                )

        if not results:
            logger.warning("RAG retriever returned 0 docs for collection=%s", collection_name)
            RETRIEVAL_EMPTY_TOTAL.labels(collection=collection_name).inc()
            RETRIEVAL_LATENCY_SECONDS.labels(collection=collection_name, status="empty").observe(
                time.perf_counter() - start
            )
            return []

        payload = [_result_to_dict(item) for item in results[:resolved_top_k]]
        if not payload:
            logger.warning("RAG retriever returned empty payload for collection=%s", collection_name)
            RETRIEVAL_EMPTY_TOTAL.labels(collection=collection_name).inc()
            RETRIEVAL_LATENCY_SECONDS.labels(collection=collection_name, status="empty").observe(
                time.perf_counter() - start
            )
            return []

        logger.info("Retrieved %d relevant docs", len(payload))
        if "rejected" in locals() and rejected:
            logger.info("Rejected %d low-relevance docs", rejected)
        _cache_set(cache_key, payload)
        RETRIEVAL_LATENCY_SECONDS.labels(collection=collection_name, status="success").observe(
            time.perf_counter() - start
        )
        return payload
    except Exception as exc:
        WEAVIATE_QUERY_LATENCY_SECONDS.labels(
            operation="retrieve",
            collection=collection_name,
            status="failure",
        ).observe(time.perf_counter() - start)
        RETRIEVAL_LATENCY_SECONDS.labels(collection=collection_name, status="failure").observe(
            time.perf_counter() - start
        )
        logger.warning(
            "RAG retrieve failed for collection=%s: %s",
            collection_name,
            exc,
            exc_info=True,
        )
        return []


def cleanup_old_documents(
    collection: str,
    retention_days: int | None = None,
) -> int:
    """Report stale vector documents without deleting financial history."""
    days = _safe_int(retention_days or DATA_RETENTION_DAYS, DATA_RETENTION_DAYS)
    field = _collection_date_field(collection)
    if field is None:
        logger.warning("Cleanup skipped for unsupported collection: %s", collection)
        return 0

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    stale = 0

    try:
        with MarketWeaviateClient(weaviate_url=WEAVIATE_URL) as wv:
            col = wv.client.collections.get(collection)
            response = col.query.fetch_objects(limit=5000)
            for obj in response.objects:
                raw_date = str((obj.properties or {}).get(field, ""))
                if raw_date and raw_date[:10] < cutoff:
                    stale += 1
    except Exception as exc:
        logger.warning(
            "Cleanup failed for collection=%s: %s",
            collection,
            exc,
        )
        return 0

    logger.info(
        "Vector retention scan collection=%s stale=%s retention_days=%s action=preserved",
        collection,
        stale,
        days,
    )
    return stale


async def retrieve_financial_documents(
    db,
    query: str,
    user_id: str,
    top_k: int = 5,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Retrieve financial document chunks for a user.

    Supports semantic search via embeddings and keyword matching.

    Args:
        db: Database connection
        query: Search query
        user_id: User ID for isolation
        top_k: Number of results to return
        filters: Additional filters (merchant, category, date range)

    Returns:
        List of matching document chunks with metadata.
    """
    start = time.perf_counter()
    collection_name = "FinancialDocumentChunk"
    if not query or not query.strip() or not user_id:
        RETRIEVAL_EMPTY_TOTAL.labels(collection=collection_name).inc()
        RETRIEVAL_LATENCY_SECONDS.labels(collection=collection_name, status="empty_query").observe(
            time.perf_counter() - start
        )
        return []

    try:
        embedder = _get_embedder()
        query_vector = None

        try:
            query_vector = embedder.embed_text(query)
        except Exception as exc:
            logger.warning("Financial document embedding failed, using keyword match: %s", exc)

        stop_words = {
            "about", "all", "and", "buy", "did", "for", "from", "have", "how",
            "last", "my", "show", "the", "uploaded", "was", "what", "when",
        }
        query_terms = [
            term for term in re.findall(r"[a-zA-Z0-9]+", query.lower())
            if len(term) > 2 and term not in stop_words
        ]
        broad_recall = bool(
            re.search(r"\b(show|list|summari[sz]e|analy[sz]e)\b", query, re.IGNORECASE)
            and re.search(r"\b(expenses?|reports?|documents?|bills?)\b", query, re.IGNORECASE)
        )

        semantic_by_chunk: dict[str, float] = {}
        if query_vector:
            try:
                from backend.rag.financial.weaviate_client import FinancialWeaviateClient

                with FinancialWeaviateClient(weaviate_url=WEAVIATE_URL) as wv:
                    vector_hits = wv.search_chunks(
                        user_id=user_id,
                        query_vector=query_vector,
                        limit=top_k * 3,
                        where_filter=filters,
                    )
                for hit in vector_hits:
                    distance = hit.get("distance")
                    if hit.get("chunk_id"):
                        similarity = 1.0 - float(distance or 0.0)
                        semantic_by_chunk[str(hit["chunk_id"])] = max(0.0, min(1.0, similarity))
            except Exception as exc:
                logger.warning("Financial Weaviate retrieval unavailable, using PostgreSQL: %s", exc)

        # Build SQL query
        sql_parts = [
            "SELECT fdc.id, fdc.chunk_text, fdc.metadata, fdc.archived_at,",
            "       fdc.retrieval_priority, fd.file_id, fd.original_filename,",
            "       fd.document_type, fd.upload_timestamp",
            "FROM financial_document_chunks fdc",
            "JOIN financial_documents fd ON fdc.document_id = fd.id",
            "WHERE fdc.user_id = $1",
        ]

        params = [user_id]
        param_idx = 2

        # Apply filters
        if filters:
            if filters.get("merchant"):
                sql_parts.append(f"AND fdc.metadata->>'merchant' ILIKE ${param_idx}")
                params.append(filters["merchant"])
                param_idx += 1

            if filters.get("category"):
                sql_parts.append(f"AND fdc.metadata->>'category' = ${param_idx}")
                params.append(filters["category"])
                param_idx += 1

            if filters.get("date_from"):
                sql_parts.append(f"AND fd.upload_timestamp >= ${param_idx}")
                params.append(filters["date_from"])
                param_idx += 1

            if filters.get("date_to"):
                sql_parts.append(f"AND fd.upload_timestamp <= ${param_idx}")
                params.append(filters["date_to"])
                param_idx += 1

            if filters.get("document_type"):
                sql_parts.append(f"AND fd.document_type = ${param_idx}")
                params.append(filters["document_type"])
                param_idx += 1

        # Match any meaningful term. Requiring every word makes natural
        # questions such as "What medicine did I buy last week?" miss bills.
        if query_terms and not broad_recall:
            tsquery = " | ".join(query_terms)
            semantic_clause = ""
            if semantic_by_chunk:
                semantic_clause = f" OR fdc.id = ANY(${param_idx + 2}::uuid[])"
            sql_parts.append(
                f"""AND (
                    to_tsvector('english', fdc.chunk_text) @@ to_tsquery('english', ${param_idx})
                    OR fdc.chunk_text ILIKE ${param_idx + 1}
                    OR COALESCE(fdc.metadata::text, '') ILIKE ${param_idx + 1}
                    OR fd.original_filename ILIKE ${param_idx + 1}
                    {semantic_clause}
                )"""
            )
            params.extend([tsquery, f"%{query_terms[0]}%"])
            param_idx += 2
            if semantic_by_chunk:
                params.append(list(semantic_by_chunk))
                param_idx += 1

        # Order by relevance and recency
        sql_parts.append(
            "ORDER BY fdc.retrieval_priority DESC, fd.upload_timestamp DESC LIMIT $"
            + str(param_idx)
        )
        params.append(top_k * 4)

        sql = " ".join(sql_parts)
        if hasattr(db, "fetch_all"):
            rows = await db.fetch_all(sql, *params)
        else:
            rows = await db.fetch(sql, *params)

        results = []
        for row in rows:
            chunk_text = row["chunk_text"].lower()
            keyword_score = sum(1 for term in query_terms if term in chunk_text) / max(1, len(query_terms))
            uploaded_at = row["upload_timestamp"]
            age_days = max(0, (datetime.now(timezone.utc) - uploaded_at).days) if uploaded_at else 365
            recency_score = max(0.1, 1.0 - min(age_days, 365) / 365.0)
            priority = float(row["retrieval_priority"] or 1.0)
            semantic_score = semantic_by_chunk.get(str(row["id"]), 0.0)
            score = priority * (0.55 * keyword_score + 0.30 * semantic_score + 0.15 * recency_score)

            results.append(
                {
                    "chunk_id": row["id"],
                    "file_id": row["file_id"],
                    "filename": row["original_filename"],
                    "document_type": row["document_type"],
                    "content": row["chunk_text"],
                    "metadata": row["metadata"] or {},
                    "score": score,
                    "uploaded_at": uploaded_at.isoformat() if uploaded_at else None,
                    "archived": bool(row["archived_at"]),
                }
            )

        # PostgreSQL remains authoritative; Weaviate is a semantic ranking aid.
        results.sort(key=lambda x: x["score"], reverse=True)
        results = results[:top_k]

        logger.info(
            f"Retrieved {len(results)} financial document chunks for user {user_id} "
            f"(query: {query[:50]}...)"
        )

        if not results:
            RETRIEVAL_EMPTY_TOTAL.labels(collection=collection_name).inc()
            logger.warning(
                "Financial document retrieval returned 0 chunks user_id=%s query=%s",
                user_id,
                query[:80],
            )

        RETRIEVAL_LATENCY_SECONDS.labels(collection=collection_name, status="success").observe(
            time.perf_counter() - start
        )
        return results

    except Exception as exc:
        RETRIEVAL_LATENCY_SECONDS.labels(collection=collection_name, status="failure").observe(
            time.perf_counter() - start
        )
        logger.exception("Financial document retrieval failed user_id=%s", user_id)
        return []


async def retrieve_monthly_summaries(
    db,
    user_id: str,
    limit: int = 6,
) -> list[dict[str, Any]]:
    """Return recent long-term financial memory summaries for one user."""
    if not user_id:
        return []
    rows = await db.fetch_all(
        """
        SELECT summary_month, expense_total, expense_count, document_count,
               category_totals, summary_text, retrieval_priority, archived_at
        FROM monthly_financial_summaries
        WHERE user_id = $1
        ORDER BY summary_month DESC
        LIMIT $2
        """,
        user_id,
        limit,
    )
    return [
        {
            "summary_month": row["summary_month"].isoformat(),
            "expense_total": float(row["expense_total"] or 0),
            "expense_count": row["expense_count"],
            "document_count": row["document_count"],
            "category_totals": row["category_totals"] or {},
            "summary_text": row["summary_text"],
            "retrieval_priority": float(row["retrieval_priority"] or 0.5),
            "archived": bool(row["archived_at"]),
        }
        for row in rows
    ]
