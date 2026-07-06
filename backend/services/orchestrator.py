"""Orchestrator — the main LangGraph workflow that coordinates all agents.

Graph topology::

    START
      │
      ▼
    classify_query_node
      │
      ▼
    activate_agents_node
      │
      ▼
    execute_agents_node          ← runs parallel groups via asyncio.gather,
      │                             then sequential agents one-by-one
      ▼
    aggregate_results_node
      │
      ├─ critic_enabled? ─── No ──► synthesize_response_node ──► END
      │                         ▲
      │  Yes                    │
      ▼                         │
    critic_node                  │
      │                         │
      ├─ score ≥ threshold ─────┘
      │
      │  score < threshold && revisions < max
      ▼
    revision_node ──► back to activate_agents_node
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import traceback
import uuid
from typing import Any, AsyncIterator

import structlog
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.services.agent_factory import AgentFactory
    from langgraph.graph.state import CompiledStateGraph as CompiledGraph
else:
    # At runtime we don't need the type; just use Any for the annotation.
    CompiledGraph: type = None  # type: ignore[assignment,misc]

from backend.config.schemas import AgentResult, AgentTask, AgentType, QueryType
from backend.observability.metrics import CHAT_ORCHESTRATION_FAILURES_TOTAL
from backend.services.graph_state import GraphState
from backend.services.query_parser import parse_query

logger = structlog.get_logger(__name__)

_session_memory_instance: Any = None
_session_memory_unavailable: bool = False

_memory_manager_instance: Any = None
_memory_manager_unavailable: bool = False


def _get_session_memory():
    """Lazily create a singleton RedisSessionMemory for multi-turn chat
    continuity.

    Conversation memory was implemented (backend/memory/) but never wired
    into the orchestrator, so follow-up questions like "what about last
    month?" had no way to know what "that" referred to. This wires it in
    with best-effort failure handling: if Redis is unreachable, chat keeps
    working exactly as before, just without cross-turn memory.
    """
    global _session_memory_instance, _session_memory_unavailable
    if _session_memory_unavailable:
        return None
    if _session_memory_instance is not None:
        return _session_memory_instance

    try:
        from backend.config.settings import get_settings
        from backend.memory.redis.session_memory import RedisSessionMemory

        settings = get_settings()
        redis_url = getattr(settings, "redis_url", "") or "redis://localhost:6379/0"
        memory = RedisSessionMemory(redis_url=redis_url)
        if not memory.ping():
            logger.warning("session_memory.redis_unreachable")
            _session_memory_unavailable = True
            return None
        _session_memory_instance = memory
        return memory
    except Exception as exc:
        logger.warning("session_memory.init_failed", error=str(exc))
        _session_memory_unavailable = True
        return None


def _get_memory_manager():
    """Lazily create a singleton MemoryManager for long-term cross-session
    memory (semantic pgvector + episodic events + Mem0).

    This surfaces facts the AI should remember across sessions — things like
    the user's risk profile, stated preferences, major life events — so the
    AI genuinely behaves as a 'personal financial brain' rather than starting
    from scratch every conversation.

    Fails silently: if any dependency (Redis, pgvector, Mem0) is unavailable
    the orchestrator simply runs without long-term memory, as before.
    """
    global _memory_manager_instance, _memory_manager_unavailable
    if _memory_manager_unavailable:
        return None
    if _memory_manager_instance is not None:
        return _memory_manager_instance
    try:
        from backend.memory.memory_manager import MemoryManager
        mgr = MemoryManager()
        _memory_manager_instance = mgr
        return mgr
    except Exception as exc:
        logger.warning("memory_manager.init_failed", error=str(exc))
        _memory_manager_unavailable = True
        return None


def _get_agent_factory_cls():
    from backend.services.agent_factory import AgentFactory

    return AgentFactory


def _build_llm_from_settings_lazy(settings: Any) -> Any:
    from backend.services.agent_factory import _build_llm_from_settings

    return _build_llm_from_settings(settings)


def _get_query_router_cls():
    from backend.services.query_router import QueryRouter

    return QueryRouter


def _get_synthesizer_cls():
    from backend.services.synthesizer import ResponseSynthesizer

    return ResponseSynthesizer


def _is_llm_unavailable_response(text: str) -> bool:
    from backend.services.llm_service import is_llm_unavailable_response

    return is_llm_unavailable_response(text)


# ════════════════════════════════════════════════════════════════
# Shared dependency container (singleton per process)
# ════════════════════════════════════════════════════════════════


class _Dependencies:
    """Holds shared singletons injected into every node via module-level getter."""

    def __init__(
        self,
        agent_factory: "AgentFactory | None" = None,
        query_router: Any = None,
        synthesizer: Any = None,
    ) -> None:
        agent_factory_cls = _get_agent_factory_cls()
        query_router_cls = _get_query_router_cls()
        synthesizer_cls = _get_synthesizer_cls()

        self.agent_factory = agent_factory or agent_factory_cls.from_settings()
        self.query_router = query_router or query_router_cls()
        self.synthesizer = synthesizer or synthesizer_cls()


_deps: _Dependencies | None = None


def _get_deps() -> _Dependencies:
    """Return the global dependency container (lazy-initialised)."""
    global _deps  # noqa: PLW0603
    if _deps is None:
        _deps = _Dependencies()
    return _deps


def _reset_deps(deps: _Dependencies | None = None) -> None:
    """Reset the global dependency container.  Used primarily in tests."""
    global _deps  # noqa: PLW0603
    _deps = deps


# ════════════════════════════════════════════════════════════════
# Agent-name → AgentType mapping
# ════════════════════════════════════════════════════════════════

_AGENT_NAME_TO_TYPE: dict[str, AgentType] = {
    "personal_cfo": AgentType.PERSONAL_CFO,
    "market_analyst": AgentType.MARKET_ANALYST,
    "news_sentiment": AgentType.NEWS_SENTIMENT,
    "risk_analyst": AgentType.RISK_ANALYST,
    "portfolio_manager": AgentType.PORTFOLIO_MANAGER,
    "critic": AgentType.CRITIC,
}

_ALL_AGENT_NAMES: list[str] = [
    "personal_cfo",
    "market_analyst",
    "news_sentiment",
    "risk_analyst",
    "portfolio_manager",
]


# ════════════════════════════════════════════════════════════════
# Agent execution helpers
# ════════════════════════════════════════════════════════════════


async def _execute_single_agent(
    agent_name: str,
    state: GraphState,
    merged_results: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Execute a single agent and return ``{"agent_results": {name: result}}``.

    The *merged_results* dict is passed as context so that sequential agents
    can see results from earlier (parallel) agents.
    """
    deps = _get_deps()
    agent_type = _AGENT_NAME_TO_TYPE[agent_name]
    agent = deps.agent_factory.create_agent(agent_type)

    query = state["user_query"]
    entities = state.get("metadata", {}).get("entities", {})
    rag_context: dict[str, Any] = {"market": [], "news": []}

    # Collect critic feedback for revision passes
    critic_feedback = ""
    if state.get("critic_result"):
        critic_result = state["critic_result"]
        fb_list = critic_result.get("recommendations", [])
        if not fb_list:
            fb_list = critic_result.get("data", {}).get("feedback", [])
        critic_feedback = "; ".join(fb_list)

    # Fetch real user financial data (Portfolio & Expenses)
    holdings_data = []
    expenses_data = []
    goals_data = []
    financial_memory = []
    monthly_summaries = []
    try:
        from backend.database.connection import DatabaseManager
        from backend.services.portfolio_service import PortfolioService
        from backend.services.expense_service import ExpenseService
        
        db_mgr = DatabaseManager()
        await db_mgr.initialize_pool()
        
        user_id = state["user_id"]
        
        portfolio_svc = PortfolioService(db_mgr)
        expense_svc = ExpenseService(db_mgr)
        
        holdings_data = await portfolio_svc.get_holdings(user_id)
        expenses_data = await expense_svc.get_expenses(user_id)
        goal_rows = await db_mgr.fetch_all(
            """
            SELECT goal_type, title, description, target_amount, current_amount,
                   monthly_contribution, target_date, priority, status
            FROM financial_goals
            WHERE user_id = $1
            ORDER BY priority DESC, target_date NULLS LAST
            """,
            user_id,
        )
        goals_data = [dict(row) for row in goal_rows]

        if (
            state.get("query_type") == QueryType.FINANCIAL_MEMORY_QUERY.value
            or re.search(r"\b(uploaded|report|document|bill|receipt|expense|medicine|purchase)\b", query, re.IGNORECASE)
        ):
            from backend.services.retriever import (
                retrieve_financial_documents,
                retrieve_monthly_summaries,
            )

            financial_memory = await retrieve_financial_documents(
                db=db_mgr,
                query=query,
                user_id=user_id,
                top_k=8,
            )
            monthly_summaries = await retrieve_monthly_summaries(db_mgr, user_id=user_id)
        
        await db_mgr.close_pool()
    except Exception as exc:
        logger.warning("orchestrator.financial_data_fetch_failed", error=str(exc))

    # ── Market/news grounding ───────────────────────────────────
    # Previously only market_analyst and news_sentiment ever received
    # rag_context — portfolio_manager and risk_analyst (the agents that
    # actually generate buy/sell/hold/rebalance recommendations) ran
    # with zero live market or news data, so "recommendations" were
    # produced from the LLM's general knowledge alone, with no real
    # "market conditions" grounding as required. This fetches market
    # documents for the user's actual held tickers (plus whatever the
    # query mentions) so those agents can cite real data.
    try:
        from backend.services.retriever import retrieve

        market_data: list[dict[str, Any]] = []
        news_data: list[dict[str, Any]] = []

        if agent_name == "market_analyst":
            market_data = retrieve("MarketDocuments", query, query_info=entities)
        elif agent_name == "news_sentiment":
            news_data = retrieve("NewsDocuments", query, query_info=entities)
        elif agent_name in ("portfolio_manager", "risk_analyst"):
            held_tickers = sorted(
                {
                    str(h.get("symbol")).upper()
                    for h in holdings_data
                    if h.get("symbol")
                }
            )[:5]
            for ticker in held_tickers:
                try:
                    market_data.extend(
                        retrieve("MarketDocuments", ticker, query_info={"ticker": ticker})[:2]
                    )
                    news_data.extend(
                        retrieve("NewsDocuments", ticker, query_info={"ticker": ticker})[:2]
                    )
                except Exception as ticker_exc:
                    logger.debug(
                        "agent_execution.ticker_grounding_failed",
                        ticker=ticker,
                        error=str(ticker_exc),
                    )
            if not held_tickers:
                # No holdings yet (e.g. "what should I buy first?") — fall
                # back to general market context from the query itself.
                market_data = retrieve("MarketDocuments", query, query_info=entities)
                news_data = retrieve("NewsDocuments", query, query_info=entities)

        rag_context = {
            "market": market_data,
            "news": news_data,
        }
        logger.info(
            "agent_execution.rag_context",
            agent=agent_name,
            market_docs=len(market_data),
            news_docs=len(news_data),
        )
    except Exception as exc:
        logger.warning("agent_execution.rag_context_failed", error=str(exc), agent=agent_name)

    context = {
        "user_id": state.get("user_id", ""),
        "session_id": state.get("session_id", ""),
        "query_type": state.get("query_type", ""),
        "entities": entities,
        "tickers": entities.get("tickers", []),
        "agent_results": merged_results,
        "rag_context": rag_context,
        "revision_count": state.get("revision_count", 0),
        "critic_feedback": critic_feedback,
        "user_holdings": holdings_data,
        "user_expenses": expenses_data,
        "user_goals": goals_data,
        "financial_memory": financial_memory,
        "monthly_summaries": monthly_summaries,
        # Long-term cross-session memories (semantic, episodic, Mem0)
        # so agents can reference persistent user facts across sessions.
        "long_term_memory": state.get("metadata", {}).get("long_term_memory", {}),
    }

    if agent_name in {"portfolio_manager", "risk_analyst"} and not holdings_data:
        logger.info("grounding.empty_portfolio", agent=agent_name, user_id=state.get("user_id", ""))
        return {
            agent_name: {
                "task_id": "",
                "agent_type": agent_type.value,
                "output": "No portfolio holdings found yet. Add your holdings or upload a financial report before requesting portfolio analysis.",
                "confidence": 1.0,
                "processing_time": 0.0,
                "success": True,
                "summary": "No portfolio holdings found yet. Add your holdings or upload a financial report before requesting portfolio analysis.",
                "sources": ["postgresql"],
                "recommendations": [],
                "data": {"empty_state": True},
            }
        }

    if agent_name == "news_sentiment" and not rag_context.get("news"):
        logger.info("grounding.empty_news", user_id=state.get("user_id", ""))
        return {
            agent_name: {
                "task_id": "",
                "agent_type": agent_type.value,
                "output": "No matching indexed news articles were found. Run the news ingestion flow or ask about a topic with available live news context.",
                "confidence": 1.0,
                "processing_time": 0.0,
                "success": True,
                "summary": "No matching indexed news articles were found. Run the news ingestion flow or ask about a topic with available live news context.",
                "sources": ["NewsDocuments"],
                "recommendations": [],
                "data": {"empty_state": True},
            }
        }

    if agent_name == "market_analyst" and not rag_context.get("market"):
        logger.info("grounding.empty_market", user_id=state.get("user_id", ""))
        return {
            agent_name: {
                "task_id": "",
                "agent_type": agent_type.value,
                "output": "No matching indexed market data was found. Run the market ingestion flow or ask about a symbol with available live market context.",
                "confidence": 1.0,
                "processing_time": 0.0,
                "success": True,
                "summary": "No matching indexed market data was found. Run the market ingestion flow or ask about a symbol with available live market context.",
                "sources": ["MarketDocuments"],
                "recommendations": [],
                "data": {"empty_state": True},
            }
        }

    task = AgentTask(
        agent_type=agent_type,
        query=query,
        context=context,
    )

    t0 = time.perf_counter()
    try:
        result: AgentResult = await agent.execute(task)
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        CHAT_ORCHESTRATION_FAILURES_TOTAL.labels(
            stage=f"agent:{agent_name}",
            error_type=type(exc).__name__,
        ).inc()
        logger.error(
            "agent_execution.failed",
            agent=agent_name,
            error=str(exc),
            elapsed=elapsed,
            traceback=traceback.format_exc(),
        )
        return {
            agent_name: {
                "task_id": str(task.task_id),
                "agent_type": agent_type.value,
                "output": f"Agent {agent_name} failed: {exc}",
                "confidence": 0.0,
                "processing_time": elapsed,
                "success": False,
                "summary": f"Agent {agent_name} encountered an error: {exc}",
                "sources": [],
                "recommendations": [],
                "data": {"error": str(exc)},
            }
        }

    elapsed = time.perf_counter() - t0
    logger.info(
        "agent_execution.completed",
        agent=agent_name,
        confidence=result.confidence,
        elapsed=elapsed,
    )

    result_dict: dict[str, Any] = {
        "task_id": str(result.task_id),
        "agent_type": result.agent_type.value,
        "output": result.output,
        "confidence": result.confidence,
        "processing_time": result.processing_time + elapsed,
        "success": True,
        "summary": result.output,
        "sources": result.metadata.get("sources", []),
        "recommendations": result.metadata.get("recommendations", []),
        "data": {
            k: v
            for k, v in result.metadata.items()
            if k not in ("sources", "recommendations")
        },
    }

    return {agent_name: result_dict}


