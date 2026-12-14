"""Résolution et vérification de l'URL publique d'un article créé."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests

from .blog_publisher import PublishResult


@dataclass(frozen=True)
class URLResult:
    published_url: str
    status: str
    status_code: int | None
    verified: bool


class URLFetcher:
    def __init__(self, *, session: requests.Session | None = None) -> None:
        self.session = session or requests.Session()

    def resolve(self, result: PublishResult | dict[str, Any]) -> URLResult:
        if isinstance(result, PublishResult):
            status = result.status.casefold()
            url = result.published_url
            payload = result.response
        else:
            status = str(result.get("status", "")).casefold()
            url = result.get("published_url") or result.get("url") or result.get("link")
            payload = result.get("response") or result
        url = url or payload.get("url") or payload.get("link")
        if status in {"draft", "simulated"}:
            return URLResult("", "pending_draft", None, False)
        if not url:
            return URLResult("", "unavailable", None, False)

        response = self.session.head(url, allow_redirects=True, timeout=15)
        if response.status_code != 200:
            response = self.session.get(url, allow_redirects=True, timeout=20)
        return URLResult(
            published_url=url,
            status="published" if response.status_code == 200 else "unavailable",
            status_code=response.status_code,
            verified=response.status_code == 200,
        )
