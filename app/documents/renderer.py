"""Jinja2 template -> PDF in a worker thread. Nothing is written to disk and nothing is fetched."""

import asyncio
from datetime import date
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from weasyprint import HTML
from weasyprint.urls import URLFetcher

from app.core.templating import APP_DIR

# Laying out a page is CPU-bound: no more than two documents at a time per process.
_RENDERING = asyncio.Semaphore(2)


def _ru_date(day: date | None) -> str:
    return "" if day is None else day.strftime("%d.%m.%Y")


class DocumentRenderer:
    def __init__(self) -> None:
        self.env = Environment(
            loader=FileSystemLoader(APP_DIR / "templates" / "pdf"), autoescape=True, undefined=StrictUndefined
        )
        self.env.filters["ru_date"] = _ru_date

    async def render(self, template: str, document: Any) -> bytes:
        html = self.env.get_template(template).render(doc=document)
        async with _RENDERING:
            return await asyncio.to_thread(self._write, html)

    @staticmethod
    def _write(html: str) -> bytes:
        # Only data: URLs: no network and no file: access, whatever the text of a document contains.
        fetcher = URLFetcher(allowed_protocols=("data",), allow_redirects=False)
        return HTML(string=html, url_fetcher=fetcher).write_pdf()
