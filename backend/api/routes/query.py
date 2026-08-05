"""
API Routes - Query endpoints.

Handles user queries to the AI Financial Brain, including standard requests,
streaming-compatible endpoints, and async query status polling.

All endpoints now require a valid session token (see
backend/api/middleware/auth.py::get_current_user). The user_id used for
orchestration and query storage comes from the verified token. Request
bodies still carry a user_id field for backward compatibility, but it's
checked against the authenticated user and rejected with 403 if it
doesn't match.
"""

import logging
import re
import uuid
from datetime import timezone, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, confloat
from starlette.concurrency import run_in_threadpool

from backend.api.middleware.auth import get_current_user
from backend.config.schemas import AgentTask, AgentType
from backend.config.settings import get_settings
from backend.observability.metrics import CHAT_ORCHESTRATION_FAILURES_TOTAL
from backend.services.agent_factory import AgentFactory
from backend.services.llm_service import generate_response
from backend.services.orchestrator import Orchestrator

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["query"])
legacy_router = APIRouter(tags=["legacy"])
_orchestrator: Orchestrator | None = None


def _get_orchestrator() -> Orchestrator:
    """Lazily initialize the orchestrator on first query request."""
    global _orchestrator  # noqa: PLW0603
    if _orchestrator is None:
        _orchestrator = Orchestrator.from_settings()
    return _orchestrator


_agent_factory: AgentFactory | None = None


def _get_agent_factory() -> AgentFactory:
    """Lazily initialize the agent factory on first use."""
    global _agent_factory  # noqa: PLW0603
    if _agent_factory is None:
        _agent_factory = AgentFactory.from_settings()
    return _agent_factory


def _verify_ownership(current_user: dict[str, Any], requested_user_id: str) -> str:
    """Ensure the authenticated user only ever queries as themselves."""
    authenticated_user_id = current_user["user_id"]
    if requested_user_id != authenticated_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may only access your own resources.",
        )
    return authenticated_user_id


# ---------------------------------------------------------------------------
# Pydantic Models
# ---------------------------------------------------------------------------

class UserQuery(BaseModel):
    """Inbound user query payload."""
    user_id: str = Field(..., min_length=1, max_length=128, description="Unique user identifier")
    session_id: str | None = Field(None, description="Optional session id for multi-turn")
    query: str = Field(..., min_length=1, max_length=10_000, description="Natural language query")
    context: dict[str, Any] | None = Field(default_factory=dict, description="Extra context")
    stream: bool = Field(default=False, description="Request streaming response")
    model: str | None = Field("default", description="Agent / model variant to invoke")

    class Config:
        json_schema_extra = {
            "example": {
                "user_id": "usr_abc123",
                "session_id": "sess_xyz789",
                "query": "What is the risk-adjusted return of my tech portfolio?",
                "stream": False,
            }
        }


class QueryRequest(BaseModel):
    """Inbound query payload for /query endpoint."""
    query: str = Field(..., min_length=1, max_length=10_000)
    user_id: str = Field(..., min_length=1, max_length=128, description="Unique user identifier")
    session_id: str | None = Field(None, description="Optional session identifier")


class QueryResponse(BaseModel):
    """Response payload for /query endpoint."""
    query: str | None = None
    response: str | None = None
    status: str
    message: str | None = None
    data: dict[str, Any] | None = None
    confidence: float | None = None
    sources: list[str] | None = None
    agent_type: str | None = None


class LegacyChatRequest(BaseModel):
    """Inbound payload for legacy /chat endpoints."""
    message: str | None = Field(
        None,
        min_length=1,
        max_length=10_000,
        description="Preferred frontend field for user input",
    )
    query: str | None = Field(
        None,
        min_length=1,
        max_length=10_000,
        description="Alias field for user input",
    )
    user_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Unique user identifier",
    )
    conversation_id: str | None = Field(
        None,
        description="Optional conversation/session identifier",
    )

    class Config:
        json_schema_extra = {
            "example": {
                "message": "Analyze my portfolio risk and suggest rebalancing.",
                "user_id": "user_123",
                "conversation_id": "sess_abc123",
            }
        }


class OrchestrationResponse(BaseModel):
    """Normalized response payload for query/chat endpoints."""
    answer: str | None = None
    agents_used: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    sources: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class StreamChunk(BaseModel):
    """Single streaming response token."""
    query_id: str
    chunk_id: int
    content: str
    done: bool = False
    metadata: dict[str, Any] | None = None


