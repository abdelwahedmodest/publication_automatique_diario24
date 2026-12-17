"""Génération Google Gen AI avec choix rotatif et repli entre modèles."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

from google import genai
from google.genai import types

from .config import Settings
from .storage import Storage


@dataclass(frozen=True)
class ModelResult:
    text: str
    model: str


_RETRYABLE_STATUSES = {404, 429, 500, 502, 503, 504}
_RETRYABLE_MARKERS = (
    "RESOURCE_EXHAUSTED",
    "NOT_FOUND",
    "MODEL_NOT_FOUND",
    "TOO MANY REQUESTS",
    "SERVICE_UNAVAILABLE",
    "INTERNAL SERVER ERROR",
    "BAD GATEWAY",
    "GATEWAY TIMEOUT",
    "TIMEOUT",
    "TIMED OUT",
    "DEADLINE_EXCEEDED",
)
_DAILY_QUOTA_MARKERS = (
    "perday",
    "per day",
    "requests per day",
    "daily quota",
    "generaterequestsperday",
)
# A 429 with a retry delay this long is a quota exhaustion, not a short spike.
_LONG_RETRY_DELAY_SECONDS = 300.0


def _status_code(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    try:
        return int(status)
    except (TypeError, ValueError):
        return None


def _error_text(exc: Exception) -> str:
    parts = [str(exc)]
    details = getattr(exc, "details", None)
    if details is not None:
        try:
            parts.append(json.dumps(details, ensure_ascii=False))
        except (TypeError, ValueError):
            parts.append(str(details))
    return "\n".join(parts)


def _retry_delay_seconds(text: str) -> float | None:
    match = re.search(r"retrydelay\D{0,16}(\d+(?:\.\d+)?)s", text, re.IGNORECASE)
    if match:
        return float(match.group(1))
    match = re.search(
        r"retry in\s+(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?",
        text,
        re.IGNORECASE,
    )
    if match and any(match.groups()):
        hours, minutes, seconds = match.groups()
        return (
            int(hours or 0) * 3600
            + int(minutes or 0) * 60
            + float(seconds or 0)
        )
    return None


def classify_gemini_error(exc: Exception) -> tuple[str, float | None]:
    """Return (category, retry_delay_seconds) for a Gemini API error.

    Categories:
    - daily_quota: no same-model retry; fall back to the next model immediately.
    - rate_limit: 429/RESOURCE_EXHAUSTED without a daily/quota-exhaustion signal.
    - retryable: transient 5xx/model-not-found/timeout errors.
    - fatal: configuration or access errors; fail fast.
    """
    text = _error_text(exc)
    upper = text.upper()
    status = _status_code(exc)
    retry_delay = _retry_delay_seconds(text)
    quota_like = (
        status == 429
        or "RESOURCE_EXHAUSTED" in upper
        or "TOO MANY REQUESTS" in upper
    )
    daily_marker = any(marker in text.casefold() for marker in _DAILY_QUOTA_MARKERS)
    if quota_like and (
        daily_marker
        or (retry_delay is not None and retry_delay >= _LONG_RETRY_DELAY_SECONDS)
    ):
        return "daily_quota", retry_delay
    if quota_like:
        return "rate_limit", retry_delay
    if status in _RETRYABLE_STATUSES or any(
        marker in upper for marker in _RETRYABLE_MARKERS
    ):
        return "retryable", retry_delay
    return "fatal", retry_delay


def _validation_summary(exc: Exception) -> str:
    errors = getattr(exc, "errors", None)
    if callable(errors):
        try:
            items = errors()
        except Exception:
            items = []
        summary: list[str] = []
        for item in items[:3]:
            location = ".".join(str(part) for part in item.get("loc", ())) or "(racine)"
            summary.append(f"{location}: {item.get('msg', 'invalide')}")
        if summary:
            return "; ".join(summary)
    return (str(exc).splitlines() or [type(exc).__name__])[0][:240]


def _schema_retry_prompt(
    prompt: str, schema: dict[str, Any], error_summary: str
) -> str:
    try:
        schema_text = json.dumps(schema, ensure_ascii=False)
    except (TypeError, ValueError):
        schema_text = "{}"
    return (
        f"{prompt}\n\n"
        "CORRECTION REQUISE: ta réponse précédente ne respectait pas le schéma JSON "
        f"demandé ({error_summary}). Réponds UNIQUEMENT avec un objet JSON valide, "
        "sans texte hors JSON ni balises markdown, conforme exactement à ce JSON Schema:\n"
        f"{schema_text}"
    )


def _format_delay(seconds: float | None) -> str:
    if seconds is None:
        return "inconnu"
    return f"{seconds:.0f}s"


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
        validator: Callable[[str], Any] | None = None,
    ) -> ModelResult:
        models = self._ordered_models(assigned_model)
        model_attempts = min(self.settings.gemini_max_attempts, len(models))
        models = models[:model_attempts]
        schema_retries = self.settings.gemini_schema_retries
        max_calls = model_attempts * (1 + schema_retries)
        deadline = time.monotonic() + self.settings.gemini_total_timeout_seconds
        calls = 0
        attempted: list[str] = []
        last_error: Exception | None = None

        for index, model in enumerate(models):
            attempted.append(model)
            current_prompt = prompt
            schema_failures = 0
            while True:
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "Budget temps Gemini épuisé "
                        f"({self.settings.gemini_total_timeout_seconds}s) après "
                        f"{calls} appel(s); modèles essayés: [{', '.join(attempted)}]."
                    ) from last_error
                if calls >= max_calls:
                    raise RuntimeError(
                        "Plafond global d'appels Gemini atteint "
                        f"({max_calls}); modèles essayés: [{', '.join(attempted)}]."
                    ) from last_error
                calls += 1
                try:
                    response = self.client.models.generate_content(
                        model=model,
                        contents=current_prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=system_instruction,
                            response_mime_type="application/json",
                            response_json_schema=response_json_schema,
                            http_options=types.HttpOptions(
                                timeout=int(
                                    self.settings.gemini_request_timeout_seconds * 1000
                                )
                            ),
                        ),
                    )
                except Exception as exc:
                    last_error = exc
                    category, retry_delay = classify_gemini_error(exc)
                    has_next = index + 1 < len(models)
                    if category == "daily_quota":
                        self.logger.warning(
                            "Quota journalier Gemini épuisé pour %s "
                            "(retryDelay=%s); bascule immédiate vers le modèle "
                            "suivant sans réessayer ce modèle.",
                            model,
                            _format_delay(retry_delay),
                        )
                        break
                    if category in {"rate_limit", "retryable"}:
                        if not has_next:
                            self.logger.warning(
                                "Erreur Gemini récupérable pour %s (%s, "
                                "retryDelay=%s) et aucun modèle de repli restant: %s",
                                model,
                                category,
                                _format_delay(retry_delay),
                                exc,
                            )
                            break
                        delay = min(
                            self.settings.gemini_backoff_seconds * (2**index),
                            self.settings.gemini_backoff_max_seconds,
                        )
                        if retry_delay is not None:
                            delay = max(
                                delay,
                                min(retry_delay, self.settings.gemini_backoff_max_seconds),
                            )
                        self.logger.warning(
                            "Erreur Gemini récupérable pour %s (%s, "
                            "retryDelay=%s): pause %.2fs puis bascule vers %s.",
                            model,
                            category,
                            _format_delay(retry_delay),
                            delay,
                            models[index + 1],
                        )
                        self._sleep_within_deadline(delay, deadline)
                        break
                    self.logger.error(
                        "Erreur Gemini non récupérable pour %s: %s", model, exc
                    )
                    raise RuntimeError(
                        f"Erreur Gemini non récupérable avec {model}: {exc}"
                    ) from exc

                text = response.text
                if not text:
                    last_error = ValueError(
                        f"Gemini n'a renvoyé aucun contenu avec {model}."
                    )
                    self.logger.warning(
                        "Réponse vide de %s; bascule vers le modèle suivant.", model
                    )
                    break
                if validator is not None:
                    try:
                        validator(text)
                    except ValueError as exc:
                        last_error = exc
                        schema_failures += 1
                        summary = _validation_summary(exc)
                        if schema_failures <= schema_retries:
                            self.logger.warning(
                                "Réponse de %s invalide au regard du schéma "
                                "(tentative %d/%d): %s; nouvelle tentative ciblée "
                                "avec rappel strict du schéma.",
                                model,
                                schema_failures,
                                schema_retries + 1,
                                summary,
                            )
                            current_prompt = _schema_retry_prompt(
                                prompt, response_json_schema, summary
                            )
                            continue
                        self.logger.warning(
                            "Réponse de %s toujours invalide au regard du schéma "
                            "après %d tentative(s): %s; bascule vers le modèle "
                            "suivant.",
                            model,
                            schema_failures,
                            summary,
                        )
                        break
                self.logger.info("Résultat généré avec le modèle %s", model)
                return ModelResult(text=text, model=model)

        detail = f" Dernière erreur: {str(last_error)[:300]}" if last_error else ""
        raise RuntimeError(
            "Génération impossible après les modèles "
            f"[{', '.join(attempted)}] ({calls} appel(s) Gemini).{detail}"
        ) from last_error

    def _sleep_within_deadline(self, delay: float, deadline: float) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(delay, remaining))
