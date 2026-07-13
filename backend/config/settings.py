import logging
import os
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from dotenv import dotenv_values, load_dotenv

# Keep explicit module constants for existing imports.
PATCHTST_MODEL_PATH: str = "models/patchtst"
_DEFAULT_DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/ai_financial_brain"
_DEFAULT_WEAVIATE_URL = "http://localhost:8080"
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_ENV_FILE = _PROJECT_ROOT / ".env"


def _load_env_file() -> None:
    if not _ENV_FILE.exists():
        return
    values = dotenv_values(_ENV_FILE)
    for key, value in values.items():
        if value is None:
            continue
        current = os.getenv(key)
        if current is None or current == "":
            os.environ[key] = value
    load_dotenv(_ENV_FILE, override=False)


_load_env_file()

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        extra="allow",
        case_sensitive=False,
        populate_by_name=True,
    )

    app_name: str = Field(
        default="AI Financial Brain",
        validation_alias=AliasChoices("APP_NAME", "app_name"),
    )
    app_version: str = Field(
        default="1.0.0",
        validation_alias=AliasChoices("APP_VERSION", "app_version"),
    )
    debug: bool = Field(
        default=False,
        validation_alias=AliasChoices("DEBUG", "debug", "APP_ENV"),
    )
    app_env: str = Field(
        default="production",
        validation_alias=AliasChoices("APP_ENV", "ENVIRONMENT", "app_env"),
    )
    log_level: str = Field(
        default="INFO",
        validation_alias=AliasChoices("LOG_LEVEL", "log_level"),
    )

    api_host: str = Field(
        default="0.0.0.0",
        validation_alias=AliasChoices("API_HOST", "api_host"),
    )
    api_port: int = Field(
        default=8000,
        validation_alias=AliasChoices("API_PORT", "BACKEND_PORT", "api_port"),
    )
    api_workers: int = Field(
        default=4,
        validation_alias=AliasChoices("API_WORKERS", "api_workers"),
    )

    cors_origins: str = Field(
        default="http://localhost:3000,http://localhost:3001,http://localhost:5173",
        validation_alias=AliasChoices("CORS_ORIGINS", "cors_origins"),
    )

    allowed_hosts: str = Field(
        default="localhost,127.0.0.1",
        validation_alias=AliasChoices("ALLOWED_HOSTS", "allowed_hosts"),
        description="Comma-separated hostnames this API will accept requests for. "
        "Use '*' only in local development — never in production.",
    )

    database_url: str = Field(
        default=_DEFAULT_DATABASE_URL,
        validation_alias=AliasChoices("DATABASE_URL", "database_url"),
    )
    redis_host: str = Field(
        default="localhost",
        validation_alias=AliasChoices("REDIS_HOST", "redis_host"),
    )
    redis_port: int = Field(
        default=6379,
        validation_alias=AliasChoices("REDIS_PORT", "redis_port"),
    )
    redis_password: str | None = Field(
        default=None,
        validation_alias=AliasChoices("REDIS_PASSWORD", "redis_password"),
    )
    redis_url: str = Field(
        default="",
        validation_alias=AliasChoices("REDIS_URL", "redis_url"),
    )
    weaviate_url: str = Field(
        default=_DEFAULT_WEAVIATE_URL,
        validation_alias=AliasChoices("WEAVIATE_URL", "weaviate_url"),
    )
    newsapi_key: str = Field(
        default="",
        validation_alias=AliasChoices("NEWSAPI_KEY", "newsapi_key"),
    )
    polygon_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("POLYGON_API_KEY", "polygon_api_key"),
    )
    gnews_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("GNEWS_API_KEY", "gnews_api_key"),
    )
    timescaledb_url: str = Field(
        default="",
        validation_alias=AliasChoices("TIMESCALEDB_URL", "timescaledb_url"),
    )
    rag_top_k: int = Field(
        default=5,
        validation_alias=AliasChoices("RAG_TOP_K", "rag_top_k"),
    )
    rag_default_days: int = Field(
        default=7,
        validation_alias=AliasChoices("RAG_DEFAULT_DAYS", "rag_default_days"),
    )
    rag_cache_ttl: int = Field(
        default=120,
        validation_alias=AliasChoices("RAG_CACHE_TTL", "rag_cache_ttl"),
    )
    market_ingest_interval_min: int = Field(
        default=15,
        validation_alias=AliasChoices("MARKET_INGEST_INTERVAL_MIN", "market_ingest_interval_min"),
    )
    news_ingest_interval_min: int = Field(
        default=60,
        validation_alias=AliasChoices("NEWS_INGEST_INTERVAL_MIN", "news_ingest_interval_min"),
    )
    data_retention_days: int = Field(
        default=30,
        validation_alias=AliasChoices("DATA_RETENTION_DAYS", "data_retention_days"),
    )

    llm_provider: str = Field(
        default="groq",
        validation_alias=AliasChoices("LLM_PROVIDER", "llm_provider"),
    )
    groq_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GROQ_API_KEY", "groq_api_key"),
    )
    groq_model: str = Field(
        default="llama-3.1-8b-instant",
        validation_alias=AliasChoices("GROQ_MODEL", "groq_model"),
    )
    openai_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENAI_API_KEY", "openai_api_key"),
    )
    openai_model: str = Field(
        default="gpt-4o-mini",
        validation_alias=AliasChoices("OPENAI_MODEL", "openai_model"),
    )

    jwt_secret_key: str = Field(
        default="CHANGE_ME_IN_PRODUCTION_USE_ENV_VAR",
        validation_alias=AliasChoices("JWT_SECRET_KEY", "jwt_secret_key"),
    )
    jwt_algorithm: str = Field(
        default="HS256",
        validation_alias=AliasChoices("JWT_ALGORITHM", "jwt_algorithm"),
    )

    critic_enabled: bool = Field(
        # Disabled: Groq free-tier 429 fix (re-enable after upgrade to Dev/Pro tier)
        # default=True,
        default=False,
        validation_alias=AliasChoices("CRITIC_ENABLED", "critic_enabled"),
    )
    critic_max_revisions: int = Field(
        default=1,
        validation_alias=AliasChoices("CRITIC_MAX_REVISIONS", "critic_max_revisions"),
    )
    min_quality_score: float = Field(
        default=0.75,
        validation_alias=AliasChoices("MIN_QUALITY_SCORE", "min_quality_score"),
    )
    drift_psi_threshold: float = Field(
        default=0.1,
        validation_alias=AliasChoices("DRIFT_PSI_THRESHOLD", "drift_psi_threshold"),
    )
    drift_ks_p_threshold: float = Field(
        default=0.05,
        validation_alias=AliasChoices("DRIFT_KS_P_THRESHOLD", "drift_ks_p_threshold"),
    )
    drift_monitor_interval_seconds: int = Field(
        default=3600,
        validation_alias=AliasChoices(
            "DRIFT_MONITOR_INTERVAL_SECONDS",
            "drift_monitor_interval_seconds",
        ),
    )

    patchtst_model_path: str = Field(
        default=PATCHTST_MODEL_PATH,
        validation_alias=AliasChoices("PATCHTST_MODEL_PATH", "patchtst_model_path"),
    )

    @field_validator("debug", mode="before")
    @classmethod
    def _coerce_debug(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"release", "prod", "production"}:
                return False
            return normalized in {"1", "true", "yes", "on", "debug", "development"}
        return bool(value)

    @model_validator(mode="after")
    def _normalize_urls(self) -> "Settings":
        if not self.redis_url:
            if self.redis_password:
                self.redis_url = f"redis://:{self.redis_password}@{self.redis_host}:{self.redis_port}/0"
            else:
                self.redis_url = f"redis://{self.redis_host}:{self.redis_port}/0"

        if not self.weaviate_url:
            self.weaviate_url = _DEFAULT_WEAVIATE_URL

        if not self.timescaledb_url:
            self.timescaledb_url = self.database_url

        self.rag_top_k = max(1, int(self.rag_top_k))
        self.rag_default_days = max(1, int(self.rag_default_days))
        self.rag_cache_ttl = max(1, int(self.rag_cache_ttl))
        self.market_ingest_interval_min = max(1, int(self.market_ingest_interval_min))
        self.news_ingest_interval_min = max(1, int(self.news_ingest_interval_min))
        self.data_retention_days = max(1, int(self.data_retention_days))
        self.drift_monitor_interval_seconds = max(60, int(self.drift_monitor_interval_seconds))

        return self

    @property
    def DATABASE_URL(self) -> str:
        return self.database_url

    @property
    def REDIS_HOST(self) -> str:
        return self.redis_host

    @property
    def REDIS_PORT(self) -> int:
        return self.redis_port

    @property
    def REDIS_PASSWORD(self) -> str | None:
        return self.redis_password

    @property
    def WEAVIATE_URL(self) -> str:
        return self.weaviate_url

    @property
    def NEWSAPI_KEY(self) -> str:
        return self.newsapi_key

    @property
    def POLYGON_API_KEY(self) -> str:
        return self.polygon_api_key

    @property
    def GNEWS_API_KEY(self) -> str:
        return self.gnews_api_key

    @property
    def TIMESCALEDB_URL(self) -> str:
        return self.timescaledb_url

    @property
    def RAG_TOP_K(self) -> int:
        return self.rag_top_k

    @property
    def RAG_DEFAULT_DAYS(self) -> int:
        return self.rag_default_days

    @property
    def RAG_CACHE_TTL(self) -> int:
        return self.rag_cache_ttl

    @property
    def MARKET_INGEST_INTERVAL_MIN(self) -> int:
        return self.market_ingest_interval_min

    @property
    def NEWS_INGEST_INTERVAL_MIN(self) -> int:
        return self.news_ingest_interval_min

    @property
    def DATA_RETENTION_DAYS(self) -> int:
        return self.data_retention_days


