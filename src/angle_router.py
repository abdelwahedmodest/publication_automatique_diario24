"""Resuelve el ángulo editorial asociado a un día de la semana."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@dataclass(frozen=True)
class EditorialAngle:
    day: str
    rubrique: str
    angle: str
    format: str
    keywords: tuple[str, ...]


def resolve_angle(day: str | None, config_path: Path) -> EditorialAngle:
    """Charge l'angle pour un jour anglais ou le jour courant."""
    key = (day or WEEKDAYS[date.today().weekday()]).strip().lower()
    if key not in WEEKDAYS:
        raise ValueError(f"Jour invalide : {key}. Valeurs : {', '.join(WEEKDAYS)}")
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
        raw = config[key]
        return EditorialAngle(
            day=key,
            rubrique=raw["rubrique"],
            angle=raw["angle"],
            format=raw["format"],
            keywords=tuple(raw["keywords"]),
        )
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ValueError(f"Configuration d'angle invalide : {config_path}") from exc