# ════════════════════════════════════════════════════════════════
# Node functions
# ════════════════════════════════════════════════════════════════
# Each node receives the full GraphState and returns a partial dict
# that LangGraph merges into the running state.
# ════════════════════════════════════════════════════════════════


# ── 1. Classify ────────────────────────────────────────────────


def classify_query_node(state: GraphState) -> dict[str, Any]:
    """Node 1 — classify the user query and extract entities."""
    deps = _get_deps()
    query = state["user_query"]
    query_lower = query.lower()
    t0 = time.perf_counter()

    logger.info("node.classify_query.start", query=query[:120])

    try:
        query_type = deps.query_router.classify_query(query)
        entities = deps.query_router.extract_entities(query)
        parsed = parse_query(query)
        query_type_name = query_type.value

        if query_type_name == "general" and parsed.query_type == "general":
            execution_mode = "simple"
        else:
            execution_mode = "agent"
        elapsed = time.perf_counter() - t0

        logger.info(
            "node.classify_query.done",
            query_type=query_type_name,
            entities=entities,
            elapsed=elapsed,
        )

        meta = dict(state.get("metadata", {}))
        meta["classification_time"] = elapsed
        meta["entities"] = entities
        meta["parsed_query"] = parsed.to_dict()
        if parsed.entity:
            logger.info("Detected entity: %s", parsed.entity)

        return {
            "query_type": query_type_name,
            "execution_mode": execution_mode,
            "metadata": meta,
            "error": None,
        }
    except Exception as exc:
        logger.error("node.classify_query.error", error=str(exc))
        if any(
            word in query_lower
            for word in ("news", "headline", "headlines", "article", "articles")
        ):
            return {
                "query_type": "news",
                "execution_mode": "agent",
                "metadata": {
                    "entities": {"tickers": [], "amounts": [], "dates": [], "sectors": []},
                    "classification_fallback": "keyword_news",
                },
                "error": None,
            }
        return {
            "query_type": "general",
            "execution_mode": "simple",
            "error": f"classify_query_node: {exc}",
        }


