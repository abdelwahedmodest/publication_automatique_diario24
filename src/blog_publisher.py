"""Publication d'articles via Blogger, WordPress ou un connecteur local simulé."""

from __future__ import annotations

from dataclasses import dataclass
import html
import logging
import mimetypes
from typing import Any

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
import requests

from .config import Settings
from .synthesizer import Article
from .unsplash_client import ImageAsset


BLOGGER_SCOPE = "https://www.googleapis.com/auth/blogger"


@dataclass(frozen=True)
class PublishResult:
    post_id: str | int
    status: str
    response: dict[str, Any]
    published_url: str | None = None


def article_html(article: Article, image: ImageAsset | None) -> str:
    parts = [
        f"<h1>{html.escape(article.title)}</h1>",
        f'<p class="article-summary">{html.escape(article.meta_description)}</p>',
    ]
    if image:
        parts.extend(
            [
                f'<figure><img src="{html.escape(image.image_url, quote=True)}" '
                f'alt="{html.escape(article.title, quote=True)}">',
                f'<figcaption>Foto: <a href="{html.escape(image.photographer_url, quote=True)}">'
                f"{html.escape(image.photographer_name)}</a> / "
                f'<a href="{html.escape(image.unsplash_url, quote=True)}">Unsplash</a></figcaption></figure>',
            ]
        )
    parts.append(f'<p class="entradilla">{html.escape(article.chapo)}</p>')
    for section in article.sections:
        parts.append(f"<h2>{html.escape(section.heading)}</h2>")
        parts.extend(f"<p>{html.escape(text)}</p>" for text in section.paragraphs)
    parts.append("<h2>En resumen</h2><ul>")
    parts.extend(f"<li>{html.escape(point)}</li>" for point in article.en_bref)
    parts.append("</ul>")
    parts.append(
        "<p class=\"article-tags\">Etiquetas: "
        + ", ".join(html.escape(tag) for tag in article.tags)
        + "</p>"
    )
    return "\n".join(parts)


