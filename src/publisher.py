"""Export de brouillons Markdown/JSON et point d'extension CMS."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from .angle_router import EditorialAngle
from .synthesizer import Article


def export_draft(
    article: Article,
    output_dir: Path,
    *,
    model: str | None,
    word_count: int,
    demo_mode: bool,
    generated_date: date | None = None,
) -> tuple[Path, Path]:
    """Écrit deux fichiers atomiquement; le statut exporté reste toujours « draft »."""
    output_dir.mkdir(parents=True, exist_ok=True)
    day = generated_date or date.today()
    safe_slug = re.sub(r"[^a-z0-9-]", "-", article.slug.lower()).strip("-")
    stem = f"{day.isoformat()}-{safe_slug}"
    markdown_path = output_dir / f"{stem}.md"
    json_path = output_dir / f"{stem}.json"

    metadata = {
        **article.model_dump(),
        "status": "draft",
        "generated_at": day.isoformat(),
        "model": model,
        "word_count": word_count,
        "demo_mode": demo_mode,
    }
    markdown = [
        f"# {article.title}",
        "",
        f"> **Estado:** draft | **Sección:** {article.rubrique} | "
        f"**Ángulo:** {article.angle_du_jour}",
        "",
        f"**Meta description:** {article.meta_description}",
        "",
        f"**Slug:** `{article.slug}`",
        "",
        f"**Chapo:** {article.chapo}",
        "",
        "## En breve",
        "",
        *[f"- {point}" for point in article.en_bref],
        "",
    ]
    for section in article.sections:
        markdown.extend([f"## {section.heading}", ""])
        for paragraph in section.paragraphs:
            markdown.extend([paragraph, ""])
    markdown.extend(
        [
            "## Fuentes",
            "",
            *[f"- {url}" for url in article.sources_used],
            "",
            f"<!-- Modelo: {model or 'demo/offline'} | Palabras: {word_count} -->",
        ]
    )
    _write_atomic(markdown_path, "\n".join(markdown))
    _write_atomic(json_path, json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    return markdown_path, json_path


def _write_atomic(path: Path, content: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


class CMSPublisher:
    """Stub: remplacer par une API CMS une fois l'intégration et l'authentification définies."""

    def publish_draft(self, article: Article, metadata: dict[str, str]) -> None:
        raise NotImplementedError("L'intégration CMS n'est pas configurée; export local utilisé.")


def article_metadata(article: Article, angle: EditorialAngle) -> dict[str, object]:
    """Construit les champs de métadonnées réutilisables par une future API CMS."""
    return {
        "title": article.title,
        "meta_description": article.meta_description,
        "tags": article.tags,
        "slug": article.slug,
        "rubrique": angle.rubrique,
        "angle_du_jour": angle.angle,
        "status": "draft",
    }
