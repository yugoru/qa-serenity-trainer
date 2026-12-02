"""LoaderRegistry — выбор лоадера по типу файла.

Две задачи:
1. detect_source_type — определить тип источника при загрузке файла
   (по расширению и лёгкому «принюхиванию» к содержимому);
2. get_loader — выдать подходящий лоадер для индексации.

Типы источников (source_type):
- generic    — обычный документ (pdf, docx, md, txt, ...)
- api        — OpenAPI/Swagger-спецификация
- jira       — CSV-экспорт Jira
- confluence — HTML-экспорт Confluence
- code       — файл исходного кода (из zip-архива репозитория)
- scan       — изображение или скан (всегда через OCR)
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from backend.app.core.constants import CODE_EXTENSIONS, IMAGE_EXTENSIONS
from backend.app.core.settings import OCRSettings
from backend.app.services.loaders.base import Loader
from backend.app.services.loaders.confluence_loader import (
    ConfluenceHTMLLoader,
    detect_confluence_html,
)
from backend.app.services.loaders.docling_loader import DoclingLoader, docling_available
from backend.app.services.loaders.jira_loader import JiraCSVLoader, detect_jira_csv
from backend.app.services.loaders.office_loader import OfficeXMLLoader
from backend.app.services.loaders.openapi_loader import OpenAPILoader, looks_like_openapi
from backend.app.services.loaders.text_loader import CodeLoader, TextLoader

# Форматы, которые парсит Docling
DOCLING_EXTENSIONS = {"pdf", "docx", "pptx", "xlsx"}

# Расширения, которые считаем кодом, ЕСЛИ файл пришёл из zip репозитория.
# md/yaml/json из репозитория остаются документами — их полезнее читать как текст.
PURE_CODE_EXTENSIONS = CODE_EXTENSIONS - {"md", "txt", "json", "yml", "yaml"}


class LoaderRegistry:
    """Определяет тип источника и выдаёт лоадеры."""

    def detect_source_type(self, filename: str, content: bytes, from_zip: bool = False) -> str:
        """Определить source_type по имени файла и содержимому."""
        extension = Path(filename).suffix.lstrip(".").lower()

        if extension in IMAGE_EXTENSIONS:
            return "scan"

        if extension in ("json", "yaml", "yml"):
            data = self._try_parse_structured(content, extension)
            if looks_like_openapi(data):
                return "api"

        if extension == "csv" and detect_jira_csv(self._decode(content)):
            return "jira"

        if extension in ("html", "htm") and detect_confluence_html(self._decode(content)):
            return "confluence"

        if from_zip and extension in PURE_CODE_EXTENSIONS:
            return "code"

        return "generic"

    def get_loader(
        self,
        source_type: str,
        filename: str,
        ocr: OCRSettings,
        force_ocr: bool = False,
    ) -> Loader:
        """Выдать лоадер для документа."""
        extension = Path(filename).suffix.lstrip(".").lower()

        if source_type == "api":
            return OpenAPILoader()
        if source_type == "jira":
            return JiraCSVLoader()
        if source_type == "confluence":
            return ConfluenceHTMLLoader()
        if source_type == "code":
            return CodeLoader(relative_path=filename)
        if extension in ("docx", "pptx") and not docling_available():
            return OfficeXMLLoader()
        if source_type == "scan" or extension in DOCLING_EXTENSIONS:
            return DoclingLoader(ocr=ocr, force_ocr=force_ocr)
        if extension in ("html", "htm"):
            # Обычный HTML тоже чистим от навигации — хуже не станет
            return ConfluenceHTMLLoader()
        return TextLoader()

    # ── помощники ────────────────────────────────────────────────────

    @staticmethod
    def _decode(content: bytes) -> str:
        for encoding in ("utf-8", "cp1251"):
            try:
                return content.decode(encoding)
            except UnicodeDecodeError:
                continue
        return content.decode("utf-8", errors="replace")

    def _try_parse_structured(self, content: bytes, extension: str):
        text = self._decode(content)
        try:
            if extension == "json":
                return json.loads(text)
            return yaml.safe_load(text)
        except (json.JSONDecodeError, yaml.YAMLError):
            return None
