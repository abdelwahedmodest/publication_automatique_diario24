"""Recherche d'images Unsplash et conservation des informations d'attribution."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

import requests


@dataclass(frozen=True)
class ImageAsset:
    image_url: str
    local_path: Path | None
    photographer_name: str
    photographer_url: str
    unsplash_url: str
    download_location: str


class UnsplashClient:
    API_URL = "https://api.unsplash.com/search/photos"

    def __init__(
        self,
        access_key: str,
        output_dir: Path,
        *,
        session: requests.Session | None = None,
    ) -> None:
        self.access_key = access_key.strip()
        self.output_dir = output_dir
        self.session = session or requests.Session()

    def search_and_download(
        self, query: str, *, dry_run: bool = False
    ) -> ImageAsset | None:
        if dry_run or not self.access_key:
            return None

        search_query = query.strip() or "España"
        photo = self._search(search_query)
        if photo is None and search_query.casefold() != "españa":
            photo = self._search("España")
        if photo is None:
            return None

        user = photo.get("user") or {}
        urls = photo.get("urls") or {}
        links = photo.get("links") or {}
        image_url = urls.get("regular") or urls.get("full")
        download_location = links.get("download_location")
        if not image_url or not download_location:
            raise RuntimeError("La réponse Unsplash ne contient pas les URLs requises.")

        attribution = f"{user.get('links', {}).get('html', '')}?utm_source=diario24&utm_medium=referral"
        unsplash_url = (
            f"{photo.get('links', {}).get('html', 'https://unsplash.com')}"
            "?utm_source=diario24&utm_medium=referral"
        )
        self._get(download_location)
        response = self._get(image_url, authenticated=False)

        identifier = re.sub(r"[^a-zA-Z0-9_-]", "", str(photo.get("id", "unsplash")))
        extension = Path(urlparse(image_url).path).suffix or ".jpg"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        local_path = self.output_dir / f"{identifier or 'unsplash'}{extension}"
        local_path.write_bytes(response.content)
        return ImageAsset(
            image_url=image_url,
            local_path=local_path,
            photographer_name=str(user.get("name") or "Unsplash"),
            photographer_url=attribution,
            unsplash_url=unsplash_url,
            download_location=download_location,
        )

    def _search(self, query: str) -> dict[str, Any] | None:
        response = self.session.get(
            self.API_URL,
            params={"query": query, "per_page": 1, "content_filter": "high"},
            headers={"Authorization": f"Client-ID {self.access_key}"},
            timeout=20,
        )
        response.raise_for_status()
        results = response.json().get("results", [])
        return results[0] if results else None

    def _get(
        self, url: str, *, authenticated: bool = True
    ) -> requests.Response:
        headers = (
            {"Authorization": f"Client-ID {self.access_key}"}
            if authenticated
            else {}
        )
        response = self.session.get(url, headers=headers, timeout=30)
        response.raise_for_status()
        return response