# ── 2. Activate agents ────────────────────────────────────────


def activate_agents_node(state: GraphState) -> dict[str, Any]:
    """Node 2 — determine which agents to run and in what order."""
    deps = _get_deps()
    query_type_str = state.get("query_type", "general")
    mode = state.get("execution_mode", "agent")
    query = state["user_query"]
    t0 = time.perf_counter()

    logger.info("node.activate_agents.start", query_type=query_type_str)

    try:
        query_type = QueryType(query_type_str)
    except ValueError:
        query_type = QueryType.MARKET_QUERY if query_type_str == "news" else QueryType.GENERAL

    routed_sequential, routed_parallel_groups = deps.query_router.determine_active_agents(
        query_type, query
    )
    if mode == "full":
        active = _ALL_AGENT_NAMES
    elif mode == "agent":
        active = sorted({
            name
            for group in routed_parallel_groups
            for name in group
        } | set(routed_sequential))
    elif mode == "simple":
        active = []
    else:
        active = []

    if mode == "full":
        parallel_groups = []
        sequential = list(_ALL_AGENT_NAMES)
    else:
        parallel_groups = [
            [name for name in group if name in active]
            for group in routed_parallel_groups
        ]
        parallel_groups = [group for group in parallel_groups if group]
        sequential = [name for name in routed_sequential if name in active]
    elapsed = time.perf_counter() - t0

    logger.info(
        "node.activate_agents.done",
        active_agents=active,
        parallel_groups=parallel_groups,
        sequential=sequential,
        elapsed=elapsed,
    )

    meta = dict(state.get("metadata", {}))
    meta["activation_time"] = elapsed

    return {
        "active_agents": active,
        "sequential_agents": sequential,
        "parallel_groups": parallel_groups,
        "metadata": meta,
    }


