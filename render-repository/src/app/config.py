"""Application configuration loaded from .env and environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")


def _resolve_path(raw: str, default: Path) -> Path:
    """Resolve relative paths against the project root."""
    if not raw:
        return default
    p = Path(raw)
    return p if p.is_absolute() else BASE_DIR / p


@dataclass(frozen=True)
class Settings:
    """Runtime settings for PlacementPulse (free-tier models only)."""

    base_dir: Path
    data_dir: Path
    processed_dir: Path
    chroma_dir: Path
    static_dir: Path
    model_cache_dir: Path
    embedding_model: str
    chroma_collection: str
    retrieval_top_k: int
    retrieval_min_similarity: float
    groq_api_key: str
    groq_model: str
    groq_fallback_model: str
    groq_temperature: float = 0.2
    groq_max_tokens: int = 500
    groq_timeout_seconds: int = 15
    gemini_api_key: str = ""
    fallback_api_base: str = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    fallback_model: str = "gemini-2.0-flash"
    upstash_url: str = ""
    upstash_token: str = ""
    admin_password: str = ""
    allowed_origins: tuple[str, ...] = ()
    api_base_url: str = ""
    app_env: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000
    session_timeout_seconds: int = 1800

    @property
    def is_groq_configured(self) -> bool:
        """Return True when a non-empty Groq API key is present."""
        return bool(self.groq_api_key and self.groq_api_key.strip())

    def validate_groq_key(self) -> str:
        """Return the Groq API key or raise a clear error if missing."""
        if not self.is_groq_configured:
            raise ValueError(
                "GROQ_API_KEY is not set. Add your free-tier Groq key to .env."
            )
        return self.groq_api_key.strip()


def load_settings() -> Settings:
    """Load Settings from environment variables / .env file."""
    return Settings(
        base_dir=BASE_DIR,
        data_dir=BASE_DIR / "data",
        processed_dir=_resolve_path(
            os.getenv("PROCESSED_DIR", ""), BASE_DIR / "data" / "processed"
        ),
        chroma_dir=_resolve_path(
            os.getenv("CHROMA_DIR", ""), BASE_DIR / "data" / "chroma"
        ),
        static_dir=BASE_DIR / "src" / "static",
        model_cache_dir=_resolve_path(
            os.getenv("MODEL_CACHE_DIR", ""), BASE_DIR / ".model_cache"
        ),
        embedding_model=os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5"),
        chroma_collection=os.getenv("CHROMA_COLLECTION", "placement_pulse_facts"),
        retrieval_top_k=int(os.getenv("RETRIEVAL_TOP_K", "5")),
        retrieval_min_similarity=float(os.getenv("RETRIEVAL_MIN_SIMILARITY", "0.40")),
        groq_api_key=os.getenv("GROQ_API_KEY", ""),
        groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
        groq_fallback_model=os.getenv(
            "GROQ_FALLBACK_MODEL", "llama-3.1-8b-instant"
        ),
        groq_temperature=float(os.getenv("GROQ_TEMPERATURE", "0.2")),
        groq_max_tokens=int(os.getenv("GROQ_MAX_TOKENS", "500")),
        groq_timeout_seconds=int(os.getenv("GROQ_TIMEOUT_SECONDS", "15")),
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        fallback_api_base=os.getenv("FALLBACK_API_BASE", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"),
        fallback_model=os.getenv("FALLBACK_MODEL", "gemini-2.0-flash"),
        upstash_url=os.getenv("UPSTASH_REDIS_REST_URL", ""),
        upstash_token=os.getenv("UPSTASH_REDIS_REST_TOKEN", ""),
        admin_password=os.getenv("ADMIN_PASSWORD", ""),
        allowed_origins=tuple(
            origin.strip().rstrip("/")
            for origin in os.getenv("ALLOWED_ORIGINS", "").split(",")
            if origin.strip()
        ),
        api_base_url=os.getenv("API_BASE_URL", "").strip().rstrip("/"),
        app_env=os.getenv("APP_ENV", "development"),
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        session_timeout_seconds=int(os.getenv("SESSION_TIMEOUT_SECONDS", "1800")),
    )


settings = load_settings()
