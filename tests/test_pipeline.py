from __future__ import annotations

import logging
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.angle_router import WEEKDAYS, resolve_angle
from src.config import load_settings
from src.fetcher import NewsSource
from src.model_rotator import ModelRotator, classify_gemini_error
from src.storage import Storage
from src.synthesizer import Article, article_response_json_schema, demo_article
from src.validator import validate_article


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = load_settings(require_api_key=False)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp_dir.name) / "test.sqlite3")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_routes_all_weekdays(self) -> None:
        for day in WEEKDAYS:
            with self.subTest(day=day):
                angle = resolve_angle(day, self.settings.angles_path)
                self.assertEqual(angle.day, day)

    def test_round_robin_persists_start_index(self) -> None:
        settings = replace(
            self.settings,
            gemini_free_models=("model-a", "model-b", "model-c"),
            gemini_rotation_strategy="round_robin",
        )
        rotator = object.__new__(ModelRotator)
        rotator.settings = settings
        rotator.storage = self.storage

        self.assertEqual(rotator._ordered_models(None), ["model-a", "model-b", "model-c"])
        self.assertEqual(rotator._ordered_models(None), ["model-b", "model-c", "model-a"])

    def test_daily_quota_falls_back_immediately_without_sleep(self) -> None:
        settings = replace(
            self.settings,
            gemini_free_models=("model-a", "model-b"),
            gemini_rotation_strategy="fallback_chain",
            gemini_backoff_seconds=0.01,
        )
        rotator = object.__new__(ModelRotator)
        rotator.settings = settings
        rotator.storage = self.storage
        rotator.logger = logging.getLogger("test.model_rotator")
        attempts: list[str] = []

        class QuotaError(Exception):
            status_code = 429

        daily_quota_message = (
            "429 RESOURCE_EXHAUSTED. Quota exceeded for metric: "
            "generativelanguage.googleapis.com/generate_content_free_tier_requests, "
            "limit: 20, model: gemini-3.8-flash, description: Generate content "
            "requests per day limit exceeded on Free Tier. quotaId: "
            "GenerateRequestsPerDayPerProjectPerModel-FreeTier, quotaValue: 20, "
            "retryDelay: 62317s"
        )

        def generate_content(*, model: str, **kwargs: object) -> SimpleNamespace:
            attempts.append(model)
            if model == "model-a":
                raise QuotaError(daily_quota_message)
            return SimpleNamespace(text="{}")

        rotator.client = SimpleNamespace(
            models=SimpleNamespace(generate_content=generate_content)
        )
        with (
            patch("src.model_rotator.time.sleep") as sleep,
            self.assertLogs("test.model_rotator", level="WARNING") as captured,
        ):
            result = rotator.generate(
                "prompt",
                response_json_schema=article_response_json_schema(),
                system_instruction="instructions",
            )

        self.assertEqual(attempts, ["model-a", "model-b"])
        self.assertEqual(result.model, "model-b")
        sleep.assert_not_called()
        self.assertIn("Quota journalier", "\n".join(captured.output))

    def test_invalid_article_schema_retries_then_falls_back(self) -> None:
        settings = replace(
            self.settings,
            gemini_free_models=("model-a", "model-b"),
            gemini_rotation_strategy="fallback_chain",
            gemini_schema_retries=1,
        )
        rotator = object.__new__(ModelRotator)
        rotator.settings = settings
        rotator.storage = self.storage
        rotator.logger = logging.getLogger("test.model_rotator")
        calls: list[tuple[str, str]] = []
        valid_article = demo_article(
            resolve_angle("friday", self.settings.angles_path)
        ).model_dump_json()

        def generate_content(
            *, model: str, contents: str, config: object, **kwargs: object
        ) -> SimpleNamespace:
            calls.append((model, contents))
            if model == "model-a":
                return SimpleNamespace(text='{"title": "solo un titulo"}')
            return SimpleNamespace(text=valid_article)

        rotator.client = SimpleNamespace(
            models=SimpleNamespace(generate_content=generate_content)
        )
        with self.assertLogs("test.model_rotator", level="WARNING") as captured:
            result = rotator.generate(
                "prompt",
                response_json_schema=article_response_json_schema(),
                system_instruction="instructions",
                validator=Article.model_validate_json,
            )

        self.assertEqual([model for model, _ in calls], ["model-a", "model-a", "model-b"])
        self.assertEqual(result.model, "model-b")
        self.assertEqual(calls[1][0], "model-a")
        self.assertIn("CORRECTION REQUISE", calls[1][1])
        self.assertIn('"title"', calls[1][1])
        self.assertIn("invalide au regard du schéma", "\n".join(captured.output))
        Article.model_validate_json(result.text)

    def test_schema_validation_is_bounded_after_retries(self) -> None:
        settings = replace(
            self.settings,
            gemini_free_models=("model-a",),
            gemini_rotation_strategy="fallback_chain",
            gemini_schema_retries=1,
        )
        rotator = object.__new__(ModelRotator)
        rotator.settings = settings
        rotator.storage = self.storage
        rotator.logger = logging.getLogger("test.model_rotator")
        calls: list[str] = []

        def generate_content(*, model: str, **kwargs: object) -> SimpleNamespace:
            calls.append(model)
            return SimpleNamespace(text='{"title": "solo un titulo"}')

        rotator.client = SimpleNamespace(
            models=SimpleNamespace(generate_content=generate_content)
        )
        with (
            self.assertLogs("test.model_rotator", level="WARNING"),
            self.assertRaisesRegex(RuntimeError, "Génération impossible"),
        ):
            rotator.generate(
                "prompt",
                response_json_schema=article_response_json_schema(),
                system_instruction="instructions",
                validator=Article.model_validate_json,
            )

        self.assertEqual(calls, ["model-a", "model-a"])

    def test_classifies_daily_quota_and_short_rate_limit(self) -> None:
        class ApiError(Exception):
            status_code = 429

        daily = ApiError(
            "429 RESOURCE_EXHAUSTED. Generate content requests per day limit "
            "exceeded on Free Tier. retryDelay: 62317s"
        )
        short = ApiError("429 RESOURCE_EXHAUSTED. Please retry in 5s.")
        long_delay = ApiError("429 RESOURCE_EXHAUSTED. retryDelay: 7200s")
        self.assertEqual(classify_gemini_error(daily)[0], "daily_quota")
        self.assertEqual(classify_gemini_error(short)[0], "rate_limit")
        self.assertEqual(classify_gemini_error(long_delay)[0], "daily_quota")

    def test_sources_must_belong_to_collected_articles(self) -> None:
        angle = resolve_angle("monday", self.settings.angles_path)
        article = demo_article(angle).model_copy(
            update={"sources_used": ["https://unretrieved.example/article"]}
        )
        source = NewsSource(
            title="Demo source",
            url="https://example.com/demo-source",
            text="Synthetic test fixture only.",
            published_at=None,
            feed_name="Fixture",
            category="demo",
        )

        with self.assertRaisesRegex(ValueError, "URL qui n'a pas été récupérée"):
            validate_article(
                article,
                [source],
                self.storage,
                min_words=350,
                demo_mode=True,
            )

    def test_google_output_schema_has_no_additional_properties(self) -> None:
        def find_additional_properties(value: object) -> bool:
            if isinstance(value, dict):
                return "additionalProperties" in value or any(
                    find_additional_properties(child) for child in value.values()
                )
            if isinstance(value, list):
                return any(find_additional_properties(child) for child in value)
            return False

        schema = article_response_json_schema()
        self.assertFalse(find_additional_properties(schema))


if __name__ == "__main__":
    unittest.main()
