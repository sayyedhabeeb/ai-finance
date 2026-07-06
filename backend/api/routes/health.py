"""
API Routes - Health & Metrics endpoints.

Lightweight liveness / readiness probes and Prometheus metrics exposition.
"""

import logging
import time
from typing import Any, Dict

import prometheus_client
from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, JSONResponse
from pydantic import BaseModel, Field

from backend.observability.metrics import DEPENDENCY_HEALTH, DEPENDENCY_LATENCY_SECONDS

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class ComponentHealth(BaseModel):
    status: str  # healthy | degraded | unhealthy
    latency_ms: float = 0.0
    error: str | None = None


class HealthResponse(BaseModel):
    status: str = Field(..., description="Overall: healthy | degraded | unhealthy")
    version: str = "1.0.0"
    uptime_seconds: float
    components: Dict[str, ComponentHealth]


# ---------------------------------------------------------------------------
# Start time
# ---------------------------------------------------------------------------

_start_time = time.time()


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Liveness & readiness probe",
    description="Checks connectivity to PostgreSQL, Redis, and Weaviate. Returns 200 if healthy.",
)
async def health_check(request: Request) -> HealthResponse:
    components: Dict[str, ComponentHealth] = {}
    overall = "healthy"

    # --- PostgreSQL ---
    db = getattr(request.app.state, "db", None)
    if db is not None:
        t0 = time.perf_counter()
        try:
            await db.fetch_one("SELECT 1 as ok")
            latency_s = time.perf_counter() - t0
            components["postgres"] = ComponentHealth(
                status="healthy",
                latency_ms=round(latency_s * 1000, 2),
            )
            DEPENDENCY_HEALTH.labels(dependency="postgres").set(1)
            DEPENDENCY_LATENCY_SECONDS.labels(dependency="postgres").set(latency_s)
        except Exception as exc:
            logger.exception("health.postgres_unhealthy")
            components["postgres"] = ComponentHealth(status="unhealthy", error=str(exc))
            DEPENDENCY_HEALTH.labels(dependency="postgres").set(0)
            overall = "unhealthy"
    else:
        components["postgres"] = ComponentHealth(status="unhealthy", error="not initialised")
        DEPENDENCY_HEALTH.labels(dependency="postgres").set(0)
        overall = "degraded"

    # --- Redis ---
    redis = getattr(request.app.state, "redis", None)
    if redis is not None:
        t0 = time.perf_counter()
        try:
            await redis.ping()
            latency_s = time.perf_counter() - t0
            components["redis"] = ComponentHealth(
                status="healthy",
                latency_ms=round(latency_s * 1000, 2),
            )
            DEPENDENCY_HEALTH.labels(dependency="redis").set(1)
            DEPENDENCY_LATENCY_SECONDS.labels(dependency="redis").set(latency_s)
        except Exception as exc:
            logger.exception("health.redis_unhealthy")
            components["redis"] = ComponentHealth(status="unhealthy", error=str(exc))
            DEPENDENCY_HEALTH.labels(dependency="redis").set(0)
            if overall == "healthy":
                overall = "degraded"
    else:
        components["redis"] = ComponentHealth(status="unhealthy", error="not initialised")
        DEPENDENCY_HEALTH.labels(dependency="redis").set(0)
        if overall == "healthy":
            overall = "degraded"

    # --- Weaviate ---
    weaviate = getattr(request.app.state, "weaviate", None)
    if weaviate is not None:
        t0 = time.perf_counter()
        try:
            is_ready = weaviate.is_ready()
            latency = round((time.perf_counter() - t0) * 1000, 2)
            if is_ready:
                components["weaviate"] = ComponentHealth(status="healthy", latency_ms=latency)
                DEPENDENCY_HEALTH.labels(dependency="weaviate").set(1)
                DEPENDENCY_LATENCY_SECONDS.labels(dependency="weaviate").set(latency / 1000)
            else:
                components["weaviate"] = ComponentHealth(status="unhealthy", latency_ms=latency)
                DEPENDENCY_HEALTH.labels(dependency="weaviate").set(0)
                if overall == "healthy":
                    overall = "degraded"
        except Exception as exc:
            logger.exception("health.weaviate_unhealthy")
            components["weaviate"] = ComponentHealth(status="unhealthy", error=str(exc))
            DEPENDENCY_HEALTH.labels(dependency="weaviate").set(0)
            if overall == "healthy":
                overall = "degraded"
    else:
        components["weaviate"] = ComponentHealth(status="unhealthy", error="not initialised")
        DEPENDENCY_HEALTH.labels(dependency="weaviate").set(0)
        if overall == "healthy":
            overall = "degraded"

    return HealthResponse(
        status=overall,
        uptime_seconds=round(time.time() - _start_time, 2),
        components=components,
    )


@router.get(
    "/metrics",
    summary="Prometheus metrics",
    response_class=PlainTextResponse,
    description="Exposes Prometheus-format metrics for scraping.",
)
async def metrics():
    """Return the Prometheus metrics in text exposition format."""
    output = prometheus_client.generate_latest()
    return PlainTextResponse(content=output.decode("utf-8"), media_type="text/plain; version=0.0.4; charset=utf-8")


@router.get("/env", summary="Get diagnostic environment details")
async def get_env_details():
    import os
    from backend.config.settings import get_settings
    settings = get_settings()
    return {
        "tesseract_path_env": os.getenv("TESSERACT_PATH"),
        "tessdata_prefix_env": os.getenv("TESSDATA_PREFIX"),
        "settings_database_url": settings.database_url,
        "settings_cors_origins": settings.cors_origins,
    }