# ── 3. Execute agents (parallel + sequential) ──────────────────


async def execute_agents_node(state: GraphState) -> dict[str, Any]:
    """Node 3 — execute all active agents with proper parallel/sequential ordering.

    *Phase 1 (parallel):* Agents within each ``parallel_group`` run
    concurrently via ``asyncio.gather``.  Multiple groups run one after
    another (each subsequent group can see results from earlier groups).

    *Phase 2 (sequential):* Sequential agents (e.g. portfolio_manager
    after market analysis) run one-by-one.  Each receives the merged
    results of all parallel agents as context.
    """
    parallel_groups: list[list[str]] = state.get("parallel_groups", [])
    sequential: list[str] = state.get("sequential_agents", [])
    existing_results = dict(state.get("agent_results", {}))

    t0 = time.perf_counter()
    logger.info(
        "node.execute_agents.start",
        parallel_groups=parallel_groups,
        sequential=sequential,
    )

    # ── Phase 1: Parallel groups ───────────────────────────────
    for group_idx, group in enumerate(parallel_groups):
        coros = [
            _execute_single_agent(name, state, existing_results)
            for name in group
        ]
        group_results = await asyncio.gather(*coros, return_exceptions=True)

        for name, result in zip(group, group_results):
            if isinstance(result, BaseException):
                logger.error(
                    "node.execute_agents.parallel_failure",
                    agent=name,
                    error=str(result),
                    group=group_idx,
                )
                existing_results[name] = {
                    "task_id": "",
                    "agent_type": name,
                    "output": f"Agent {name} failed: {result}",
                    "confidence": 0.0,
                    "processing_time": 0.0,
                    "success": False,
                    "summary": f"Agent {name} encountered an error.",
                    "sources": [],
                    "recommendations": [],
                    "data": {"error": str(result)},
                }
            else:
                existing_results.update(result)

    # ── Phase 2: Sequential agents ─────────────────────────────
    for name in sequential:
        try:
            result = await _execute_single_agent(name, state, existing_results)
            existing_results.update(result)
        except Exception as exc:
            logger.error(
                "node.execute_agents.sequential_failure",
                agent=name,
                error=str(exc),
            )
            existing_results[name] = {
                "task_id": "",
                "agent_type": name,
                "output": f"Agent {name} failed: {exc}",
                "confidence": 0.0,
                "processing_time": 0.0,
                "success": False,
                "summary": f"Agent {name} encountered an error.",
                "sources": [],
                "recommendations": [],
                "data": {"error": str(exc)},
            }

    elapsed = time.perf_counter() - t0

    meta = dict(state.get("metadata", {}))
    meta["agent_execution_time"] = elapsed

    logger.info(
        "node.execute_agents.done",
        agents_completed=len(existing_results),
        elapsed=elapsed,
    )

    return {
        "agent_results": existing_results,
        "metadata": meta,
    }


# ── 4. Aggregate results ──────────────────────────────────────


def aggregate_results_node(state: GraphState) -> dict[str, Any]:
    """Node 4 — merge all agent results into a unified structure.

    Computes aggregate confidence, deduplicates sources and
    recommendations across all agent outputs.
    """
    t0 = time.perf_counter()
    agent_results: dict[str, Any] = state.get("agent_results", {})

    logger.info(
        "node.aggregate_results.start", agent_count=len(agent_results)
    )

    total_conf: float = 0.0
    conf_count = 0
    all_sources: list[str] = []
    all_recommendations: list[str] = []
    source_seen: set[str] = set()
    rec_seen: set[str] = set()
    llm_unavailable = False

    for agent_name, result in agent_results.items():
        if not isinstance(result, dict):
            continue
        if result.get("success"):
            total_conf += result.get("confidence", 0.0)
            conf_count += 1

        summary_text = str(result.get("summary", ""))
        output_text = str(result.get("output", ""))
        if _is_llm_unavailable_response(summary_text) or _is_llm_unavailable_response(output_text):
            llm_unavailable = True

        for src in result.get("sources", []):
            if src not in source_seen:
                source_seen.add(src)
                all_sources.append(src)
        for rec in result.get("recommendations", []):
            if rec not in rec_seen:
                rec_seen.add(rec)
                all_recommendations.append(rec)

    confidence = total_conf / conf_count if conf_count else 0.0
    if llm_unavailable:
        confidence = min(confidence, 0.2)
    elapsed = time.perf_counter() - t0

    meta = dict(state.get("metadata", {}))
    meta["aggregation_time"] = elapsed
    meta["llm_unavailable"] = llm_unavailable

    logger.info(
        "node.aggregate_results.done",
        confidence=confidence,
        source_count=len(all_sources),
        llm_unavailable=llm_unavailable,
        elapsed=elapsed,
    )

    return {
        "confidence": confidence,
        "sources": all_sources,
        "recommendations": all_recommendations,
        "metadata": meta,
    }


# ── 5. Critic ─────────────────────────────────────────────────


async def critic_node(state: GraphState) -> dict[str, Any]:
    """Node 5 — run the critic agent to evaluate aggregated results."""
    t0 = time.perf_counter()
    logger.info("node.critic.start")

    try:
        result_map = await _execute_single_agent("critic", state, state.get("agent_results", {}))
        critic_data = result_map.get("critic", {})
    except Exception as exc:
        CHAT_ORCHESTRATION_FAILURES_TOTAL.labels(
            stage="critic",
            error_type=type(exc).__name__,
        ).inc()
        logger.error(
            "node.critic.failed",
            error=str(exc),
            traceback=traceback.format_exc(),
        )
        critic_data = {
            "success": False,
            "confidence": 0.0,
            "recommendations": [],
            "data": {"error": str(exc), "overall_score": 1.0},
        }
    elapsed = time.perf_counter() - t0

    meta = dict(state.get("metadata", {}))
    meta["critic_time"] = elapsed

    logger.info(
        "node.critic.done",
        score=critic_data.get("data", {}).get("overall_score", 0),
        elapsed=elapsed,
    )

    return {
        "critic_result": critic_data,
        "metadata": meta,
    }


# ── 6. Revision ───────────────────────────────────────────────


