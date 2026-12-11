"""Collecte RSS, extraction des contenus et dédoublonnage des sources."""

from __future__ import annotations

import html
import calendar
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import requests
import trafilatura
import yaml

from .angle_router import EditorialAngle
from .storage import Storage


@dataclass(frozen=True)
class NewsSource:
    title: str
    url: str
    text: str
    published_at: str | None
    feed_name: str
    category: str


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    query = [(key, value) for key, value in parse_qsl(parts.query) if not key.lower().startswith("utm_")]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), urlencode(query), ""))


def _clean_summary(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


class NewsFetcher:
    def __init__(
        self,
        feeds_path: Path,
        storage: Storage,
        *,
        timeout_seconds: int,
        max_items_per_feed: int,
        max_total_sources: int,
        lookback_hours: int,
        user_agent: str,
        timeout_explicit: bool = False,
        max_items_explicit: bool = False,
        user_agent_explicit: bool = False,
    ) -> None:
        self.feeds_path = feeds_path
        self.storage = storage
        self.timeout_seconds = timeout_seconds
        self.max_items_per_feed = max_items_per_feed
        self.max_total_sources = max_total_sources
        self.lookback_hours = lookback_hours
        self.user_agent = user_agent
        self.timeout_explicit = timeout_explicit
        self.max_items_explicit = max_items_explicit
        self.user_agent_explicit = user_agent_explicit

    def fetch(self, angle: EditorialAngle) -> list[NewsSource]:
        try:
            config = yaml.safe_load(self.feeds_path.read_text(encoding="utf-8"))
            categories = config["feeds"]
        except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
            raise ValueError(f"Configuration RSS invalide : {self.feeds_path}") from exc

        day_categories = {
            "monday": {"politica"},
            "tuesday": {"economia"},
            "wednesday": {"sociedad"},
            "thursday": {"tecnologia"},
            "friday": {"cultura"},
            "saturday": set(categories),
            "sunday": {"politica", "sociedad", "cultura"},
        }
        defaults = config.get("defaults", {})
        feed_entries = [
            (category, feed)
            for category, feeds in categories.items()
            for feed in feeds
            if feed.get("enabled", True) and category in day_categories[angle.day]
        ]
        feed_entries.sort(key=lambda item: int(item[1].get("priority", 99)))

        collected: list[NewsSource] = []
        seen_urls: set[str] = set()
        seen_titles: set[str] = set()
        logger = logging.getLogger(__name__)
        for category, feed in feed_entries:
            timeout = (
                self.timeout_seconds
                if self.timeout_explicit
                else int(feed.get("timeout_seconds", defaults.get("timeout_seconds", self.timeout_seconds)))
            )
            agent = (
                self.user_agent
                if self.user_agent_explicit
                else feed.get("user_agent", defaults.get("user_agent", self.user_agent))
            )
            try:
                response = requests.get(
                    feed["url"],
                    timeout=timeout,
                    headers={"User-Agent": agent},
                )
                response.raise_for_status()
            except (requests.RequestException, KeyError) as exc:
                logger.warning("Flux inaccessible (%s): %s", feed.get("name", "inconnu"), exc)
                continue
            parsed = feedparser.parse(response.content)
            if parsed.bozo and not parsed.entries:
                logger.warning("Flux RSS mal formé: %s", feed.get("name", feed["url"]))
                continue
            item_limit = (
                self.max_items_per_feed
                if self.max_items_explicit
                else int(
                    feed.get(
                        "max_items_per_feed",
                        defaults.get("max_items_per_feed", self.max_items_per_feed),
                    )
                )
            )
            for entry in parsed.entries[:item_limit]:
                if len(collected) >= self.max_total_sources:
                    return collected
                link = entry.get("link", "").strip()
                title = _clean_summary(entry.get("title", ""))
                if not link or not title or urlsplit(link).scheme not in {"http", "https"}:
                    continue
                normalized = normalize_url(link)
                title_key = title.casefold()
                if normalized in seen_urls or title_key in seen_titles:
                    continue
                published = self._published_at(entry)
                if published and published < datetime.now(timezone.utc) - timedelta(
                    hours=self.lookback_hours
                ):
                    continue
                if self.storage.source_seen(normalized, title):
                    continue
                body = self._extract(link, timeout=timeout, user_agent=agent)
                if len(body.split()) < 50:
                    body = _clean_summary(entry.get("summary", "")) or body
                if len(body.split()) < 20:
                    continue
                collected.append(
                    NewsSource(
                        title=title,
                        url=normalized,
                        text=body[:6000],
                        published_at=published.isoformat() if published else None,
                        feed_name=feed.get("name", feed["url"]),
                        category=category,
                    )
                )
                seen_urls.add(normalized)
                seen_titles.add(title_key)
        return collected

    def _extract(self, url: str, *, timeout: int, user_agent: str) -> str:
        try:
            response = requests.get(
                url,
                timeout=timeout,
                headers={"User-Agent": user_agent},
            )
            response.raise_for_status()
        except requests.RequestException:
            return ""
        text = trafilatura.extract(
            response.text,
            url=url,
            include_comments=False,
            include_tables=False,
            favor_precision=True,
        )
        return re.sub(r"\s+", " ", text or "").strip()

    @staticmethod
    def _published_at(entry: dict) -> datetime | None:
        parsed_date = entry.get("published_parsed") or entry.get("updated_parsed")
        if not parsed_date:
            return None
        try:
            return datetime.fromtimestamp(calendar.timegm(parsed_date), timezone.utc)
        except (OverflowError, OSError, TypeError, ValueError):
            return None
