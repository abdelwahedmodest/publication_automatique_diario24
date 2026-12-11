"""Carga y validación de la configuración local."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _positive_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} debe ser un entero.") from exc
    if value <= 0:
        raise ValueError(f"{name} debe ser mayor que cero.")
    return value


def _positive_float(name: str, default: float) -> float:
    raw = os.getenv(name, str(default))
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} debe ser un número.") from exc
    if value <= 0:
        raise ValueError(f"{name} debe ser mayor que cero.")
    return value


def _path_from_env(name: str, default: str) -> Path:
    path = Path(os.getenv(name, default))
    return path if path.is_absolute() else PROJECT_ROOT / path


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    gemini_free_models: tuple[str, ...]
    gemini_rotation_strategy: str
    gemini_max_attempts: int
    gemini_backoff_seconds: float
    gemini_backoff_max_seconds: float
    database_path: Path
    output_dir: Path
    log_dir: Path
    angles_path: Path
    feeds_path: Path
    feed_timeout_seconds: int
    feed_max_items_per_feed: int
    max_total_sources: int
    feed_timeout_explicit: bool
    feed_max_items_explicit: bool
    user_agent_explicit: bool
    article_lookback_hours: int
    article_min_words: int
    article_target_words: int
    user_agent: str

    def validate(self, *, require_api_key: bool) -> None:
        if require_api_key and not self.gemini_api_key:
            raise ValueError("GEMINI_API_KEY est nécessaire hors de --dry-run.")
        if self.gemini_rotation_strategy not in {"fallback_chain", "round_robin"}:
            raise ValueError(
                "GEMINI_ROTATION_STRATEGY doit être fallback_chain ou round_robin."
            )
        if not self.gemini_free_models:
            raise ValueError("GEMINI_FREE_MODELS doit contenir au moins un modèle.")
        if self.article_target_words < self.article_min_words:
            raise ValueError("ARTICLE_TARGET_WORDS doit être >= ARTICLE_MIN_WORDS.")
        for path in (self.angles_path, self.feeds_path):
            if not path.is_file():
                raise FileNotFoundError(f"Fichier de configuration absent : {path}")


def load_settings(*, require_api_key: bool = True) -> Settings:
    """Charge le .env du projet, indépendamment du répertoire de lancement."""
    load_dotenv(PROJECT_ROOT / ".env")
    models = tuple(
        model.strip()
        for model in os.getenv(
            "GEMINI_FREE_MODELS",
            "gemini-2.5-flash,gemini-2.5-flash-lite,gemini-2.0-flash",
        ).split(",")
        if model.strip()
    )
    settings = Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_free_models=models,
        gemini_rotation_strategy=os.getenv(
            "GEMINI_ROTATION_STRATEGY", "fallback_chain"
        ).strip().lower(),
        gemini_max_attempts=_positive_int("GEMINI_MAX_ATTEMPTS", 5),
        gemini_backoff_seconds=_positive_float("GEMINI_BACKOFF_SECONDS", 1.0),
        gemini_backoff_max_seconds=_positive_float("GEMINI_BACKOFF_MAX_SECONDS", 8.0),
        database_path=_path_from_env("DATABASE_PATH", "data/diario24.sqlite3"),
        output_dir=_path_from_env("OUTPUT_DIR", "outputs/drafts"),
        log_dir=_path_from_env("LOG_DIR", "logs"),
        angles_path=_path_from_env("ANGLES_PATH", "config/angles.json"),
        feeds_path=_path_from_env("FEEDS_PATH", "config/feeds.yaml"),
        feed_timeout_seconds=_positive_int("FEED_TIMEOUT_SECONDS", 12),
        feed_max_items_per_feed=_positive_int("FEED_MAX_ITEMS_PER_FEED", 4),
        max_total_sources=_positive_int("MAX_TOTAL_SOURCES", 10),
        feed_timeout_explicit="FEED_TIMEOUT_SECONDS" in os.environ,
        feed_max_items_explicit="FEED_MAX_ITEMS_PER_FEED" in os.environ,
        user_agent_explicit="USER_AGENT" in os.environ,
        article_lookback_hours=_positive_int("ARTICLE_LOOKBACK_HOURS", 48),
        article_min_words=_positive_int("ARTICLE_MIN_WORDS", 350),
        article_target_words=_positive_int("ARTICLE_TARGET_WORDS", 600),
        user_agent=os.getenv(
            "USER_AGENT",
            "DiarioDigital24Bot/1.0 (+https://www.diariodigital24.online/)",
        ).strip(),
    )
    settings.validate(require_api_key=require_api_key)
    return settings