class BlogPublisher:
    def __init__(
        self, settings: Settings, *, session: requests.Session | None = None
    ) -> None:
        self.settings = settings
        self.session = session or requests.Session()

    def publish(
        self,
        article: Article,
        image: ImageAsset | None,
        *,
        dry_run: bool = False,
    ) -> PublishResult:
        if dry_run:
            return PublishResult(
                post_id="dry-run",
                status="simulated",
                response={"simulated": True, "platform": self.settings.blog_platform},
            )
        if self.settings.blog_platform == "local_stub":
            return PublishResult(
                post_id=f"local-{article.slug}",
                status="simulated",
                response={"simulated": True, "platform": "local_stub"},
            )
        if self.settings.blog_platform == "blogger":
            return self._publish_blogger(article, image)
        if self.settings.blog_platform == "wordpress":
            return self._publish_wordpress(article, image)
        raise ValueError(f"Plateforme CMS inconnue : {self.settings.blog_platform}")

    def _publish_blogger(
        self, article: Article, image: ImageAsset | None
    ) -> PublishResult:
        if not self.settings.blogger_blog_id:
            raise ValueError("BLOGGER_BLOG_ID est requis pour Blogger.")

        access_token = self._blogger_access_token()
        url = (
            "https://www.googleapis.com/blogger/v3/blogs/"
            f"{self.settings.blogger_blog_id}/posts/"
        )
        response = self.session.post(
            url,
            params={"isDraft": self.settings.blog_post_status == "draft"},
            headers={"Authorization": f"Bearer {access_token}"},
            json={
                "kind": "blogger#post",
                "title": article.title,
                "content": article_html(article, image),
                "labels": article.tags,
            },
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        return PublishResult(
            post_id=payload["id"],
            status="draft" if self.settings.blog_post_status == "draft" else "publish",
            response=payload,
            published_url=payload.get("url"),
        )

    def _blogger_access_token(self) -> str:
        if self.settings.blogger_refresh_token:
            if (
                not self.settings.blogger_client_id
                or not self.settings.blogger_client_secret
            ):
                message = (
                    "BLOGGER_REFRESH_TOKEN nécessite BLOGGER_CLIENT_ID et "
                    "BLOGGER_CLIENT_SECRET."
                )
                logging.getLogger(__name__).error(message)
                raise ValueError(message)

            credentials = Credentials(
                token=self.settings.blogger_access_token or None,
                refresh_token=self.settings.blogger_refresh_token,
                token_uri="https://oauth2.googleapis.com/token",
                client_id=self.settings.blogger_client_id,
                client_secret=self.settings.blogger_client_secret,
                scopes=[BLOGGER_SCOPE],
            )
            try:
                credentials.refresh(Request())
            except (GoogleAuthError, requests.RequestException, ValueError) as exc:
                message = (
                    "Échec du rafraîchissement OAuth Blogger. Vérifiez le client "
                    "OAuth, le refresh token et le scope Blogger."
                )
                logging.getLogger(__name__).error(
                    "%s (%s)", message, type(exc).__name__
                )
                raise RuntimeError(message) from exc

            if not credentials.token:
                message = "OAuth Blogger n'a renvoyé aucun jeton d'accès."
                logging.getLogger(__name__).error(message)
                raise RuntimeError(message)
            return credentials.token

        if self.settings.blogger_access_token:
            return self.settings.blogger_access_token
        message = (
            "Configurez BLOGGER_REFRESH_TOKEN avec BLOGGER_CLIENT_ID et "
            "BLOGGER_CLIENT_SECRET, ou fournissez BLOGGER_ACCESS_TOKEN."
        )
        logging.getLogger(__name__).error(message)
        raise ValueError(message)

    def _publish_wordpress(
        self, article: Article, image: ImageAsset | None
    ) -> PublishResult:
        if not all(
            (
                self.settings.wordpress_url,
                self.settings.wordpress_user,
                self.settings.wordpress_app_password,
            )
        ):
            raise ValueError(
                "WORDPRESS_URL, WORDPRESS_USER et WORDPRESS_APP_PASSWORD sont requis."
            )
        base_url = self.settings.wordpress_url
        auth = (self.settings.wordpress_user, self.settings.wordpress_app_password)
        featured_media = None
        if image and image.local_path:
            media_response = self.session.post(
                f"{base_url}/wp-json/wp/v2/media",
                auth=auth,
                headers={
                    "Content-Disposition": f'attachment; filename="{image.local_path.name}"',
                    "Content-Type": mimetypes.guess_type(image.local_path.name)[0]
                    or "application/octet-stream",
                },
                data=image.local_path.read_bytes(),
                timeout=45,
            )
            media_response.raise_for_status()
            featured_media = media_response.json()["id"]

        payload: dict[str, Any] = {
            "title": article.title,
            "slug": article.slug,
            "content": article_html(article, image),
            "excerpt": article.meta_description,
            "status": self.settings.blog_post_status,
            "meta": {"_yoast_wpseo_metadesc": article.meta_description},
            "tags": self._wordpress_tag_ids(article.tags, base_url, auth),
        }
        if featured_media is not None:
            payload["featured_media"] = featured_media
        response = self.session.post(
            f"{base_url}/wp-json/wp/v2/posts",
            auth=auth,
            json=payload,
            timeout=30,
        )
        response.raise_for_status()
        result = response.json()
        return PublishResult(
            post_id=result["id"],
            status=str(result.get("status", self.settings.blog_post_status)),
            response=result,
            published_url=result.get("link"),
        )

    def _wordpress_tag_ids(
        self,
        tags: list[str],
        base_url: str,
        auth: tuple[str, str],
    ) -> list[int]:
        tag_ids: list[int] = []
        for tag in tags:
            response = self.session.get(
                f"{base_url}/wp-json/wp/v2/tags",
                params={"search": tag, "per_page": 100},
                auth=auth,
                timeout=20,
            )
            response.raise_for_status()
            match = next(
                (
                    item
                    for item in response.json()
                    if str(item.get("name", "")).casefold() == tag.casefold()
                ),
                None,
            )
            if match:
                tag_ids.append(int(match["id"]))
                continue
            response = self.session.post(
                f"{base_url}/wp-json/wp/v2/tags",
                auth=auth,
                json={"name": tag},
                timeout=20,
            )
            response.raise_for_status()
            tag_ids.append(int(response.json()["id"]))
        return tag_ids
