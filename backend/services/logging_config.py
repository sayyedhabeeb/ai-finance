"""
Production-grade structured logging configuration for AI Financial Brain.

Phases 11-13: Add structured logging for all critical operations.
"""

import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

import structlog


class JsonLogFormatter(logging.Formatter):
    """Small JSON formatter for standard-library logging records."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }

        for field in ("request_id", "user_id", "operation", "stage"):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value

        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        if record.stack_info:
            payload["stack_info"] = record.stack_info

        return json.dumps(payload, default=str, ensure_ascii=False)

# Configure structlog
def init_structured_logging(
    log_level: str = "INFO",
    log_file: str | None = None,
) -> None:
    """Initialize structured logging with JSON output."""
    
    # Ensure log directory exists
    if log_file:
        log_path = Path(log_file).parent
        log_path.mkdir(parents=True, exist_ok=True)
    
    # Configure structlog
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            structlog.processors.JSONRenderer(serializer=json.dumps),
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
    
    formatter = JsonLogFormatter()

    # Configure standard logging
    handlers: list[logging.Handler] = []
    
    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    console_handler.setFormatter(formatter)
    handlers.append(console_handler)
    
    # File handler
    if log_file:
        file_handler = logging.FileHandler(log_file, mode="a")
        file_handler.setLevel(getattr(logging, log_level.upper(), logging.INFO))
        file_handler.setFormatter(formatter)
        handlers.append(file_handler)
    
    # Configure root logger
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    for handler in handlers:
        root_logger.addHandler(handler)


# Logging context managers for structured logging
class LogContext:
    """Context manager for structured logging with automatic timing."""
    
    def __init__(self, name: str, **context: Any):
        self.name = name
        self.context = context
        self.logger = structlog.get_logger(__name__)
        self.start_time = None
    
    def __enter__(self):
        self.start_time = datetime.now(timezone.utc)
        self.logger.info(
            f"operation.start",
            operation=self.name,
            **self.context,
        )
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        duration_ms = (datetime.now(timezone.utc) - self.start_time).total_seconds() * 1000
        
        if exc_type:
            self.logger.error(
                f"operation.failed",
                operation=self.name,
                error=str(exc_val),
                error_type=exc_type.__name__,
                duration_ms=duration_ms,
                **self.context,
            )
        else:
            self.logger.info(
                f"operation.success",
                operation=self.name,
                duration_ms=duration_ms,
                **self.context,
            )


# Logging functions for key operations
class OperationLogger:
    """Centralized logging for all critical operations."""
    
    logger = structlog.get_logger(__name__)
    
    @classmethod
    def log_upload(
        cls,
        user_id: str,
        file_id: str,
        document_type: str,
        file_size_bytes: int,
        status: str,
        error: str | None = None,
    ) -> None:
        """Log file upload operation."""
        if status == "success":
            cls.logger.info(
                "upload.success",
                user_id=user_id,
                file_id=file_id,
                document_type=document_type,
                file_size_bytes=file_size_bytes,
            )
        else:
            cls.logger.error(
                "upload.failed",
                user_id=user_id,
                file_id=file_id,
                document_type=document_type,
                error=error,
            )
    
    @classmethod
    def log_ocr_extraction(
        cls,
        file_id: str,
        document_type: str,
        merchant: str | None = None,
        amount: float | None = None,
        category: str | None = None,
        status: str = "success",
        error: str | None = None,
    ) -> None:
        """Log OCR extraction operation."""
        if status == "success":
            cls.logger.info(
                "ocr.extraction_success",
                file_id=file_id,
                document_type=document_type,
                merchant=merchant,
                amount=amount,
                category=category,
            )
        else:
            cls.logger.error(
                "ocr.extraction_failed",
                file_id=file_id,
                document_type=document_type,
                error=error,
            )
    
    @classmethod
    def log_weaviate_indexing(
        cls,
        user_id: str,
        document_id: str,
        chunk_id: str,
        status: str = "success",
        error: str | None = None,
    ) -> None:
        """Log Weaviate indexing operation."""
        if status == "success":
            cls.logger.info(
                "weaviate.indexing_success",
                user_id=user_id,
                document_id=document_id,
                chunk_id=chunk_id,
            )
        else:
            cls.logger.error(
                "weaviate.indexing_failed",
                user_id=user_id,
                document_id=document_id,
                chunk_id=chunk_id,
                error=error,
            )
    
    @classmethod
    def log_retrieval(
        cls,
        user_id: str,
        query: str,
        result_count: int,
        duration_ms: float,
        filters: Dict[str, Any] | None = None,
    ) -> None:
        """Log document retrieval operation."""
        cls.logger.info(
            "retrieval.success",
            user_id=user_id,
            query=query[:100],
            result_count=result_count,
            duration_ms=duration_ms,
            filters=filters,
        )
    
    @classmethod
    def log_orchestration(
        cls,
        user_id: str,
        query: str,
        execution_mode: str,
        agents_used: list[str],
        confidence: float,
        duration_ms: float,
        status: str = "success",
        error: str | None = None,
    ) -> None:
        """Log orchestration/chat query operation."""
        if status == "success":
            cls.logger.info(
                "orchestration.success",
                user_id=user_id,
                query=query[:100],
                execution_mode=execution_mode,
                agents_used=agents_used,
                confidence=confidence,
                duration_ms=duration_ms,
            )
        else:
            cls.logger.error(
                "orchestration.failed",
                user_id=user_id,
                query=query[:100],
                execution_mode=execution_mode,
                error=error,
                duration_ms=duration_ms,
            )
    
    @classmethod
    def log_llm_request(
        cls,
        provider: str,
        model: str,
        prompt_length: int,
        status: str = "success",
        duration_ms: float = 0,
        error: str | None = None,
    ) -> None:
        """Log LLM provider request."""
        if status == "success":
            cls.logger.info(
                "llm.request_success",
                provider=provider,
                model=model,
                prompt_length=prompt_length,
                duration_ms=duration_ms,
            )
        else:
            cls.logger.error(
                "llm.request_failed",
                provider=provider,
                model=model,
                prompt_length=prompt_length,
                error=error,
                error_type=type(error).__name__ if error else None,
            )
    
    @classmethod
    def log_user_isolation_check(
        cls,
        user_id: str,
        operation: str,
        status: str = "passed",
        error: str | None = None,
    ) -> None:
        """Log user isolation security check."""
        if status == "passed":
            cls.logger.info(
                "security.user_isolation_passed",
                user_id=user_id,
                operation=operation,
            )
        else:
            cls.logger.error(
                "security.user_isolation_failed",
                user_id=user_id,
                operation=operation,
                error=error,
            )
    
    @classmethod
    def log_database_operation(
        cls,
        operation: str,
        table: str,
        user_id: str | None = None,
        rows_affected: int = 0,
        status: str = "success",
        error: str | None = None,
    ) -> None:
        """Log database operation."""
        if status == "success":
            cls.logger.info(
                f"database.{operation}_success",
                table=table,
                user_id=user_id,
                rows_affected=rows_affected,
            )
        else:
            cls.logger.error(
                f"database.{operation}_failed",
                table=table,
                user_id=user_id,
                error=error,
            )
    
    @classmethod
    def log_cache_operation(
        cls,
        operation: str,
        key: str,
        status: str = "success",
        error: str | None = None,
    ) -> None:
        """Log cache operation."""
        if status == "success":
            cls.logger.info(
                f"cache.{operation}_success",
                key=key,
            )
        else:
            cls.logger.error(
                f"cache.{operation}_failed",
                key=key,
                error=error,
            )


# Export
__all__ = [
    "init_structured_logging",
    "LogContext",
    "OperationLogger",
]