class SystemResponse(BaseModel):
    """Structured query response."""
    query_id: str
    status: str = Field(..., description="success | processing | failed")
    answer: str | None = None
    data: dict[str, Any] | None = None
    confidence: confloat(ge=0.0, le=1.0) | None = None
    sources: list[str] | None = None
    agent_type: str | None = None
    latency_ms: float | None = None
    error: str | None = None

    class Config:
        json_schema_extra = {
            "example": {
                "query_id": "q_550e8400-e29b-41d4-a716-446655440000",
                "status": "success",
                "answer": "Your portfolio's Sharpe ratio is 1.42 ...",
                "data": {"sharpe_ratio": 1.42},
                "confidence": 0.91,
                "sources": ["market_data", "portfolio_db"],
                "agent_type": "portfolio_analyst",
                "latency_ms": 342.5,
            }
        }


class QueryStatus(BaseModel):
    query_id: str
    status: str
    created_at: str
    completed_at: str | None = None
    error: str | None = None


# ---------------------------------------------------------------------------
# Query store — Redis-backed, with in-memory fallback if Redis is unavailable.
#
# NOTE: the in-memory fallback below is NOT safe across multiple Uvicorn
# workers (each worker has its own process memory), so it should only ever
# be hit in local dev when Redis isn't running. In any real deployment,
# app.state.redis should always be set, so this path won't be taken.
# ---------------------------------------------------------------------------

import json as _json  # local alias, avoids clashing with the `import json` inside _dispatch_to_agent

_query_store_fallback: dict[str, dict[str, Any]] = {}
_QUERY_STORE_TTL_SECONDS = 3600


async def _store_query(request: Request, query_id: str, payload: dict[str, Any]) -> None:
    entry = {
        "status": "processing",
        "created_at": datetime.now(timezone.utc).isoformat(),
        **payload,
    }
    redis_client = getattr(request.app.state, "redis", None)
    if redis_client is not None:
        await redis_client.setex(f"query_status:{query_id}", _QUERY_STORE_TTL_SECONDS, _json.dumps(entry))
    else:
        logger.warning(
            "Redis unavailable; falling back to in-memory query store (not multi-worker safe) query_id=%s",
            query_id,
        )
        _query_store_fallback[query_id] = entry


async def _complete_query(request, query_id: str, result: dict[str, Any]) -> None:
    redis_client = getattr(request.app.state, "redis", None)
    if redis_client is not None:
        raw = await redis_client.get(f"query_status:{query_id}")
        if raw is None:
            return
        entry = _json.loads(raw)
        entry["status"] = result.get("status", "completed")
        entry["completed_at"] = datetime.now(timezone.utc).isoformat()
        entry.update(result)
        await redis_client.setex(f"query_status:{query_id}", _QUERY_STORE_TTL_SECONDS, _json.dumps(entry))
    else:
        entry = _query_store_fallback.get(query_id)
        if entry is None:
            return
        entry["status"] = result.get("status", "completed")
        entry["completed_at"] = datetime.now(timezone.utc).isoformat()
        entry.update(result)


async def _get_query_entry(request: Request, query_id: str) -> dict[str, Any] | None:
    redis_client = getattr(request.app.state, "redis", None)
    if redis_client is not None:
        raw = await redis_client.get(f"query_status:{query_id}")
        return _json.loads(raw) if raw is not None else None
    return _query_store_fallback.get(query_id)


# ---------------------------------------------------------------------------
# LLM + retrieval helpers
# ---------------------------------------------------------------------------


def _retrieve_context_chunks(request: Request, query_text: str, limit: int = 3) -> list[str]:
    """Best-effort Weaviate retrieval. Returns empty list when unavailable."""
    weaviate_client = getattr(request.app.state, "weaviate", None)
    if weaviate_client is None or not hasattr(weaviate_client, "query"):
        return []

    chunks: list[str] = []
    fields = ["title", "content", "text", "source"]

    for collection in ("MarketDocuments", "NewsDocuments"):
        try:
            response = (
                weaviate_client.query
                .get(collection, fields)
                .with_near_text({"concepts": [query_text]})
                .with_limit(limit)
                .do()
            )
            items = response.get("data", {}).get("Get", {}).get(collection, [])
            for item in items:
                text = item.get("content") or item.get("text") or item.get("title")
                if text:
                    chunks.append(str(text)[:500])
        except Exception:
            logger.debug("Weaviate retrieval skipped for collection=%s", collection, exc_info=True)

    return chunks[:limit]


