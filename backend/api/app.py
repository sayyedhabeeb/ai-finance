"""
AI Financial Brain - FastAPI Application Entry Point.

Full production FastAPI application with lifespan management, CORS,
Prometheus metrics, and all API routers.
"""

import logging
import time
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import prometheus_client
import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from backend.api.routes.documents import router as documents_router
from backend.api.routes.expenses import router as expense_router
from backend.api.routes.goals import router as goals_router
from backend.api.routes.health import router as health_router
from backend.api.routes.memory import router as memory_router
from backend.api.routes.portfolio import router as portfolio_router
from backend.api.routes.query import legacy_router
from backend.api.routes.query import router as query_router
from backend.api.routes.risk import router as risk_router
from backend.api.routes.session import router as session_router
from backend.api.websockets.stream import router as ws_router
from backend.config.settings import get_settings
from backend.observability.metrics import CHAT_ORCHESTRATION_FAILURES_TOTAL, UPLOADS_TOTAL

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Security constants
# ---------------------------------------------------------------------------

_JWT_PLACEHOLDER_SECRET = "CHANGE_ME_IN_PRODUCTION_USE_ENV_VAR"

# ---------------------------------------------------------------------------
# Prometheus Metrics
# ---------------------------------------------------------------------------

REQUEST_COUNT = prometheus_client.Counter(
    "aifb_http_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status_code"],
)

REQUEST_LATENCY = prometheus_client.Histogram(
    "aifb_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "endpoint"],
    buckets=[0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1.0, 2.5, 5.0, 10.0],
)

REQUEST_IN_PROGRESS = prometheus_client.Gauge(
    "aifb_http_requests_in_progress",
    "HTTP requests currently being processed",
    ["method", "endpoint"],
)

ACTIVE_WS_CONNECTIONS = prometheus_client.Gauge(
    "aifb_websocket_connections_active",
    "Active WebSocket connections",
)

MODEL_INFERENCE_COUNT = prometheus_client.Counter(
    "aifb_model_inference_total",
    "Total model inference calls",
    ["model_name"],
)

MODEL_INFERENCE_LATENCY = prometheus_client.Histogram(
    "aifb_model_inference_duration_seconds",
    "Model inference latency in seconds",
    ["model_name"],
    buckets=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0],
)


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------

class PrometheusMiddleware(BaseHTTPMiddleware):
    """Middleware that records Prometheus metrics for every HTTP request."""

    async def dispatch(self, request: Request, call_next):
        method = request.method
        # Strip query params for cleaner labels
        path = request.url.path

        REQUEST_IN_PROGRESS.labels(method=method, endpoint=path).inc()

        start_time = time.perf_counter()
        try:
            response: Response = await call_next(request)
        except Exception as exc:
            REQUEST_COUNT.labels(method=method, endpoint=path, status_code=500).inc()
            REQUEST_LATENCY.labels(method=method, endpoint=path).observe(
                time.perf_counter() - start_time
            )
            logger.exception(
                "http.request_unhandled_exception",
                extra={"request_id": getattr(request.state, "request_id", None)},
            )
            raise exc
        finally:
            REQUEST_IN_PROGRESS.labels(method=method, endpoint=path).dec()

        duration = time.perf_counter() - start_time
        status = response.status_code

        REQUEST_LATENCY.labels(method=method, endpoint=path).observe(duration)
        REQUEST_COUNT.labels(method=method, endpoint=path, status_code=status).inc()

        return response


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Attach an X-Request-ID header to every response (create if absent)."""

    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or _generate_request_id()
        user_id = (
            request.headers.get("X-User-ID")
            or request.query_params.get("user_id")
            or None
        )
        request.state.request_id = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id, user_id=user_id)
        try:
            response: Response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            structlog.contextvars.clear_contextvars()


def _generate_request_id() -> str:
    import uuid
    return str(uuid.uuid4())


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan — startup & shutdown hooks."""
    # Initialize structured logging
    from backend.services.logging_config import init_structured_logging
    settings = get_settings()
    init_structured_logging(
        log_level=settings.log_level,
        log_file="logs/ai_financial_brain.log" if settings.app_env == "production" else None,
    )

    logger.info("AI Financial Brain API starting up ...")

    # --- Fail fast if the JWT secret is still the placeholder default ---
    if settings.jwt_secret_key == _JWT_PLACEHOLDER_SECRET:
        if settings.app_env == "production":
            raise RuntimeError(
                "JWT_SECRET_KEY is still the placeholder default "
                f"('{_JWT_PLACEHOLDER_SECRET}'). Set a real random value "
                "(e.g. `openssl rand -hex 32`) in your environment before "
                "starting in production — refusing to start with a forgeable secret."
            )
        logger.warning(
            "JWT_SECRET_KEY is using the placeholder default — fine for local "
            "development, but this MUST be set to a real random value before "
            "deploying anywhere beyond your own machine."
        )

    if settings.polygon_api_key:
        logger.info("Polygon market data provider configured")
    else:
        logger.warning("POLYGON_API_KEY is not set; Polygon market data and news fetches will be skipped")

    # --- Startup ---
    from backend.database.connection import DatabaseManager  # noqa: delayed import

    db = DatabaseManager()
    await db.initialize_pool()
    app.state.db = db
    logger.info("PostgreSQL connection pool initialised")

    try:
        import redis.asyncio as aioredis
        app.state.redis = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            max_connections=20,
        )
        await app.state.redis.ping()
        logger.info("Redis connection established")
    except Exception:
        logger.warning("Redis not available - caching disabled", exc_info=True)
        app.state.redis = None

    try:
        import weaviate
        parsed = urlparse(settings.weaviate_url)
        host = parsed.hostname or "localhost"
        port = parsed.port or 8080

        # Prefer v4 connect API; allow startup even if gRPC checks are blocked.
        if hasattr(weaviate, "connect_to_local"):
            app.state.weaviate = weaviate.connect_to_local(
                host=host,
                port=port,
                grpc_port=50051,
                skip_init_checks=True,
            )
        elif hasattr(weaviate, "Client"):
            app.state.weaviate = weaviate.Client(settings.weaviate_url)
        else:
            raise RuntimeError("Unsupported weaviate-client version")

        app.state.weaviate.is_ready()
        logger.info("Weaviate connection established")

        # Initialize FinancialDocumentChunk collection
        try:
            from backend.rag.financial.weaviate_client import FinancialWeaviateClient

            financial_client = FinancialWeaviateClient(weaviate_url=settings.weaviate_url)
            financial_client._client = app.state.weaviate
            financial_client.ensure_collections_exist()
            logger.info("FinancialDocumentChunk collection initialized")
        except Exception as exc:
            logger.warning(
                "Failed to initialize FinancialDocumentChunk collection: %s",
                exc,
                exc_info=True,
            )

    except Exception as exc:
        logger.warning("Weaviate not available - vector search disabled (%s)", exc, exc_info=True)
        app.state.weaviate = None

    # Warm Prometheus metrics registry
    prometheus_client.REGISTRY._names_to_collectors  # noqa: force init

    logger.info("AI Financial Brain API ready")

    yield

    # --- Shutdown ---
    logger.info("AI Financial Brain API shutting down …")

    if hasattr(app.state, "db"):
        await app.state.db.close_pool()
        logger.info("PostgreSQL connection pool closed")

    if hasattr(app.state, "redis") and app.state.redis is not None:
        if hasattr(app.state.redis, "aclose"):
            await app.state.redis.aclose()
        else:
            await app.state.redis.close()
        logger.info("Redis connection closed")

    if hasattr(app.state, "weaviate") and app.state.weaviate is not None:
        close_fn = getattr(app.state.weaviate, "close", None)
        if callable(close_fn):
            close_fn()
            logger.info("Weaviate connection closed")

    logger.info("AI Financial Brain API stopped")


