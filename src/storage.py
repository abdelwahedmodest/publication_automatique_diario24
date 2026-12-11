"""Persistance SQLite des articles traités et de la rotation des modèles."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.casefold()).strip()


class Storage:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS sources (
                    url TEXT PRIMARY KEY,
                    title_norm TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sources_title ON sources(title_norm);
                CREATE TABLE IF NOT EXISTS articles (
                    slug TEXT PRIMARY KEY,
                    title_norm TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    model TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_articles_title ON articles(title_norm);
                CREATE TABLE IF NOT EXISTS rotation_state (
                    strategy TEXT PRIMARY KEY,
                    next_index INTEGER NOT NULL
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        return connection

    def source_seen(self, url: str, title: str) -> bool:
        with closing(self._connect()) as connection:
            return connection.execute(
                "SELECT 1 FROM sources WHERE url = ? OR title_norm = ? LIMIT 1",
                (url, normalize_text(title)),
            ).fetchone() is not None

    def record_sources(self, sources: list[tuple[str, str]]) -> None:
        timestamp = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as connection:
            with connection:
                connection.executemany(
                    "INSERT OR IGNORE INTO sources(url, title_norm, first_seen_at) VALUES (?, ?, ?)",
                    [(url, normalize_text(title), timestamp) for url, title in sources],
                )

    def article_seen(self, title: str, slug: str) -> bool:
        with closing(self._connect()) as connection:
            return connection.execute(
                "SELECT 1 FROM articles WHERE title_norm = ? OR slug = ? LIMIT 1",
                (normalize_text(title), slug),
            ).fetchone() is not None

    def record_article(self, slug: str, title: str, status: str, model: str | None) -> None:
        with closing(self._connect()) as connection:
            with connection:
                connection.execute(
                    """
                    INSERT INTO articles(slug, title_norm, created_at, status, model)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        slug,
                        normalize_text(title),
                        datetime.now(timezone.utc).isoformat(),
                        status,
                        model,
                    ),
                )

    def next_model_index(self, strategy: str, model_count: int) -> int:
        """Alloue un index de départ atomiquement pour une exécution RR."""
        with closing(self._connect()) as connection:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT next_index FROM rotation_state WHERE strategy = ?", (strategy,)
                ).fetchone()
                index = (int(row["next_index"]) if row else 0) % model_count
                connection.execute(
                    """
                    INSERT INTO rotation_state(strategy, next_index) VALUES (?, ?)
                    ON CONFLICT(strategy) DO UPDATE SET next_index = excluded.next_index
                    """,
                    (strategy, (index + 1) % model_count),
                )
                return index
