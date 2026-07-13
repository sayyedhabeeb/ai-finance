"""WebSocket endpoint for grounded orchestration streaming."""

import asyncio
import json
import logging
import time
from typing import Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from backend.api.routes.query import _complete_query

logger = logging.getLogger(__name__)

router = APIRouter()


class _NoopMetric:
    def inc(self) -> None:
        return

    def dec(self) -> None:
        return

    def observe(self, _value: float) -> None:
        return

    def labels(self, **_kwargs):
        return self


def _load_metrics():
    try:
        from backend.api.app import (
            ACTIVE_WS_CONNECTIONS,
            MODEL_INFERENCE_COUNT,
            MODEL_INFERENCE_LATENCY,
        )

        return ACTIVE_WS_CONNECTIONS, MODEL_INFERENCE_COUNT, MODEL_INFERENCE_LATENCY
    except Exception:
        noop = _NoopMetric()
        return noop, noop, noop


async def _authenticate_ws(websocket: WebSocket) -> Optional[str]:
    """Return the authenticated websocket user id, or None.

    Browsers cannot set custom headers (``x-api-key`` / ``Authorization``)
    on a native WebSocket connection — only the URL and subprotocols are
    available to client-side JS. The header-based checks below only ever
    succeed for non-browser clients (server-to-server, curl, etc).

    For browser clients we accept the same identifiers as query
    parameters, which *is* something `new WebSocket(url)` can send. This
    mirrors the trust model every REST route in this codebase already
    uses (none of `query.py` / `expenses.py` / `portfolio.py` verify the
    `user_id` they're given — they trust whatever the client sends).
    Wiring real per-request authentication is a larger, separate piece of
    work; this just makes streaming reachable from a browser without
    being *less* secure than the REST endpoints already are.
    """
    from backend.api.middleware.auth import _API_KEYS, decode_jwt

    api_key = websocket.headers.get("x-api-key") or websocket.query_params.get("api_key")
    if api_key and api_key in _API_KEYS:
        return _API_KEYS[api_key]["user_id"]

    auth_header = websocket.headers.get("authorization", "")
    token = websocket.query_params.get("token")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:]
    if token:
        try:
            return decode_jwt(token).get("sub")
        except Exception:
            pass

    # Fall back to a client-supplied user_id query param, matching the
    # REST endpoints' current (no-verification) trust model.
    user_id = websocket.query_params.get("user_id")
    if user_id:
        logger.warning(
            "WebSocket auth fell back to unverified user_id query param "
            "(session=%s). This matches the REST API's current trust "
            "model but is not real authentication — see DEPLOYMENT_GUIDE "
            "before exposing this publicly.",
            websocket.path_params.get("session_id"),
        )
        return user_id

    return None


async def _generate_agent_stream(
    query: str,
    user_id: str,
    session_id: str,
    redis_client,
):
    """Yield grounded LangGraph events as websocket chunks."""
    from backend.services.orchestrator import Orchestrator

    orchestrator = Orchestrator.from_settings()
    chunk_id = 0
    async for event in orchestrator.process_query_stream(
        query,
        user_id=user_id,
        session_id=session_id,
    ):
        event_type = event.get("type", "analysis")
        content = event.get("response") or event.get("error") or ""
        if not content and event_type == "classification":
            content = f"Query classified as {event.get('query_type', 'general')}."
        elif not content and event_type == "activation":
            content = "Retrieving grounded financial context."
        elif not content and event_type == "agent_result":
            content = str(event.get("data", {}).get("summary", ""))

        chunk = {
            "chunk_id": chunk_id,
            "session_id": session_id,
            "timestamp": time.time(),
            "type": "done" if event_type == "final" else event_type,
            "content": content,
            "metadata": event,
        }
        chunk_id += 1

        if redis_client is not None:
            try:
                await redis_client.xadd(
                    f"stream:{session_id}",
                    {"data": json.dumps(chunk)},
                )
            except Exception:
                logger.debug("Redis stream write failed", exc_info=True)

        yield chunk


@router.websocket("/ws/stream/{session_id}")
async def websocket_stream(websocket: WebSocket, session_id: str):
    """Stream grounded orchestration updates for one authenticated user."""
    active_ws_connections, model_inference_count, model_inference_latency = _load_metrics()

    user_id = await _authenticate_ws(websocket)
    if user_id is None:
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Authentication required",
        )
        return

    await websocket.accept()
    active_ws_connections.inc()
    logger.info("WebSocket connected: session=%s user=%s", session_id, user_id)

    redis_client = getattr(websocket.app.state, "redis", None)
    try:
        while True:
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=300.0)
            except asyncio.TimeoutError:
                await websocket.send_json({"action": "keepalive"})
                continue

            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"error": "Invalid JSON"})
                continue

            action = message.get("action", "")
            if action == "ping":
                await websocket.send_json({"action": "pong", "timestamp": time.time()})
                continue

            if action == "query":
                query_text = message.get("query", "")
                if not query_text.strip():
                    await websocket.send_json({"error": "Empty query"})
                    continue

                # Optional: the REST /query/stream endpoint returns a query_id
                # in its response metadata. If the client echoes it back here,
                # we can mark that stored entry completed/failed once this
                # streaming turn finishes. If it's absent, streaming still
                # works exactly as before — this is additive, not required.
                query_id = message.get("query_id")

                start = time.perf_counter()
                model_inference_count.labels(model_name="financial_analyst").inc()
                last_chunk = None
                stream_error: Optional[str] = None
                try:
                    async for chunk in _generate_agent_stream(
                        query_text,
                        user_id,
                        session_id,
                        redis_client,
                    ):
                        last_chunk = chunk
                        await websocket.send_json(
                            {
                                "chunk_id": chunk["chunk_id"],
                                "type": chunk["type"],
                                "content": chunk.get("content", ""),
                                "done": chunk["type"] == "done",
                                "metadata": chunk.get("metadata"),
                            }
                        )
                except Exception as stream_exc:
                    stream_error = str(stream_exc)
                    logger.exception(
                        "Agent stream failed session=%s query_id=%s", session_id, query_id
                    )
                    await websocket.send_json({"error": stream_error})

                model_inference_latency.labels(model_name="financial_analyst").observe(
                    time.perf_counter() - start
                )

                if query_id:
                    try:
                        if stream_error is not None:
                            await _complete_query(
                                websocket,
                                query_id,
                                {"status": "failed", "error": stream_error},
                            )
                        else:
                            await _complete_query(
                                websocket,
                                query_id,
                                {
                                    "status": "success",
                                    "answer": (last_chunk or {}).get("content", ""),
                                },
                            )
                    except Exception:
                        logger.warning(
                            "Failed to mark query_id=%s completed in query store",
                            query_id,
                            exc_info=True,
                        )
            elif action == "close":
                await websocket.send_json({"action": "closing"})
                break
            else:
                await websocket.send_json({"error": f"Unknown action: {action}"})
    except WebSocketDisconnect:
        logger.info("WebSocket disconnected: session=%s", session_id)
    except Exception as exc:
        logger.exception("WebSocket error: session=%s", session_id)
        try:
            await websocket.send_json({"error": str(exc)})
        except Exception:
            pass
    finally:
        active_ws_connections.dec()
        logger.info("WebSocket cleaned up: session=%s user=%s", session_id, user_id)