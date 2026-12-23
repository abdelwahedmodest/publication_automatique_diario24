"""Schéma strict et génération d'un article en espagnol."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic import ValidationError

from .angle_router import EditorialAngle
from .fetcher import NewsSource
from .model_rotator import ModelRotator
from .storage import Storage


class ArticleSection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    heading: str = Field(min_length=4, max_length=100)
    paragraphs: list[str] = Field(min_length=1, max_length=5)


class Article(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: str = Field(min_length=25, max_length=100)
    meta_description: str = Field(min_length=40, max_length=160)
    slug: str = Field(min_length=3, max_length=100)
    rubrique: str = Field(min_length=2, max_length=60)
    angle_du_jour: str = Field(min_length=4, max_length=120)
    chapo: str = Field(min_length=40, max_length=500)
    sections: Annotated[list[ArticleSection], Field(min_length=3, max_length=3)]
    en_bref: Annotated[list[str], Field(min_length=3, max_length=4)]
    tags: Annotated[list[str], Field(min_length=3, max_length=10)]
    sources_used: Annotated[list[str], Field(min_length=1, max_length=12)]

    @field_validator("slug")
    @classmethod
    def valid_slug(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
            raise ValueError("El slug debe contener solo minúsculas, números y guiones.")
        return value

    @field_validator("tags")
    @classmethod
    def valid_tags(cls, value: list[str]) -> list[str]:
        tags = [tag.strip() for tag in value]
        if any(not tag for tag in tags) or len({tag.casefold() for tag in tags}) != len(tags):
            raise ValueError("Las etiquetas deben ser distintas y no vacías.")
        return tags

    @field_validator("meta_description")
    @classmethod
    def valid_meta_description(cls, value: str) -> str:
        if len(value) > 160:
            raise ValueError("La meta description supera 160 caracteres.")
        return value.strip()


SYSTEM_INSTRUCTION = """Eres periodista editor de Diario Digital 24. Redactas en español
periodístico, neutral, preciso y sobrio. Usa EXCLUSIVAMENTE hechos que aparezcan en las
fuentes proporcionadas. No inventes cifras, fechas, nombres, antecedentes, citas ni
relaciones causales. Si falta un dato, omítelo; no rellenes vacíos con conocimiento
externo. Parafrasea, no presentes como cita literal texto que no esté citado en la fuente.
El resultado debe ceñirse al esquema JSON: título factual sin clickbait, metadescripción
SEO concisa, exactamente tres secciones, 3-4 puntos «En bref» traducidos como «En breve»,
y sources_used con URLs copiadas literalmente de las fuentes proporcionadas. No añadas
datos editoriales como si fueran hechos noticiosos. Rellena siempre meta_description
con un resumen SEO factual de 40 a 160 caracteres y tags con 3 a 10 etiquetas
específicas, distintas y en español. No omitas estos campos."""


def article_response_json_schema() -> dict[str, Any]:
    """Return a Google-compatible JSON schema without unsupported map constraints."""
    schema = Article.model_json_schema()

    def remove_additional_properties(value: Any) -> None:
        if isinstance(value, dict):
            value.pop("additionalProperties", None)
            for child in value.values():
                remove_additional_properties(child)
        elif isinstance(value, list):
            for child in value:
                remove_additional_properties(child)

    remove_additional_properties(schema)
    return schema


class Synthesizer:
    def __init__(self, rotator: ModelRotator, storage: Storage, target_words: int) -> None:
        self.rotator = rotator
        self.storage = storage
        self.target_words = target_words

    def generate(
        self,
        sources: list[NewsSource],
        angle: EditorialAngle,
        topic: str | None = None,
    ) -> tuple[Article, str]:
        context = [
            {
                "title": source.title,
                "url": source.url,
                "date": source.published_at,
                "media": source.feed_name,
                "category": source.category,
                "text": source.text,
            }
            for source in sources
        ]
        prompt = f"""Redacta un artículo original en español para Diario Digital 24.
