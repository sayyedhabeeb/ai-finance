#!/usr/bin/env python3
"""Operational observability validation for AI Financial Brain.

This script checks live endpoints when services are running and performs static
guards for metrics, dashboard wiring, drift startup, and critic feature gating.
It does not upload files, retrain models, or mutate application data.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path

import httpx
import numpy as np


BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000")
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
GRAFANA_URL = os.getenv("GRAFANA_URL", "http://localhost:3001")
MLFLOW_URL = os.getenv("MLFLOW_URL", "http://localhost:5000")
ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


async def _get(client: httpx.AsyncClient, url: str) -> httpx.Response:
    return await client.get(url, timeout=5.0)


async def check_backend_metrics(client: httpx.AsyncClient) -> Check:
    response = await _get(client, f"{BACKEND_URL}/metrics")
    body = response.text
    required = [
        "aifb_http_requests_total",
        "aifb_ocr_uploads_total",
        "aifb_retrieval_duration_seconds",
        "aifb_llm_provider_failures_total",
        "aifb_chat_orchestration_failures_total",
        "aifb_postgres_query_failures_total",
    ]
    missing = [name for name in required if name not in body]
    return Check(
        "backend metrics endpoint",
        response.status_code == 200 and not missing,
        "missing=" + ",".join(missing) if missing else "ok",
    )


async def check_prometheus(client: httpx.AsyncClient) -> Check:
    ready = await _get(client, f"{PROMETHEUS_URL}/-/ready")
    query = await _get(
        client,
        f"{PROMETHEUS_URL}/api/v1/query?query=up%7Bjob%3D%22aifb-backend%22%7D",
    )
    ok = ready.status_code == 200 and query.status_code == 200
    return Check("Prometheus scrape readiness", ok, f"ready={ready.status_code} query={query.status_code}")


async def check_grafana(client: httpx.AsyncClient) -> Check:
    response = await _get(client, f"{GRAFANA_URL}/api/health")
    return Check("Grafana connectivity", response.status_code == 200, f"status={response.status_code}")


async def check_mlflow(client: httpx.AsyncClient) -> Check:
    response = await _get(client, f"{MLFLOW_URL}/health")
    return Check("MLflow availability", response.status_code == 200, f"status={response.status_code}")


def check_dashboard_static() -> Check:
    dashboard_path = ROOT / "deployments/docker/grafana/dashboards/financial-brain.json"
    dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
    text = json.dumps(dashboard)
    required = [
        "aifb_http_request_duration_seconds_bucket",
        "aifb_ocr_uploads_total",
        "aifb_llm_tokens_total",
        "aifb_retrieval_duration_seconds_bucket",
        "aifb_weaviate_query_duration_seconds_bucket",
        "aifb_dependency_health",
        "pg_stat_database_xact_commit",
    ]
    missing = [name for name in required if name not in text]
    return Check("Grafana dashboard metric references", not missing, "missing=" + ",".join(missing))


def check_structured_logging_static() -> Check:
    config_path = ROOT / "backend/services/logging_config.py"
    content = config_path.read_text(encoding="utf-8")
    ok = "JsonLogFormatter" in content and "exc_info" in content
    return Check("structured logs", ok, "JsonLogFormatter present" if ok else "formatter missing")


def check_drift_detector_startup() -> Check:
    from backend.mlops.monitoring.drift_detector import DriftDetector

    detector = DriftDetector()
    report = detector.run_drift_report(
        model_name="validation",
        reference_data={"volatility": np.linspace(0.1, 0.2, 30)},
        current_data={"volatility": np.linspace(0.11, 0.21, 30)},
        numeric_features=["volatility"],
    )
    ok = report.model_name == "validation" and report.feature_results
    return Check("drift detector startup", ok, report.overall_severity.value)


def check_critic_feature_flag_static() -> Check:
    settings_path = ROOT / "backend/config/settings.py"
    orchestrator_path = ROOT / "backend/services/orchestrator.py"
    settings = settings_path.read_text(encoding="utf-8")
    orchestrator = orchestrator_path.read_text(encoding="utf-8")
    ok = (
        "CRITIC_ENABLED" in settings
        and "CRITIC_MAX_REVISIONS" in settings
        and "critic_enabled and max_revisions > 0" in orchestrator
        and "asyncio.wait_for" in orchestrator
    )
    return Check("critic feature flag safety", ok, "feature gated" if ok else "feature gate missing")


async def run_live_checks() -> list[Check]:
    checks: list[Check] = []
    async with httpx.AsyncClient() as client:
        for fn in (check_backend_metrics, check_prometheus, check_grafana, check_mlflow):
            try:
                checks.append(await fn(client))
            except Exception as exc:
                checks.append(Check(fn.__name__, False, str(exc)))
    return checks


async def main() -> int:
    checks = [
        check_dashboard_static(),
        check_structured_logging_static(),
        check_drift_detector_startup(),
        check_critic_feature_flag_static(),
    ]
    checks.extend(await run_live_checks())

    for check in checks:
        status = "PASS" if check.passed else "FAIL"
        print(f"{status} {check.name}: {check.detail}")

    failed = [check for check in checks if not check.passed]
    print(f"\nSummary: {len(checks) - len(failed)}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
