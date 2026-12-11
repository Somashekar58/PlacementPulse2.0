"""Phase 0 verification tests: workspace structure, free-tier packages, and config."""

from __future__ import annotations

import importlib
from pathlib import Path

from src.app.config import BASE_DIR, load_settings


def test_required_directories_exist() -> None:
    expected = [
        BASE_DIR / "src" / "ingest",
        BASE_DIR / "src" / "app",
        BASE_DIR / "src" / "static",
        BASE_DIR / "data" / "processed",
        BASE_DIR / "data" / "chroma",
        BASE_DIR / "tests",
        BASE_DIR / "docs",
    ]
    for path in expected:
        assert path.is_dir(), f"Missing directory: {path}"


def test_env_and_gitignore_hygiene() -> None:
    gitignore = (BASE_DIR / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in gitignore
    assert ".venv/" in gitignore
    assert (BASE_DIR / ".env.example").is_file()


def test_free_tier_packages_importable_and_no_pytorch() -> None:
    for pkg in ("fastapi", "uvicorn", "openpyxl", "pandas", "fastembed", "chromadb", "groq", "dotenv", "pydantic"):
        importlib.import_module(pkg)

    for forbidden in ("torch", "sentence_transformers"):
        try:
            importlib.import_module(forbidden)
            raise AssertionError(f"Forbidden heavy package installed: {forbidden}")
        except ImportError:
            pass


def test_config_loads_free_tier_defaults() -> None:
    cfg = load_settings()
    assert cfg.embedding_model == "BAAI/bge-small-en-v1.5"
    assert cfg.groq_model == "openai/gpt-oss-20b"
    assert cfg.groq_fallback_model == "llama-3.1-8b-instant"
    assert isinstance(cfg.data_dir, Path)
