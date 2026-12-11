"""Validaciones editoriales, SEO y coherencia de las fuentes."""

from __future__ import annotations

from .fetcher import NewsSource
from .storage import Storage
from .synthesizer import Article


def validate_article(
    article: Article,
    sources: list[NewsSource],
    storage: Storage,
    *,
    min_words: int,
    demo_mode: bool = False,
) -> int:
    """Valide la structure et les invariants de publication; renvoie le nombre de mots."""
    if len(article.sections) != 3:
        raise ValueError("L'article doit contenir exactement trois sections.")
    if not 40 <= len(article.meta_description) <= 160:
        raise ValueError("La meta description doit faire entre 40 et 160 caractères.")
    if len(article.en_bref) not in {3, 4}:
        raise ValueError("Le bloc « En breve » doit contenir trois ou quatre points.")
    if len(set(article.sources_used)) != len(article.sources_used):
        raise ValueError("La liste sources_used contient des doublons.")
    allowed_urls = {source.url for source in sources}
    if not set(article.sources_used).issubset(allowed_urls):
        raise ValueError("sources_used contient une URL qui n'a pas été récupérée.")
    if not demo_mode and storage.article_seen(article.title, article.slug):
        raise ValueError("Un brouillon portant déjà ce titre ou ce slug existe dans l'historique.")
    body = " ".join(
        [article.title, article.chapo]
        + [section.heading + " " + " ".join(section.paragraphs) for section in article.sections]
        + article.en_bref
    )
    word_count = len(body.split())
    if not demo_mode and word_count < min_words:
        raise ValueError(
            f"Article trop court ({word_count} mots; minimum configuré : {min_words})."
        )
    if not article.tags or any(not tag.strip() for tag in article.tags):
        raise ValueError("Les tags SEO doivent être renseignés.")
    return word_count