Ángulo del día: {angle.angle}
Formato: {angle.format}
Sección: {angle.rubrique}
Palabras clave sugeridas: {", ".join(angle.keywords)}
Tema solicitado (si se indica, úsalo solo si está respaldado por las fuentes):
{topic or "Selecciona el tema mejor respaldado por las fuentes."}
Extensión orientativa: alrededor de {self.target_words} palabras.
Incluye un chapo, tres secciones sustantivas y un bloque «En breve» de 3-4 puntos.
Incluye meta_description (resumen SEO de 40 a 160 caracteres) y tags
(3 a 10 etiquetas distintas en español) en el JSON. Basa ambos en las fuentes.
El campo sources_used debe contener URLs exactas de los documentos siguientes.
No añadas una sección de fuentes a los hechos ni uses hechos externos.

FUENTES:
{json.dumps(context, ensure_ascii=False)}
"""
        result = self.rotator.generate(
            prompt,
            response_json_schema=article_response_json_schema(),
            system_instruction=SYSTEM_INSTRUCTION,
            validator=Article.model_validate_json,
        )
        try:
            article = Article.model_validate_json(result.text)
        except ValidationError as exc:
            raise ValueError("La respuesta del modelo no respeta el esquema de Article.") from exc
        return article, result.model


def demo_article(angle: EditorialAngle) -> Article:
    """Artículo inocuo para verificar el flujo sin red, API ni afirmaciones de actualidad."""
    title = f"Prueba editorial: formato de {angle.rubrique} en Diario Digital 24"
    text = (
        "Este contenido es una demostración técnica creada localmente para probar el "
        "formato del borrador; no describe una noticia real ni afirma hechos de actualidad. "
        "Antes de publicar, sustituya este texto por una versión redactada a partir de "
        "fuentes periodísticas recientes que hayan sido recuperadas y comprobadas."
    )
    paragraphs = [
        text,
        "La prueba recorre la estructura editorial prevista para el día, incluidas la "
        "sección, el enfoque y el formato. No incorpora cifras, declaraciones ni datos "
        "externos, por lo que no debe confundirse con un artículo informativo publicable.",
    ]
    slug_text = unicodedata.normalize("NFKD", angle.rubrique).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", slug_text.lower()).strip("-")
    return Article(
        title=title,
        meta_description=(
            f"Demostración técnica del formato editorial de {angle.rubrique}; "
            "contenido de prueba, sin información de actualidad."
        ),
        slug=f"prueba-editorial-{slug}",
        rubrique=angle.rubrique,
        angle_du_jour=angle.angle,
        chapo=(
            "Borrador de demostración local para comprobar estructura, metadatos y "
            "exportación. No contiene información periodística ni debe publicarse."
        ),
        sections=[
            ArticleSection(heading=f"Enfoque: {angle.angle}", paragraphs=paragraphs),
            ArticleSection(
                heading="Una prueba sin afirmaciones de actualidad",
                paragraphs=[
                    text,
                    "En el modo normal, el sistema solo puede redactar cuando hay artículos "
                    "recuperados; si los medios no están disponibles, se detiene y no "
                    "sustituye noticias por contenido ficticio.",
                ],
            ),
            ArticleSection(
                heading="Siguiente paso editorial",
                paragraphs=[
                    "Este ejemplo valida que el archivo generado incluye los campos "
                    "requeridos y queda identificado como demostración. La revisión humana "
                    "debe verificar fuentes, enfoque y redacción antes de cualquier "
                    "publicación.",
                    text,
                ],
            ),
        ],
        en_bref=[
            "Modo local de demostración; no es una noticia real.",
            "No se incluyen cifras, citas ni datos de actualidad.",
            "El borrador no debe publicarse como contenido informativo.",
        ],
        tags=["demostración", "prueba editorial", "Diario Digital 24"],
        sources_used=["https://example.com/demo-source"],
    )