async def _run_llm_response(user_query: str) -> tuple[str, str]:
    answer = await run_in_threadpool(generate_response, user_query)
    model_name = get_settings().groq_model or "llama-3.1-8b-instant"
    return answer, model_name


def _route_agent_type(user_query: str) -> AgentType | None:
    lowered = user_query.lower()
    if re.search(r"\bportfolio\b", lowered):
        return AgentType.PORTFOLIO_MANAGER
    if re.search(r"\brisk\b", lowered):
        return AgentType.RISK_ANALYST
    if re.search(r"\bmarket\b", lowered):
        return AgentType.MARKET_ANALYST
    return None


def _is_canned_response(text: str) -> bool:
    lowered = (text or "").lower()
    canned_markers = (
        "based on my analysis of your current portfolio",
        "portfolio summary",
        "analysis based on data from portfolio agent",
        "key observations",
        "recommendations",
    )
    return any(marker in lowered for marker in canned_markers)


async def _run_agent_completion(agent_type: AgentType, user_query: str) -> tuple[str, str, float]:
    agent = _get_agent_factory().create_agent(agent_type)
    task = AgentTask(
        agent_type=agent_type,
        query=user_query,
        context={},
    )
    result = await agent.execute(task)
    output = result.output
    if isinstance(output, dict):
        answer = (
            output.get("response")
            or output.get("answer")
            or output.get("summary")
            or output.get("output")
            or str(output)
        )
    else:
        answer = str(output)
    return answer.strip(), agent_type.value, result.confidence