@lru_cache()
def get_settings() -> Settings:
    settings = Settings()
    if not settings.database_url or settings.database_url == _DEFAULT_DATABASE_URL:
        logger.warning("DATABASE_URL is missing or defaulted; database connection may be non-production.")
    if not settings.cors_origins:
        logger.warning("CORS_ORIGINS is not set; using local development defaults.")
    if not settings.polygon_api_key:
        logger.warning("POLYGON_API_KEY is not set; live Polygon market data and news will be skipped.")
    if not settings.polygon_api_key and not settings.gnews_api_key:
        logger.warning("No market news API key is set; Polygon/GNews news ingestion will be skipped.")
    return settings


_runtime_settings = get_settings()

WEAVIATE_URL = _runtime_settings.weaviate_url
NEWSAPI_KEY = _runtime_settings.newsapi_key
POLYGON_API_KEY = _runtime_settings.polygon_api_key
GNEWS_API_KEY = _runtime_settings.gnews_api_key
TIMESCALEDB_URL = _runtime_settings.timescaledb_url
RAG_TOP_K = _runtime_settings.rag_top_k
RAG_DEFAULT_DAYS = _runtime_settings.rag_default_days
RAG_CACHE_TTL = _runtime_settings.rag_cache_ttl
MARKET_INGEST_INTERVAL_MIN = _runtime_settings.market_ingest_interval_min
NEWS_INGEST_INTERVAL_MIN = _runtime_settings.news_ingest_interval_min
DATA_RETENTION_DAYS = _runtime_settings.data_retention_days
