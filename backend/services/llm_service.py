import logging
import os
import time
from groq import Groq
from backend.config.settings import get_settings
from backend.observability.metrics import (
    LLM_LATENCY_SECONDS,
    LLM_PROVIDER_FAILURES_TOTAL,
    LLM_TOKENS_TOTAL,
)

logger = logging.getLogger(__name__)

def _get_groq_client() -> Groq:
    """Initialize and return a Groq client using app settings or environment."""
    settings = get_settings()
    api_key = settings.groq_api_key or os.getenv("GROQ_API_KEY")
    if not api_key:
        logger.error("GROQ_API_KEY is missing or not loaded from environment")
    
    return Groq(api_key=api_key)


def _fallback_response(user_query: str, reason: str) -> str:
    return (
        "AI provider (Groq) is temporarily unavailable, so I cannot generate a full model-based answer right now.\n\n"
        f"Reason: {reason}\n\n"
        f"Your query: {user_query}\n\n"
        "Please retry in a moment. Check your GROQ_API_KEY if this persists."
    )


def is_llm_unavailable_response(text: str) -> bool:
    lowered = (text or "").lower()
    markers = (
        "ai provider (groq) is temporarily unavailable",
        "failed to connect to groq",
        "groq api returned status",
        "groq response was empty",
    )
    return any(marker in lowered for marker in markers)


def generate_response(user_query: str, system_prompt: str = "You are a financial AI assistant.") -> str:
    """Generate a response using dynamic Groq client initialization with retry logic."""
    settings = get_settings()
    model = settings.groq_model or "llama-3.1-8b-instant"
    provider = "groq"
    overall_start = time.perf_counter()

    api_key = settings.groq_api_key or os.getenv("GROQ_API_KEY")
    if not api_key:
        logger.error("GROQ_API_KEY missing or not loaded during query")
        LLM_PROVIDER_FAILURES_TOTAL.labels(
            provider=provider,
            model=model,
            error_type="missing_api_key",
        ).inc()
        LLM_LATENCY_SECONDS.labels(provider=provider, model=model, status="failure").observe(
            time.perf_counter() - overall_start
        )
        return _fallback_response(user_query, "GROQ_API_KEY is not configured in environment.")

    max_retries = 2
    retry_delay = 1.0  # seconds
    
    for attempt in range(max_retries + 1):
        try:
            logger.debug(
                "llm_service.generate_response.attempt attempt=%s model=%s query_length=%s",
                attempt + 1,
                model,
                len(user_query),
            )
            
            # Dynamic initialization to ensure latest env var is used
            client = _get_groq_client()
            
            # Limit prompt based on context
            max_input_chars = 8000
            truncated_query = user_query[-max_input_chars:] if len(user_query) > max_input_chars else user_query
            truncated_system = system_prompt[-2000:] if len(system_prompt) > 2000 else system_prompt
            
            chat_completion = client.chat.completions.create(
                messages=[
                    {"role": "system", "content": truncated_system},
                    {"role": "user", "content": truncated_query},
                ],
                model=model,
                temperature=0.7,
                max_tokens=1024,
                timeout=30.0,  # 30 second timeout
            )

            # Defensive check for empty choices
            if not chat_completion.choices:
                logger.warning("llm_service.groq_response_empty_choices")
                LLM_PROVIDER_FAILURES_TOTAL.labels(
                    provider=provider,
                    model=model,
                    error_type="empty_choices",
                ).inc()
                LLM_LATENCY_SECONDS.labels(
                    provider=provider,
                    model=model,
                    status="failure",
                ).observe(time.perf_counter() - overall_start)
                return _fallback_response(user_query, "Groq returned no response choices.")
            
            content = chat_completion.choices[0].message.content
            if not content:
                logger.warning("llm_service.groq_content_empty")
                LLM_PROVIDER_FAILURES_TOTAL.labels(
                    provider=provider,
                    model=model,
                    error_type="empty_content",
                ).inc()
                LLM_LATENCY_SECONDS.labels(
                    provider=provider,
                    model=model,
                    status="failure",
                ).observe(time.perf_counter() - overall_start)
                return _fallback_response(user_query, "Groq response content was empty.")

            usage = getattr(chat_completion, "usage", None)
            if usage is not None:
                for token_type, attr in (
                    ("prompt", "prompt_tokens"),
                    ("completion", "completion_tokens"),
                    ("total", "total_tokens"),
                ):
                    value = getattr(usage, attr, None)
                    if value:
                        LLM_TOKENS_TOTAL.labels(
                            provider=provider,
                            model=model,
                            token_type=token_type,
                        ).inc(float(value))
            
            LLM_LATENCY_SECONDS.labels(
                provider=provider,
                model=model,
                status="success",
            ).observe(time.perf_counter() - overall_start)
            logger.debug(
                "llm_service.generate_response.success response_length=%s",
                len(content),
            )
            return str(content).strip()
            
        except Exception as exc:
            error_msg = str(exc)
            error_type = type(exc).__name__
            
            # Check for rate limit (429) - retry with backoff
            if "429" in error_msg or "rate_limit" in error_msg.lower():
                if attempt < max_retries:
                    wait_time = retry_delay * (2 ** attempt)
                    logger.warning(
                        "llm_service.rate_limit_hit attempt=%s retry_wait_seconds=%s",
                        attempt + 1,
                        wait_time,
                    )
                    time.sleep(wait_time)
                    continue
                else:
                    logger.error(
                        "llm_service.rate_limit_max_retries_exceeded total_attempts=%s",
                        max_retries + 1,
                    )
                    LLM_PROVIDER_FAILURES_TOTAL.labels(
                        provider=provider,
                        model=model,
                        error_type="rate_limit",
                    ).inc()
                    LLM_LATENCY_SECONDS.labels(
                        provider=provider,
                        model=model,
                        status="failure",
                    ).observe(time.perf_counter() - overall_start)
                    return _fallback_response(user_query, "Groq API rate limit exceeded after retries.")
            
            # Check for timeout
            elif "timeout" in error_msg.lower() or "timed out" in error_msg.lower():
                logger.error("llm_service.timeout attempt=%s error=%s", attempt + 1, error_msg)
                LLM_PROVIDER_FAILURES_TOTAL.labels(
                    provider=provider,
                    model=model,
                    error_type="timeout",
                ).inc()
                LLM_LATENCY_SECONDS.labels(
                    provider=provider,
                    model=model,
                    status="failure",
                ).observe(time.perf_counter() - overall_start)
                return _fallback_response(user_query, "Groq API request timed out.")
            
            # Other errors - log and fail
            else:
                logger.exception(
                    "llm_service.generate_response_failed attempt=%s error_type=%s error=%s",
                    attempt + 1,
                    error_type,
                    error_msg,
                )
                if attempt == max_retries:
                    LLM_PROVIDER_FAILURES_TOTAL.labels(
                        provider=provider,
                        model=model,
                        error_type=error_type,
                    ).inc()
                    LLM_LATENCY_SECONDS.labels(
                        provider=provider,
                        model=model,
                        status="failure",
                    ).observe(time.perf_counter() - overall_start)
                    return _fallback_response(user_query, f"Groq API error: {error_type}")
                else:
                    time.sleep(retry_delay)
                    continue

    LLM_PROVIDER_FAILURES_TOTAL.labels(
        provider=provider,
        model=model,
        error_type="retry_exhausted",
    ).inc()
    LLM_LATENCY_SECONDS.labels(provider=provider, model=model, status="failure").observe(
        time.perf_counter() - overall_start
    )
    return _fallback_response(user_query, "Failed to connect to Groq after retries.")
