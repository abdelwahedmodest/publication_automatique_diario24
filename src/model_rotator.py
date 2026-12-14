"""Génération Google Gen AI avec choix rotatif et repli entre modèles."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from google import genai
from google.genai import types

from .config import Settings
from .storage import Storage


@dataclass(frozen=True)
class ModelResult:
    text: str
    model: str


def _is_retryable(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    try:
        if int(status) in {404, 429, 500, 502, 503, 504}:
            return True
    except (TypeError, ValueError):
        pass
    message = str(exc).upper()
    return any(
        marker in message
        for marker in (
            "RESOURCE_EXHAUSTED",
            "NOT_FOUND",
            "MODEL_NOT_FOUND",
            "TOO MANY REQUESTS",
            "SERVICE_UNAVAILABLE",
            "INTERNAL SERVER ERROR",
            "BAD GATEWAY",
            "GATEWAY TIMEOUT",
        )
    )


class ModelRotator:
    def __init__(
        self,
        settings: Settings,
        storage: Storage,
        logger: logging.Logger | None = None,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.logger = logger or logging.getLogger(__name__)
        self.client = genai.Client(api_key=settings.gemini_api_key)

    def _ordered_models(self, assigned_model: str | None) -> list[str]:
        models = list(self.settings.gemini_free_models)
        if assigned_model:
            if assigned_model not in models:
                raise ValueError(f"Le modèle de tâche {assigned_model!r} n'est pas configuré.")
            start = models.index(assigned_model)
        elif self.settings.gemini_rotation_strategy == "round_robin":
            start = self.storage.next_model_index(
                self.settings.gemini_rotation_strategy, len(models)
            )
        else:
            start = 0
        return models[start:] + models[:start]

    def generate(
        self,
        prompt: str,
        *,
        response_json_schema: dict[str, Any],
        system_instruction: str,
        assigned_model: str | None = None,
    ) -> ModelResult:
        models = self._ordered_models(assigned_model)
        attempts = min(self.settings.gemini_max_attempts, len(models))
        last_error: Exception | None = None
        for attempt, model in enumerate(models[:attempts]):
            try:
                response = self.client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        response_mime_type="application/json",
                        response_json_schema=response_json_schema,
                    ),
                )
                text = response.text
                if not text:
                    raise ValueError(f"Gemini n'a renvoyé aucun contenu avec {model}.")
                self.logger.info("Résultat généré avec le modèle %s", model)
                return ModelResult(text=text, model=model)
            except Exception as exc:
                last_error = exc
                retryable = _is_retryable(exc)
                self.logger.warning(
                    "Échec Gemini (%s, tentative %d/%d, repli=%s): %s",
                    model,
                    attempt + 1,
                    attempts,
                    retryable and attempt + 1 < attempts,
                    exc,
                )
                if not retryable or attempt + 1 >= attempts:
                    break
                delay = min(
                    self.settings.gemini_backoff_seconds * (2**attempt),
                    self.settings.gemini_backoff_max_seconds,
                )
                time.sleep(delay)
        attempted = ", ".join(models[:attempts])
        raise RuntimeError(
            f"Génération impossible après les modèles [{attempted}]."
        ) from last_error
