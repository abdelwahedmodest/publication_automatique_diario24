"""Enregistrement du statut éditorial dans Google Sheets."""

from __future__ import annotations

from datetime import date
from typing import Any

from .config import Settings
from .synthesizer import Article


HEADERS = (
    "date",
    "jour",
    "rubrique",
    "nom_article",
    "slug",
    "published_url",
    "image_url",
    "modele_gemini",
    "statut_publication",
    "facebook_partage",
)


class SheetsTracker:
    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self.settings = settings
        self.client = client

    def record(
        self,
        article: Article,
        *,
        day: str,
        published_url: str,
        image_url: str,
        model: str | None,
        status: str,
        dry_run: bool = False,
    ) -> list[str]:
        row = [
            date.today().isoformat(),
            day,
            article.rubrique,
            article.title,
            article.slug,
            published_url,
            image_url,
            model or "",
            status,
            "NON",
        ]
        if dry_run:
            return row
        if not self.settings.google_sheet_id:
            raise ValueError("GOOGLE_SHEET_ID est requis pour Google Sheets.")

        import gspread

        client = self.client or gspread.service_account(
            filename=str(self.settings.google_service_account_file)
        )
        spreadsheet = client.open_by_key(self.settings.google_sheet_id)
        try:
            worksheet = spreadsheet.worksheet(self.settings.google_sheet_worksheet)
        except gspread.WorksheetNotFound:
            worksheet = spreadsheet.add_worksheet(
                title=self.settings.google_sheet_worksheet, rows=100, cols=len(HEADERS)
            )

        existing = worksheet.get_all_values()
        if not existing:
            worksheet.update(range_name="A1:J1", values=[list(HEADERS)])
        elif tuple(existing[0][: len(HEADERS)]) != HEADERS:
            raise ValueError(
                "Les en-têtes Google Sheets ne correspondent pas au format attendu."
            )
        worksheet.append_row(row, value_input_option="RAW")
        return row
