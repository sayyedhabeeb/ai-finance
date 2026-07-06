"""Prometheus metrics used by operationally critical code paths.

The metrics in this module are intentionally small in number and low-cardinality.
They describe real runtime activity only; no demo or synthetic series are emitted.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30)

UPLOADS_TOTAL = Counter(
    "aifb_uploads_total",
    "Total file uploads handled by the API.",
    ("route", "status"),
)

OCR_UPLOADS_TOTAL = Counter(
    "aifb_ocr_uploads_total",
    "Total OCR-capable bill/document uploads.",
    ("source", "document_type", "status"),
)

OCR_FAILURES_TOTAL = Counter(
    "aifb_ocr_failures_total",
    "Total OCR/parsing failures.",
    ("source", "reason"),
)

RETRIEVAL_LATENCY_SECONDS = Histogram(
    "aifb_retrieval_duration_seconds",
    "RAG retrieval latency in seconds.",
    ("collection", "status"),
    buckets=LATENCY_BUCKETS,
)

RETRIEVAL_EMPTY_TOTAL = Counter(
    "aifb_retrieval_empty_results_total",
    "Retrieval requests that returned no usable results.",
    ("collection",),
)

WEAVIATE_QUERY_LATENCY_SECONDS = Histogram(
    "aifb_weaviate_query_duration_seconds",
    "Weaviate query/index latency in seconds.",
    ("operation", "collection", "status"),
    buckets=LATENCY_BUCKETS,
)

LLM_LATENCY_SECONDS = Histogram(
    "aifb_llm_request_duration_seconds",
    "LLM provider request latency in seconds.",
    ("provider", "model", "status"),
    buckets=LATENCY_BUCKETS,
)

LLM_PROVIDER_FAILURES_TOTAL = Counter(
    "aifb_llm_provider_failures_total",
    "LLM provider failures by provider/model/error type.",
    ("provider", "model", "error_type"),
)

LLM_TOKENS_TOTAL = Counter(
    "aifb_llm_tokens_total",
    "LLM token usage reported by providers.",
    ("provider", "model", "token_type"),
)

CHAT_ORCHESTRATION_FAILURES_TOTAL = Counter(
    "aifb_chat_orchestration_failures_total",
    "Chat orchestration failures by stage.",
    ("stage", "error_type"),
)

AGENT_EXECUTION_SECONDS = Histogram(
    "agent_execution_duration_seconds",
    "Agent execution latency in seconds.",
    ("agent_name", "status"),
    buckets=LATENCY_BUCKETS,
)

AGENT_EXECUTIONS_TOTAL = Counter(
    "agent_executions_total",
    "Agent executions by agent and status.",
    ("agent_name", "status"),
)

POSTGRES_QUERY_FAILURES_TOTAL = Counter(
    "aifb_postgres_query_failures_total",
    "PostgreSQL query failures by operation.",
    ("operation",),
)

DEPENDENCY_HEALTH = Gauge(
    "aifb_dependency_health",
    "Dependency health from readiness checks: 1 healthy, 0 unhealthy/degraded.",
    ("dependency",),
)

DEPENDENCY_LATENCY_SECONDS = Gauge(
    "aifb_dependency_latency_seconds",
    "Dependency readiness latency in seconds.",
    ("dependency",),
)

DRIFT_SCORE = Gauge(
    "aifb_drift_score",
    "Latest observed drift score by model and feature.",
    ("model_name", "feature", "method"),
)

DRIFT_ALERTS_TOTAL = Counter(
    "aifb_drift_alerts_total",
    "Drift alerts by model, feature, and severity.",
    ("model_name", "feature", "severity"),
)

MODEL_PREDICTIONS_TOTAL = Counter(
    "aifb_model_predictions_total",
    "Model predictions observed by model type.",
    ("model_type",),
)

MODEL_QUALITY = Gauge(
    "aifb_model_quality",
    "Latest real model quality metric reported by evaluation jobs.",
    ("model_name", "metric"),
)