# ---------------------------------------------------------------------------
# FastAPI Instance
# ---------------------------------------------------------------------------

app = FastAPI(
    title="AI Financial Brain API",
    description=(
        "Production-grade REST + WebSocket API for the AI Financial Brain platform. "
        "Provides portfolio management, risk analytics, market intelligence, "
        "and conversational AI query endpoints."
    ),
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    contact={"name": "AI Financial Brain Team", "email": "admin@aifinbrain.io"},
    license_info={"name": "Proprietary"},
)

# ---------------------------------------------------------------------------
# Middleware Registration (order matters)
# ---------------------------------------------------------------------------

app.add_middleware(RequestIDMiddleware)
app.add_middleware(PrometheusMiddleware)
_settings = get_settings()
_allowed_hosts = [h.strip() for h in _settings.allowed_hosts.split(",")]
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=_allowed_hosts,
)
_cors_origins = [o.strip() for o in _settings.cors_origins.split(",")]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)

# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------

app.include_router(health_router)
app.include_router(legacy_router)
app.include_router(query_router)
app.include_router(portfolio_router)
app.include_router(expense_router)
app.include_router(documents_router)
app.include_router(goals_router)
app.include_router(risk_router)
app.include_router(memory_router)
app.include_router(session_router)
app.include_router(ws_router)


# ---------------------------------------------------------------------------
# Global Exception Handlers
# ---------------------------------------------------------------------------

@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    logger.warning(
        "http.value_error",
        extra={"request_id": getattr(request.state, "request_id", None)},
        exc_info=True,
    )
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(RequestValidationError)
async def request_validation_error_handler(request: Request, exc: RequestValidationError):
    path = request.url.path
    if "upload" in path:
        UPLOADS_TOTAL.labels(route=path, status="malformed").inc()
    else:
        CHAT_ORCHESTRATION_FAILURES_TOTAL.labels(
            stage="request_validation",
            error_type="RequestValidationError",
        ).inc()
    logger.warning(
        "http.request_validation_error path=%s errors=%s",
        path,
        exc.errors(),
        extra={"request_id": getattr(request.state, "request_id", None)},
    )
    return JSONResponse(status_code=422, content={"detail": exc.errors()})


@app.exception_handler(PermissionError)
async def permission_error_handler(request: Request, exc: PermissionError):
    logger.warning(
        "http.permission_error",
        extra={"request_id": getattr(request.state, "request_id", None)},
        exc_info=True,
    )
    return JSONResponse(status_code=403, content={"detail": str(exc)})
