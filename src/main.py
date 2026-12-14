"""CLI d'orchestration du pipeline de rédaction en brouillon."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .angle_router import WEEKDAYS, resolve_angle
from .config import PROJECT_ROOT, load_settings
from .fetcher import NewsFetcher, NewsSource
from .model_rotator import ModelRotator
from .publisher import export_draft
from .blog_publisher import BlogPublisher
from .sheets_tracker import SheetsTracker
from .storage import Storage
from .synthesizer import Synthesizer, demo_article
from .unsplash_client import UnsplashClient
from .url_fetcher import URLFetcher
from .validator import validate_article


def _logger(log_dir: Path) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("diario24")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        file_handler = logging.FileHandler(log_dir / "pipeline.log", encoding="utf-8")
        file_handler.setFormatter(formatter)
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        logger.addHandler(file_handler)
        logger.addHandler(console)
    return logger


def _demo_sources() -> list[NewsSource]:
    # Données synthétiques, distinctement signalées et sans faits d'actualité.
    return [
        NewsSource(
            title="Fuente de prueba local",
            url="https://example.com/demo-source",
            text=(
                "Material de demostración incluido con el proyecto. No es una noticia "
                "real, no representa hechos actuales y solo sirve para comprobar que "
                "la estructura de fuentes puede recorrer el pipeline."
            ),
            published_at=None,
            feed_name="Fixture local",
            category="demo",
        )
    ]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Genera un artículo de actualidad española y lo guarda como borrador."
    )
    parser.add_argument("--dry-run", action="store_true", help="Prueba offline con datos sintéticos.")
    parser.add_argument("--day", choices=WEEKDAYS, help="Fuerza el ángulo editorial del día.")
    parser.add_argument("--topic", help="Tema a priorizar si está respaldado por las fuentes.")
    return parser


def run(*, dry_run: bool, day: str | None, topic: str | None) -> int:
    settings = load_settings(require_api_key=not dry_run)
    logger = _logger(settings.log_dir)
    storage = Storage(settings.database_path)
    angle = resolve_angle(day, settings.angles_path)
    logger.info("Démarrage: jour=%s, angle=%s, mode_demo=%s", angle.day, angle.angle, dry_run)

    if dry_run:
        sources = _demo_sources()
        article = demo_article(angle)
        model = None
    else:
        fetcher = NewsFetcher(
            settings.feeds_path,
            storage,
            timeout_seconds=settings.feed_timeout_seconds,
            max_items_per_feed=settings.feed_max_items_per_feed,
            max_total_sources=settings.max_total_sources,
            lookback_hours=settings.article_lookback_hours,
            user_agent=settings.user_agent,
            timeout_explicit=settings.feed_timeout_explicit,
            max_items_explicit=settings.feed_max_items_explicit,
            user_agent_explicit=settings.user_agent_explicit,
        )
        sources = fetcher.fetch(angle)
        if not sources:
            raise RuntimeError(
                "Aucune source récente et nouvelle n'a été récupérée; aucun brouillon créé. "
                "Réessayez plus tard ou lancez --dry-run pour vérifier l'installation."
            )
        logger.info("%d source(s) récente(s) récupérée(s)", len(sources))
        rotator = ModelRotator(settings, storage, logger)
        article, model = Synthesizer(
            rotator, storage, settings.article_target_words
        ).generate(sources, angle, topic)

    word_count = validate_article(
        article,
        sources,
        storage,
        min_words=settings.article_min_words,
        demo_mode=dry_run,
    )
    markdown_path, json_path = export_draft(
        article,
        settings.output_dir,
        model=model,
        word_count=word_count,
        demo_mode=dry_run,
    )
    if not dry_run:
        storage.record_sources([(source.url, source.title) for source in sources])
    logger.info(
        "Brouillon enregistré: modèle=%s, mots=%d, markdown=%s, json=%s",
        model or "demo/offline",
        word_count,
        markdown_path,
        json_path,
    )
    query = " ".join([article.rubrique, *article.tags[:3]])
    image = UnsplashClient(
        settings.unsplash_access_key, PROJECT_ROOT / "outputs" / "images"
    ).search_and_download(query, dry_run=dry_run)
    if dry_run:
        logger.info("Illustration simulée (--dry-run, aucun appel Unsplash)")
    else:
        logger.info("Illustration: %s", image.image_url if image else "non disponible")

    publish_result = BlogPublisher(settings).publish(article, image, dry_run=dry_run)
    url_result = URLFetcher().resolve(publish_result)
    if not dry_run:
        storage.record_article(article.slug, article.title, publish_result.status, model)
    tracker = SheetsTracker(settings)
    tracker.record(
        article,
        day=angle.day,
        published_url=url_result.published_url,
        image_url=image.image_url if image else "",
        model=model,
        status=url_result.status,
        dry_run=dry_run,
    )
    if dry_run:
        logger.info("Suivi Google Sheets simulé (aucune écriture distante)")
    logger.info(
        "Publication: statut=%s, post_id=%s, URL=%s",
        url_result.status,
        publish_result.post_id,
        url_result.published_url or "en attente / indisponible",
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(dry_run=args.dry_run, day=args.day, topic=args.topic)
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        logging.getLogger("diario24").error("%s", exc)
        print(f"ERREUR: {exc}", file=sys.stderr)
        return 1
    except Exception:
        logging.getLogger("diario24").exception("Erreur inattendue du pipeline")
        print("ERREUR: échec inattendu; consultez logs/pipeline.log.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