async def _dispatch_to_agent(query_text: str, query_id: str, redis_client, request: Request) -> dict[str, Any]:
    """Dispatch a user query to keyword-routed agent, with Groq fallback."""
    import json
    settings = get_settings()

    user_query = query_text

    routed_agent = _route_agent_type(user_query)
    answer = ""
    model_name = ""
    confidence = 0.0
    sources = []
    path = "llm"

    if routed_agent is not None:
        try:
            answer, model_name, confidence = await _run_agent_completion(routed_agent, user_query)
            sources = ["agent"]
            if _is_canned_response(answer):
                logger.warning(
                    "Canned agent response detected; forcing LLM fallback query_id=%s path=agent:%s",
                    query_id,
                    routed_agent.value,
                )
                answer = ""
            else:
                path = f"agent:{routed_agent.value}"
                logger.info("Query routed to agent path=%s query_id=%s", path, query_id)
        except Exception:
            logger.exception(
                "Agent execution failed; falling back to LLM path=agent:%s query_id=%s",
                routed_agent.value,
                query_id,
            )

    if not answer:
        context_chunks = _retrieve_context_chunks(request, user_query)
        prompt_query = user_query
        if context_chunks:
            context_blob = "\n\n".join(f"- {chunk}" for chunk in context_chunks)
            prompt_query = (
                f"{user_query}\n\nRelevant retrieved context:\n{context_blob}\n\n"
                "Use the context when relevant, but do not fabricate facts."
            )
        answer, model_name = await _run_llm_response(prompt_query)
        confidence = 0.0
        sources = ["llm"]
        if context_chunks:
            sources.append("vector_db")
        path = "llm:groq"
        logger.info("Query routed to LLM path=%s query_id=%s", path, query_id)

    result = {
        "status": "success",
        "answer": answer,
        "confidence": confidence,
        "sources": sources,
        "data": {
            "detected_intent": "financial_query",
            "provider": settings.llm_provider,
            "model": model_name or settings.groq_model,
            "path": path,
        },
        "agent_type": routed_agent.value if routed_agent and path.startswith("agent:") else "llm_assistant",
    }

    if redis_client is not None:
        cache_key = f"query:{query_id}:result"
        await redis_client.setex(cache_key, 3600, json.dumps(result))

    return result


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post(
    "/query",
    response_model=OrchestrationResponse,
    status_code=status.HTTP_200_OK,
    summary="Submit a query to the AI Financial Brain",
)
async def post_query(
    body: QueryRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    user_id = _verify_ownership(current_user, body.user_id)
    user_query = body.query
    logger.info("orchestration_layer.routing_query user_id=%s query=%s", user_id, user_query[:120])

    try:
        result = await _get_orchestrator().process_query(
            user_query,
            user_id=user_id,
            session_id=body.session_id or "",
        )
    except Exception as exc:
        CHAT_ORCHESTRATION_FAILURES_TOTAL.labels(
            stage="post_query",
            error_type=type(exc).__name__,
        ).inc()
        logger.exception("orchestration_layer.query_failed user_id=%s", user_id)
        raise

    return {
        "answer": result.get("response"),
        "agents_used": list(result.get("agent_results", {}).keys()),
        "confidence": result.get("confidence", 0.0),
        "sources": result.get("sources", []),
        "metadata": {
            "query_type": result.get("query_type"),
            "execution_time_sec": round(result.get("execution_time", 0.0), 3),
        },
    }
@legacy_router.post(
    "/chat",
    response_model=OrchestrationResponse,
    status_code=status.HTTP_200_OK,
    summary="Frontend alias for submitting a query",
)
async def post_chat(
    body: LegacyChatRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Alias for /query to support legacy/current frontend code."""
    uid = _verify_ownership(current_user, body.user_id)
    query_text = body.message or body.query
    if not query_text:
        raise HTTPException(status_code=400, detail="Message or query is required")

    try:
        result = await _get_orchestrator().process_query(
            query_text,
            user_id=uid,
            session_id=body.conversation_id or "",
        )
    except Exception as exc:
        CHAT_ORCHESTRATION_FAILURES_TOTAL.labels(
            stage="post_chat",
            error_type=type(exc).__name__,
        ).inc()
        logger.exception("orchestration_layer.chat_failed user_id=%s", uid)
        raise

    return {
        "answer": result.get("response"),
        "agents_used": list(result.get("agent_results", {}).keys()),
        "confidence": result.get("confidence", 0.0),
        "sources": result.get("sources", []),
        "metadata": {
            "query_type": result.get("query_type"),
            "execution_time_sec": round(result.get("execution_time", 0.0), 3),
        }
    }


@legacy_router.post(
    "/chat/stream",
    status_code=status.HTTP_200_OK,
    summary="Frontend alias for streaming query",
)
async def post_chat_stream(
    body: LegacyChatRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamChunk:
    """Alias for /query/stream."""
    uid = _verify_ownership(current_user, body.user_id)
    query_text = body.message or body.query
    if not query_text:
        raise HTTPException(status_code=400, detail="Message or query is required")

    internal_body = UserQuery(
        user_id=uid,
        query=query_text,
        session_id=body.conversation_id,
    )
    return await post_query_stream(internal_body, request, current_user)


@router.post(
    "/query/stream",
    response_model=StreamChunk,
    status_code=status.HTTP_200_OK,
    summary="Submit a streaming query",
    description=(
        "Accepts a query and returns the first chunk immediately. "
        "Subsequent chunks are delivered via WebSocket on /ws/stream/{session_id}."
    ),
)
async def post_query_stream(
    body: UserQuery,
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamChunk:
    uid = _verify_ownership(current_user, body.user_id)
    query_id = f"q_{uuid.uuid4()}"
    session_id = body.session_id or f"sess_{uuid.uuid4()}"

    await _store_query(request, query_id, {"user_id": uid, "query": body.query, "session_id": session_id})

    redis_client = getattr(request.app.state, "redis", None)
    if redis_client is not None:
        await redis_client.xadd(
            f"stream:{session_id}",
            {
                "query_id": query_id,
                "chunk_id": "0",
                "content": "",
                "done": "false",
            },
        )

    return StreamChunk(
        query_id=query_id,
        chunk_id=0,
        content="",
        done=False,
        metadata={"ws_endpoint": f"/ws/stream/{session_id}"},
    )


@router.get(
    "/query/{query_id}/status",
    response_model=QueryStatus,
    summary="Poll query status",
)
async def get_query_status(
    query_id: str,
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> QueryStatus:
    entry = await _get_query_entry(request, query_id)
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Query not found")
    _verify_ownership(current_user, entry.get("user_id", ""))
    return QueryStatus(
        query_id=query_id,
        status=entry["status"],
        created_at=entry["created_at"],
        completed_at=entry.get("completed_at"),
        error=entry.get("error"),
    )