def revision_node(state: GraphState) -> dict[str, Any]:
    """Node 6 — apply critic feedback and increment revision counter."""
    revision_count = state.get("revision_count", 0) + 1
    max_revisions = state.get("max_revisions", 3)

    logger.info(
        "node.revision",
        revision_count=revision_count,
        max_revisions=max_revisions,
    )

    feedback = ""
    if state.get("critic_result"):
        fb_list = state["critic_result"].get("recommendations", [])
        if not fb_list:
            fb_list = state["critic_result"].get("data", {}).get("feedback", [])
        feedback = "; ".join(fb_list)

    meta = dict(state.get("metadata", {}))
    meta["last_revision_feedback"] = feedback

    return {
        "revision_count": revision_count,
        "metadata": meta,
    }


# ── 7. Synthesize final response ──────────────────────────────


def synthesize_response_node(state: GraphState) -> dict[str, Any]:
    """Node 7 — produce the final natural-language response."""
    deps = _get_deps()
    query = state["user_query"]
    mode = state.get("execution_mode", "agent")
    agent_results = state.get("agent_results", {})
    t0 = time.perf_counter()

    logger.info("node.synthesize_response.start")

    def clean_response(text: str) -> str:
        banned_phrases = [
            "Executive Summary",
            "Detailed Analysis",
            "Confidence Level",
            "Sources Used",
            "Key Takeaways",
            "Suggested Follow-up",
            "Agents:",
            "Confidence:",
            "Sources:",
            "Agent:",
        ]
        cleaned = text
        for phrase in banned_phrases:
            cleaned = cleaned.replace(phrase, "")
        return cleaned.strip()

    def fallback_human_response(query_text: str, summaries: list[str]) -> str:
        usable = [
            clean_response(str(s))
            for s in summaries
            if s and not _is_llm_unavailable_response(str(s))
        ]
        usable = [s for s in usable if s]
        if usable:
            return " ".join(usable)

        query_lower = query_text.strip().lower()
        if query_lower in {"hi", "hello", "hey"}:
            return "Hi! How can I help you today?"
        return (
            "I can help with that, but I'm temporarily unable to generate a full answer right now. "
            "Please try again in a moment."
        )

    def extract_quantitative_output(text: str) -> str:
        marker = "## Quantitative model outputs"
        if marker not in text:
            return ""
        return text[text.index(marker):].strip()

    llm = getattr(deps.synthesizer, "llm", None) or getattr(
        deps.synthesizer, "_llm", None
    )

    try:
        if mode == "simple":
            if llm is not None:
                try:
                    response = llm.invoke(
                        f"Respond naturally and briefly to this user message:\n\n{query}"
                    )
                    response_text = getattr(response, "content", response)
                except Exception as exc:
                    logger.error(
                        "synthesize_response_node.simple_mode.llm_failed",
                        error=str(exc),
                        query=query[:100],
                    )
                    response_text = fallback_human_response(query, [])
            else:
                response_text = fallback_human_response(query, [])

            return {
                "final_response": clean_response(str(response_text)),
                "confidence": 0.9,
                "metadata": state.get("metadata", {}),
                "error": None,
            }

        clean_data: list[str] = []
        for _, result in agent_results.items():
            if isinstance(result, dict) and result.get("success"):
                summary = str(result.get("summary", ""))
                quantitative = extract_quantitative_output(summary)
                if quantitative:
                    clean_data.append(quantitative)
                elif summary and not _is_llm_unavailable_response(summary):
                    clean_data.append(summary)
        agent_summaries = "\n".join(item for item in clean_data if item).strip()
        if not agent_summaries:
            agent_summaries = "No additional insights were provided."

        rag_context: dict[str, Any] = {"market": [], "news": []}
        try:
            from backend.services.retriever import retrieve

            entities = state.get("metadata", {}).get("entities", {})
            active_agents = set(state.get("active_agents", []))
            market_data = (
                retrieve("MarketDocuments", query, query_info=entities)
                if "market_analyst" in active_agents
                else []
            )
            news_data = (
                retrieve("NewsDocuments", query, query_info=entities)
                if "news_sentiment" in active_agents
                else []
            )
            rag_context = {
                "market": market_data,
                "news": news_data,
            }
        except Exception as exc:
            logger.warning("synthesize_response.rag_context_failed", error=str(exc))

        def compact_rag(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            compacted: list[dict[str, Any]] = []
            for item in items[:5]:
                metadata = item.get("metadata", {}) if isinstance(item, dict) else {}
                compacted.append(
                    {
                        "title": item.get("title", ""),
                        "content": str(item.get("content", ""))[:700],
                        "date": metadata.get("date", ""),
                        "tickers": metadata.get("tickerSymbols", []),
                    }
                )
            return compacted

        rag_context_text = json.dumps(
            {
                "market": compact_rag(rag_context.get("market", [])),
                "news": compact_rag(rag_context.get("news", [])),
            },
            default=str,
            ensure_ascii=False,
        )
        rag_fallback_summaries: list[str] = []
        for item in compact_rag(rag_context.get("news", [])):
            title = item.get("title", "").strip()
            content = item.get("content", "").strip()
            if title or content:
                rag_fallback_summaries.append(f"{title}: {content}".strip(": "))
        for item in compact_rag(rag_context.get("market", [])):
            title = item.get("title", "").strip()
            content = item.get("content", "").strip()
            if title or content:
                rag_fallback_summaries.append(f"{title}: {content}".strip(": "))

        prompt = f"""You are a professional AI assistant.

Your job is to generate a clean, natural, human-like response.

STRICT RULES (MANDATORY):
- NEVER include headings like "Executive Summary", "Detailed Analysis", "Conclusion"
- NEVER include "Confidence", "Sources", or "Agent"
- NEVER mention internal systems, tools, or roles
- NEVER expose structured sections or labels
- NEVER output bullet-point reports unless explicitly needed
- Use ONLY retrieved context relevant to the query entity/ticker/index
- Ignore unrelated retrieved documents completely
- Never mention unrelated companies or blend unrelated financial topics
- If relevant retrieved context is insufficient, say that clearly and answer generally

RESPONSE STYLE:
- Speak like a human expert
- Be clear, direct, and conversational
- Avoid robotic or report-style formatting
- Keep answers concise unless depth is required
- Only include structure if it feels natural (not forced headings)

INPUT:
User Query:
{query}

Insights:
{agent_summaries}

Retrieved Context:
{rag_context_text}

OUTPUT:
Write a natural, clean answer as if you are directly helping the user."""

        if llm is not None:
            try:
                logger.debug(
                    "synthesize_response_node.llm_invoke.start",
                    prompt_length=len(prompt),
                    agent_summaries_count=len(clean_data),
                )
                llm_response = llm.invoke(prompt)
                final_response = getattr(llm_response, "content", llm_response)
                if final_response is None:
                    logger.warning(
                        "synthesize_response_node.llm_response_none",
                        query=query[:100],
                    )
                    final_response = fallback_human_response(query, clean_data + rag_fallback_summaries)
                else:
                    final_response = clean_response(str(final_response))
                    logger.debug(
                        "synthesize_response_node.llm_response_success",
                        response_length=len(final_response),
                    )
            except Exception as exc:
                logger.error(
                    "synthesize_response_node.llm_invoke_failed",
                    error=str(exc),
                    error_type=type(exc).__name__,
                    query=query[:100],
                    agent_count=len(clean_data),
                )
                final_response = fallback_human_response(query, clean_data + rag_fallback_summaries)
        else:
            logger.debug("synthesize_response_node.llm_not_available")
            final_response = fallback_human_response(query, clean_data + rag_fallback_summaries)
        elapsed = time.perf_counter() - t0

        meta = dict(state.get("metadata", {}))
        meta["synthesis_time"] = elapsed
        total = (
            meta.get("classification_time", 0)
            + meta.get("activation_time", 0)
            + meta.get("agent_execution_time", 0)
            + meta.get("aggregation_time", 0)
            + meta.get("critic_time", 0)
            + elapsed
        )
        meta["total_time"] = total

        logger.info("node.synthesize_response.done", elapsed=elapsed)

        return {
            "final_response": final_response,
            "confidence": state.get("confidence", 0.8),
            "metadata": meta,
            "error": None,
        }
    except Exception as exc:
        logger.error("node.synthesize_response.error", error=str(exc))
        return {
            "final_response": (
                f"An error occurred while generating the response: {exc}"
            ),
            "error": f"synthesize_response_node: {exc}",
        }


# ════════════════════════════════════════════════════════════════
# Conditional routing helpers
# ════════════════════════════════════════════════════════════════


def _should_run_critic(state: GraphState) -> str:
    """Conditional edge from ``aggregate_results_node``.

    Routes to critic when critic is enabled, otherwise skips to synthesis.
    """
    meta = state.get("metadata", {}) or {}
    critic_enabled = bool(meta.get("critic_enabled"))
    max_revisions = int(state.get("max_revisions") or 0)
    if critic_enabled and max_revisions > 0:
        return "critic"
    return "synthesize_response"


def route_after_classification(state: GraphState) -> str:
    if state.get("execution_mode") == "simple":
        return "synthesize_response"
    return "activate_agents"


def _route_by_critique(state: GraphState) -> str:
    """Conditional edge from ``critic_node``.

    Returns:
    * ``"revision"`` — if quality score is below threshold and revisions remain.
    * ``"synthesize_response"`` — otherwise (response is good enough or max
      revisions reached).
    """
    critic_result = state.get("critic_result") or {}
    data = critic_result.get("data", {}) if isinstance(critic_result, dict) else {}
    try:
        score = float(data.get("overall_score", critic_result.get("confidence", 1.0)))
    except (TypeError, ValueError):
        score = 1.0
    min_score = float((state.get("metadata", {}) or {}).get("min_quality_score", 0.75))
    revision_count = int(state.get("revision_count") or 0)
    max_revisions = int(state.get("max_revisions") or 0)
    if score < min_score and revision_count < max_revisions:
        return "revision"
    return "synthesize_response"

# ════════════════════════════════════════════════════════════════
# Graph builder
# ════════════════════════════════════════════════════════════════


def build_orchestration_graph() -> CompiledGraph:
    """Build and compile the full agent orchestration graph.

    Returns a :class:`CompiledGraph` ready for ``.invoke()`` / ``.ainvoke()``
    / ``.astream()`` calls.

    Graph structure::

        START
          │
          ▼
        classify_query_node ──► activate_agents_node ──► execute_agents_node
          │                                                    │
          │                                                    ▼
          │                                            aggregate_results_node
          │                                              │              │
          │                                     critic_enabled?   critic_enabled?
          │                                         │ No              │ Yes
          │                                         ▼                 ▼
          │                              synthesize_response    critic_node
          │                                       ▲            │         │
          │                                       │     score<threshold  score≥threshold
          │                                       │             │             │
          │                                       │         revision_node      │
          │                                       │             │              │
          │                                       └─────────────┘              │
          │                                       (back to activate_agents)    │
          │                                                                    │
          └──── END ◄────────────────── synthesize_response_node ◄─────────────┘
    """
    from langgraph.graph import END, StateGraph

    graph = StateGraph(GraphState)

    # ── Add all nodes ───────────────────────────────────────────
    graph.add_node("classify_query", classify_query_node)
    graph.add_node("activate_agents", activate_agents_node)
    graph.add_node("execute_agents", execute_agents_node)
    graph.add_node("aggregate_results", aggregate_results_node)
    graph.add_node("critic", critic_node)
    graph.add_node("revision", revision_node)
    graph.add_node("synthesize_response", synthesize_response_node)

    # ── Set entry point ─────────────────────────────────────────
    graph.set_entry_point("classify_query")

    # ── Fixed edges ─────────────────────────────────────────────
    graph.add_conditional_edges(
        "classify_query",
        route_after_classification,
        {
            "synthesize_response": "synthesize_response",
            "activate_agents": "activate_agents",
        },
    )
    graph.add_edge("activate_agents", "execute_agents")
    graph.add_edge("execute_agents", "aggregate_results")

    # aggregate_results → critic or synthesize (conditional)
    graph.add_conditional_edges(
        "aggregate_results",
        _should_run_critic,
        {
            "critic": "critic",
            "synthesize_response": "synthesize_response",
        },
    )

    # critic → revision or synthesize (conditional)
    graph.add_conditional_edges(
        "critic",
        _route_by_critique,
        {
            "revision": "revision",
            "synthesize_response": "synthesize_response",
        },
    )

    # revision → back to activate_agents for another pass
    graph.add_edge("revision", "activate_agents")

    # synthesize → END
    graph.add_edge("synthesize_response", END)

    # ── Compile ─────────────────────────────────────────────────
    compiled = graph.compile()
    logger.info("orchestration_graph.compiled")
    return compiled


# ════════════════════════════════════════════════════════════════
# Orchestrator class
# ════════════════════════════════════════════════════════════════


class Orchestrator:
    """High-level wrapper around the compiled LangGraph workflow.

    Provides:
    * ``process_query`` — async execution returning a result dict.
    * ``process_query_stream`` — async generator yielding streaming events.
    * Configurable critic loop, timeout, and error recovery.
    """

    def __init__(
        self,
        *,
        # Disabled: Groq free-tier 429 fix (re-enable after upgrade to Dev/Pro tier)
        # critic_enabled: bool = True,
        critic_enabled: bool = False,
        # max_revisions: int = 3,
        max_revisions: int = 0,
        min_quality_score: float = 0.75,
        timeout_seconds: float = 120.0,
        agent_factory: "AgentFactory | None" = None,
    ) -> None:
        logger.info("orchestrator.initializing")
        # Initialise global deps
        from backend.config.settings import get_settings
        settings = get_settings()
        
        # Build LLM from settings to pass to synthesizer and factory
        _llm = _build_llm_from_settings_lazy(settings)
        logger.info("orchestrator.dependencies_loaded")
        
        # Task 5: Add a startup log to confirm LLM loaded
        import logging
        logging.getLogger(__name__).info(f"Orchestrator LLM loaded: {type(_llm).__name__ if _llm else 'NONE — CHECK GROQ_API_KEY'}")

        agent_factory_cls = _get_agent_factory_cls()
        query_router_cls = _get_query_router_cls()
        synthesizer_cls = _get_synthesizer_cls()

        factory = agent_factory or agent_factory_cls(llm=_llm)
        router = query_router_cls(llm=_llm)
        synthesizer = synthesizer_cls(llm=_llm)
        _reset_deps(
            _Dependencies(
                agent_factory=factory,
                query_router=router,
                synthesizer=synthesizer,
            )
        )

        self._graph: CompiledGraph = build_orchestration_graph()
        self._critic_enabled = critic_enabled
        self._max_revisions = max_revisions
        self._min_quality_score = min_quality_score
        self._timeout_seconds = timeout_seconds

    # ── Async API ───────────────────────────────────────────────

    async def process_query(
        self,
        user_query: str,
        user_id: str = "",
        session_id: str = "",
    ) -> dict[str, Any]:
        """Execute the full orchestration pipeline and return a result dict.

        Parameters
        ----------
        user_query:
            The user's natural-language question.
        user_id:
            Required user identifier for isolated financial memory retrieval.
        session_id:
            Optional session identifier for conversation continuity.

        Returns
        -------
        dict
            Structured result with keys: ``response``, ``confidence``,
            ``sources``, ``recommendations``, ``agent_results``,
            ``query_type``, ``execution_time``, ``revision_count``,
            ``error``, ``metadata``.
        """
        if not user_id.strip():
            raise ValueError("user_id is required")
        if not session_id:
            session_id = str(uuid.uuid4())

        t0 = time.perf_counter()

        # ── Conversation continuity ──────────────────────────────
        # Pull the last few turns of this session (best-effort) so
        # follow-up questions like "what about last month?" or "and the
        # second one?" have something to resolve against. We fold this
        # into the query text itself (rather than the graph schema) to
        # avoid touching every downstream agent's prompt construction.
        effective_query = user_query
        session_memory = _get_session_memory()
        if session_memory is not None:
            try:
                history = session_memory.get_session_history(user_id, session_id, limit=6)
                prior_user_turns = [
                    m.get("content", "") for m in history if m.get("role") == "user"
                ][-3:]
                if prior_user_turns:
                    history_block = "\n".join(f"- {q}" for q in prior_user_turns if q)
                    if history_block:
                        effective_query = (
                            f"{user_query}\n\n"
                            "[Recent conversation context — earlier questions this "
                            "session, for resolving follow-ups only, do not repeat "
                            f"these back to the user]\n{history_block}"
                        )
            except Exception as exc:
                logger.warning("session_memory.history_fetch_failed", error=str(exc))

        # ── Long-term memory (cross-session user knowledge) ─────────────
        # Fetch semantic + episodic + Mem0 memories relevant to this query.
        # These are stored in graph metadata so the synthesizer and agents
        # can reference them. Fails silently if unavailable.
        long_term_context: dict[str, Any] = {}
        memory_manager = _get_memory_manager()
        if memory_manager is not None:
            try:
                long_term_context = await memory_manager.get_full_context(
                    user_id=user_id,
                    session_id=session_id,
                    query=user_query,
                    session_limit=6,
                    semantic_top_k=5,
                    episodic_top_k=5,
                )
            except Exception as exc:
                logger.warning("memory_manager.get_full_context_failed", error=str(exc))

        initial_state: GraphState = {
            "user_query": effective_query,
            "user_id": user_id,
            "session_id": session_id,
            "messages": [],
            "agent_results": {},
            "active_agents": [],
            "sequential_agents": [],
            "parallel_groups": [],
            "critic_result": None,
            "revision_count": 0,
            "max_revisions": self._max_revisions,
            "final_response": "",
            "confidence": 0.0,
            "sources": [],
            "recommendations": [],
            "error": None,
            "metadata": {
                "critic_enabled": self._critic_enabled,
                "min_quality_score": self._min_quality_score,
                "long_term_memory": long_term_context,
            },
        }

        try:
            final_state = await asyncio.wait_for(
                self._graph.ainvoke(initial_state),
                timeout=self._timeout_seconds,
            )
        except asyncio.TimeoutError:
            CHAT_ORCHESTRATION_FAILURES_TOTAL.labels(
                stage="process_query",
                error_type="TimeoutError",
            ).inc()
            logger.error("orchestrator.timeout", timeout=self._timeout_seconds)
            return {
                "response": "The request timed out. Please try a more specific query.",
                "confidence": 0.0,
                "sources": [],
                "recommendations": [],
                "agent_results": {},
                "query_type": "",
                "execution_time": time.perf_counter() - t0,
                "revision_count": 0,
                "error": "TIMEOUT",
                "metadata": {"timeout_seconds": self._timeout_seconds},
            }
        except Exception as exc:
            CHAT_ORCHESTRATION_FAILURES_TOTAL.labels(
                stage="process_query",
                error_type=type(exc).__name__,
            ).inc()
            logger.error(
                "orchestrator.unhandled_error",
                error=str(exc),
                traceback=traceback.format_exc(),
            )
            return {
                "response": f"An unexpected error occurred: {exc}",
                "confidence": 0.0,
                "sources": [],
                "recommendations": [],
                "agent_results": {},
                "query_type": "",
                "execution_time": time.perf_counter() - t0,
                "revision_count": 0,
                "error": str(exc),
                "metadata": {},
            }

        execution_time = time.perf_counter() - t0

        final_response_text = final_state.get("final_response", "")

        if session_memory is not None:
            try:
                session_memory.add_message(user_id, session_id, "user", user_query)
                if final_response_text:
                    session_memory.add_message(
                        user_id, session_id, "assistant", final_response_text
                    )
            except Exception as exc:
                logger.warning("session_memory.persist_failed", error=str(exc))

        # ── Long-term memory: persist this interaction ────────────────────
        # Extracts facts worth remembering across sessions (risk profile,
        # stated preferences, major financial events) and stores them in
        # pgvector + episodic memory + Mem0, so the AI genuinely learns
        # the user's financial life over time.
        if memory_manager is not None and final_response_text:
            try:
                await memory_manager.create_memory_from_interaction(
                    user_id=user_id,
                    session_id=session_id,
                    query=user_query,
                    agent_results=final_state.get("agent_results", {}),
                    final_response=final_response_text,
                )
            except Exception as exc:
                logger.warning("memory_manager.create_memory_failed", error=str(exc))

        return {
            "response": final_response_text,
            "confidence": final_state.get("confidence", 0.0),
            "sources": final_state.get("sources", []),
            "recommendations": final_state.get("recommendations", []),
            "agent_results": final_state.get("agent_results", {}),
            "query_type": final_state.get("query_type", ""),
            "execution_time": execution_time,
            "revision_count": final_state.get("revision_count", 0),
            "error": final_state.get("error"),
            "metadata": final_state.get("metadata", {}),
        }

    # ── Streaming API ───────────────────────────────────────────

    async def process_query_stream(
        self,
        user_query: str,
        user_id: str = "",
        session_id: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        """Async generator that yields intermediate results as the graph executes.

        Each yielded dict has a ``type`` key (one of ``"classification"``,
        ``"agent_start"``, ``"agent_result"``, ``"aggregate"``, ``"critic"``,
        ``"revision"``, ``"final"``, ``"error"``) and corresponding data.
        """
        if not user_id.strip():
            raise ValueError("user_id is required")
        if not session_id:
            session_id = str(uuid.uuid4())

        effective_query = user_query
        session_memory = _get_session_memory()
        if session_memory is not None:
            try:
                history = session_memory.get_session_history(user_id, session_id, limit=6)
                prior_user_turns = [
                    m.get("content", "") for m in history if m.get("role") == "user"
                ][-3:]
                if prior_user_turns:
                    history_block = "\n".join(f"- {q}" for q in prior_user_turns if q)
                    if history_block:
                        effective_query = (
                            f"{user_query}\n\n"
                            "[Recent conversation context — earlier questions this "
                            "session, for resolving follow-ups only, do not repeat "
                            f"these back to the user]\n{history_block}"
                        )
            except Exception as exc:
                logger.warning("session_memory.history_fetch_failed", error=str(exc))

        initial_state: GraphState = {
            "user_query": effective_query,
            "user_id": user_id,
            "session_id": session_id,
            "messages": [],
            "agent_results": {},
            "active_agents": [],
            "sequential_agents": [],
            "parallel_groups": [],
            "critic_result": None,
            "revision_count": 0,
            "max_revisions": self._max_revisions,
            "final_response": "",
            "confidence": 0.0,
            "sources": [],
            "recommendations": [],
            "error": None,
            "metadata": {
                "critic_enabled": self._critic_enabled,
                "min_quality_score": self._min_quality_score,
            },
        }

        try:
            async for event in self._graph.astream(
                initial_state, stream_mode="updates"
            ):
                if not isinstance(event, dict):
                    continue

                for node_name, node_output in event.items():
                    if not isinstance(node_output, dict):
                        continue

                    if node_name == "classify_query":
                        yield {
                            "type": "classification",
                            "query_type": node_output.get("query_type", "general"),
                            "entities": node_output.get("metadata", {}).get("entities", {}),
                        }

                    elif node_name == "activate_agents":
                        yield {
                            "type": "activation",
                            "active_agents": node_output.get("active_agents", []),
                            "parallel_groups": node_output.get("parallel_groups", []),
                            "sequential_agents": node_output.get("sequential_agents", []),
                        }

                    elif node_name == "execute_agents":
                        agent_results = node_output.get("agent_results", {})
                        for agent_name, result in agent_results.items():
                            if isinstance(result, dict):
                                yield {
                                    "type": "agent_result",
                                    "agent": agent_name,
                                    "data": {
                                        "summary": result.get("summary", ""),
                                        "confidence": result.get("confidence", 0.0),
                                        "success": result.get("success", True),
                                        "sources": result.get("sources", []),
                                    },
                                }

                    elif node_name == "aggregate_results":
                        yield {
                            "type": "aggregate",
                            "confidence": node_output.get("confidence", 0.0),
                            "source_count": len(node_output.get("sources", [])),
                            "recommendation_count": len(node_output.get("recommendations", [])),
                        }

                    elif node_name == "critic":
                        critic_result = node_output.get("critic_result", {})
                        yield {
                            "type": "critic",
                            "result": critic_result,
                        }

                    elif node_name == "revision":
                        yield {
                            "type": "revision",
                            "revision_count": node_output.get("revision_count", 0),
                        }

                    elif node_name == "synthesize_response":
                        final_text = node_output.get("final_response", "")
                        if session_memory is not None:
                            try:
                                session_memory.add_message(user_id, session_id, "user", user_query)
                                if final_text:
                                    session_memory.add_message(
                                        user_id, session_id, "assistant", final_text
                                    )
                            except Exception as exc:
                                logger.warning("session_memory.persist_failed", error=str(exc))
                        yield {
                            "type": "final",
                            "response": final_text,
                            "metadata": node_output.get("metadata", {}),
                        }

        except Exception as exc:
            logger.error("orchestrator.stream_error", error=str(exc))
            yield {
                "type": "error",
                "error": str(exc),
            }

    # ── Convenience factory ─────────────────────────────────────

    @classmethod
    def from_settings(cls) -> Orchestrator:
        """Build an :class:`Orchestrator` using application settings."""
        from backend.config.settings import get_settings

        settings = get_settings()

        return cls(
            critic_enabled=getattr(settings, "critic_enabled", True),
            max_revisions=getattr(settings, "critic_max_revisions", 3),
            min_quality_score=getattr(settings, "min_quality_score", 0.75),
        )

