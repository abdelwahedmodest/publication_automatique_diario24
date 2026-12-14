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
from src.model_rotator import ModelRotator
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

    def test_quota_error_falls_back_to_next_model(self) -> None:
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

        def generate_content(*, model: str, **kwargs: object) -> SimpleNamespace:
            attempts.append(model)
            if model == "model-a":
                raise QuotaError("RESOURCE_EXHAUSTED")
            return SimpleNamespace(text="{}")

        rotator.client = SimpleNamespace(
            models=SimpleNamespace(generate_content=generate_content)
        )
        with patch("src.model_rotator.time.sleep"):
            result = rotator.generate(
                "prompt",
                response_json_schema=article_response_json_schema(),
                system_instruction="instructions",
            )

        self.assertEqual(attempts, ["model-a", "model-b"])
        self.assertEqual(result.model, "model-b")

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
