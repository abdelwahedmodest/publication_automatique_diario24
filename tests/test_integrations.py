from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.angle_router import resolve_angle
from src.blog_publisher import BlogPublisher, PublishResult, article_html
from src.config import load_settings
from src.sheets_tracker import HEADERS, SheetsTracker
from src.synthesizer import demo_article
from src.unsplash_client import ImageAsset, UnsplashClient
from src.url_fetcher import URLFetcher


class IntegrationModuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = load_settings(require_api_key=False)
        self.article = demo_article(resolve_angle("friday", self.settings.angles_path))

    def test_unsplash_download_triggers_download_endpoint_and_saves_image(self) -> None:
        session = Mock()
        search = Mock()
        search.json.return_value = {
            "results": [
                {
                    "id": "photo-123",
                    "urls": {"regular": "https://images.example/photo.jpg"},
                    "links": {
                        "html": "https://unsplash.com/photos/photo-123",
                        "download_location": "https://api.unsplash.com/photos/photo-123/download",
                    },
                    "user": {
                        "name": "Photographer",
                        "links": {"html": "https://unsplash.com/@photographer"},
                    },
                }
            ]
        }
        trigger = Mock()
        image_response = Mock(content=b"image-bytes")
        session.get.side_effect = [search, trigger, image_response]
        with tempfile.TemporaryDirectory() as temp_dir:
            asset = UnsplashClient(
                "access-key", Path(temp_dir), session=session
            ).search_and_download("politica")

            self.assertIsNotNone(asset)
            self.assertEqual(asset.photographer_name, "Photographer")
            self.assertEqual(asset.local_path.read_bytes(), b"image-bytes")
            self.assertEqual(
                session.get.call_args_list[1].args[0],
                "https://api.unsplash.com/photos/photo-123/download",
            )

    def test_unsplash_dry_run_does_not_make_requests(self) -> None:
        session = Mock()
        result = UnsplashClient("access-key", Path("unused"), session=session).search_and_download(
            "Spain", dry_run=True
        )
        self.assertIsNone(result)
        session.get.assert_not_called()

    def test_unsplash_retries_with_spain_when_specific_search_is_empty(self) -> None:
        empty_search = Mock()
        empty_search.json.return_value = {"results": []}
        fallback_search = Mock()
        fallback_search.json.return_value = {
            "results": [
                {
                    "id": "fallback-photo",
                    "urls": {"regular": "https://images.example/fallback.jpg"},
                    "links": {
                        "html": "https://unsplash.com/photos/fallback-photo",
                        "download_location": "https://api.unsplash.com/download",
                    },
                    "user": {
                        "name": "Photographer",
                        "links": {"html": "https://unsplash.com/@photographer"},
                    },
                }
            ]
        }
        session = Mock()
        session.get.side_effect = [
            empty_search,
            fallback_search,
            Mock(),
            Mock(content=b"image"),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            asset = UnsplashClient(
                "access-key", Path(temp_dir), session=session
            ).search_and_download("cultura local")

        self.assertIsNotNone(asset)
        self.assertEqual(
            session.get.call_args_list[1].kwargs["params"]["query"], "España"
        )

    def test_wordpress_publisher_sends_seo_fields_and_returns_post_id(self) -> None:
        settings = replace(
            self.settings,
            blog_platform="wordpress",
            wordpress_url="https://blog.example",
            wordpress_user="editor",
            wordpress_app_password="app-pass",
            blog_post_status="draft",
        )
        session = Mock()
        response = Mock()
        response.json.return_value = {
            "id": 41,
            "status": "draft",
            "link": "https://blog.example/?p=41",
        }
        session.post.return_value = response
        tag_search = Mock()
        tag_search.json.return_value = []
        session.get.return_value = tag_search
        result = BlogPublisher(settings, session=session).publish(self.article, None)

        self.assertEqual(result.post_id, 41)
        payload = session.post.call_args.kwargs["json"]
        self.assertEqual(payload["excerpt"], self.article.meta_description)
        self.assertEqual(payload["status"], "draft")
        self.assertEqual(payload["tags"], [41, 41, 41])
        self.assertIn("<h2>En resumen</h2>", payload["content"])

    def test_blogger_refreshes_oauth_token_before_publishing(self) -> None:
        settings = replace(
            self.settings,
            blog_platform="blogger",
            blogger_blog_id="blog-id",
            blogger_access_token="expired-token",
            blogger_client_id="client-id",
            blogger_client_secret="client-secret",
            blogger_refresh_token="refresh-token",
        )
        credentials = Mock()
        credentials.token = "refreshed-token"
        response = Mock()
        response.json.return_value = {"id": "post-id", "url": "https://blog.example/post"}
        session = Mock()
        session.post.return_value = response

        with (
            patch("src.blog_publisher.Credentials", return_value=credentials) as factory,
            patch("src.blog_publisher.Request", return_value=object()) as request_factory,
        ):
            result = BlogPublisher(settings, session=session).publish(self.article, None)

        factory.assert_called_once_with(
            token="expired-token",
            refresh_token="refresh-token",
            token_uri="https://oauth2.googleapis.com/token",
            client_id="client-id",
            client_secret="client-secret",
            scopes=["https://www.googleapis.com/auth/blogger"],
        )
        request_factory.assert_called_once_with()
        credentials.refresh.assert_called_once_with(request_factory.return_value)
        self.assertEqual(
            session.post.call_args.kwargs["headers"]["Authorization"],
            "Bearer refreshed-token",
        )
        self.assertEqual(result.post_id, "post-id")

    def test_blogger_uses_access_token_only_without_refresh_token(self) -> None:
        publisher = BlogPublisher(
            replace(
                self.settings,
                blogger_access_token="static-token",
                blogger_refresh_token="",
            )
        )
        self.assertEqual(publisher._blogger_access_token(), "static-token")

    def test_article_html_includes_unsplash_credit(self) -> None:
        image = ImageAsset(
            image_url="https://images.example/a.jpg",
            local_path=None,
            photographer_name="Fotógrafo",
            photographer_url="https://unsplash.com/@photo",
            unsplash_url="https://unsplash.com/photos/a",
            download_location="https://api.unsplash.com/download",
        )
        content = article_html(self.article, image)
        self.assertIn("Fotógrafo", content)
        self.assertIn("Unsplash", content)

    def test_url_fetcher_falls_back_to_get_and_verifies_200(self) -> None:
        session = Mock()
        session.head.return_value.status_code = 405
        session.get.return_value.status_code = 200
        result = URLFetcher(session=session).resolve(
            PublishResult(
                post_id=41,
                status="publish",
                response={},
                published_url="https://blog.example/article",
            )
        )
        self.assertTrue(result.verified)
        self.assertEqual(result.status_code, 200)
        session.get.assert_called_once()

    def test_url_fetcher_marks_draft_as_pending_without_http(self) -> None:
        session = Mock()
        result = URLFetcher(session=session).resolve(
            PublishResult(post_id=41, status="draft", response={})
        )
        self.assertEqual(result.status, "pending_draft")
        session.head.assert_not_called()

    def test_sheets_tracker_writes_headers_and_new_row(self) -> None:
        worksheet = Mock()
        worksheet.get_all_values.return_value = []
        spreadsheet = Mock()
        spreadsheet.worksheet.return_value = worksheet
        client = Mock()
        client.open_by_key.return_value = spreadsheet
        gspread_stub = SimpleNamespace(WorksheetNotFound=type("WorksheetNotFound", (Exception,), {}))
        with patch.dict(sys.modules, {"gspread": gspread_stub}):
            row = SheetsTracker(
                replace(self.settings, google_sheet_id="sheet-id"), client=client
            ).record(
                self.article,
                day="friday",
                published_url="https://blog.example/post",
                image_url="https://images.example/image.jpg",
                model="gemini-test",
                status="published",
            )

        self.assertEqual(len(row), len(HEADERS))
        self.assertEqual(row[-1], "NON")
        worksheet.update.assert_called_once_with(
            range_name="A1:J1", values=[list(HEADERS)]
        )
        worksheet.append_row.assert_called_once_with(row, value_input_option="RAW")

    def test_sheets_dry_run_does_not_open_google_client(self) -> None:
        tracker = SheetsTracker(replace(self.settings, google_sheet_id="sheet-id"))
        with patch.dict(sys.modules, {"gspread": None}):
            row = tracker.record(
                self.article,
                day="friday",
                published_url="",
                image_url="",
                model=None,
                status="pending_draft",
                dry_run=True,
            )
        self.assertEqual(row[-1], "NON")


if __name__ == "__main__":
    unittest.main()
