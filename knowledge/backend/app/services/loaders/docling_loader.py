"""Лоадер «тяжёлых» форматов через Docling: pdf, docx, pptx, xlsx, изображения.

Как работает OCR для PDF:
1. PyMuPDF смотрит на каждую страницу: есть ли текстовый слой.
2. Страницы с текстом читаются напрямую — быстро и без потерь.
3. Страницы без текста (сканы) уходят в OCR-конвейер Docling
   (EasyOCR по умолчанию, RapidOCR — лёгкая альтернатива).
Смешанные документы (часть страниц — текст, часть — скан)
обрабатываются постранично.

Docling и OCR-движки — тяжёлые зависимости (extra `ocr`, в базовый
Docker-образ не входят), поэтому импортируются лениво, внутри функций.
Без них PDF с текстовым слоем читается как обычно, страницы-сканы
пропускаются с предупреждением, а изображения дают понятную подсказку.
"""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from loguru import logger

from backend.app.core.errors import AppError
from backend.app.core.settings import OCRSettings
from backend.app.services.loaders.base import Block, ParsedDocument

# Если на странице меньше символов — считаем, что текстового слоя нет
# (пустая строка или мусор из битого экспорта) и страница уходит в OCR.
TEXT_LAYER_MIN_CHARS = 25

OCR_HINT = (
    "Установите OCR-зависимости: `uv sync --extra server --extra ocr` или соберите "
    "образ с OCR: `KNOWLEDGE_EXTRAS=\"ml ocr\" docker compose build knowledge`."
)


def docling_available() -> bool:
    """Установлен ли Docling (extra `ocr`)."""
    try:
        import docling  # noqa: F401
    except ImportError:
        return False
    return True


# Кэш конвертеров Docling: создание конвертера дорогое (загрузка моделей),
# поэтому один конвертер на комбинацию параметров OCR.
_converter_cache: dict[tuple, object] = {}


def _get_converter(do_ocr: bool, engine: str, languages: tuple[str, ...]):
    """Создать (или взять из кэша) конвертер Docling."""
    cache_key = (do_ocr, engine, languages)
    if cache_key in _converter_cache:
        return _converter_cache[cache_key]

    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            EasyOcrOptions,
            PdfPipelineOptions,
            RapidOcrOptions,
        )
        from docling.document_converter import DocumentConverter, PdfFormatOption
    except ImportError as exc:
        raise AppError(
            message="Docling не установлен: OCR и разбор этого формата недоступны.",
            hint=OCR_HINT,
            status_code=500,
        ) from exc

    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_ocr = do_ocr
    if do_ocr:
        if engine == "rapidocr":
            pipeline_options.ocr_options = RapidOcrOptions(force_full_page_ocr=True)
        else:
            pipeline_options.ocr_options = EasyOcrOptions(
                lang=list(languages), force_full_page_ocr=True
            )

    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)}
    )
    _converter_cache[cache_key] = converter
    return converter


def _docling_to_text(converter, path: Path) -> str:
    """Прогнать файл через Docling и получить markdown-текст."""
    result = converter.convert(str(path))
    return result.document.export_to_markdown()


class DoclingLoader:
    """Универсальный лоадер: pdf (с постраничным OCR), docx, pptx, xlsx, изображения."""

    def __init__(self, ocr: OCRSettings, force_ocr: bool = False):
        self.ocr = ocr
        self.force_ocr = force_ocr

    def load(self, path: Path) -> ParsedDocument:
        extension = path.suffix.lstrip(".").lower()
        if extension == "pdf":
            return self._load_pdf(path)
        if extension in ("png", "jpg", "jpeg", "tiff", "bmp"):
            return self._load_image(path)
        return self._load_office(path)

    # ── PDF: постранично, OCR только там, где нет текстового слоя ────

    def _load_pdf(self, path: Path) -> ParsedDocument:
        import fitz  # PyMuPDF; лениво — единый стиль для всех heavy-импортов

        blocks: list[Block] = []
        ocr_used = False
        pages_for_ocr: list[int] = []

        with fitz.open(str(path)) as pdf:
            num_pages = pdf.page_count
            for page_number, page in enumerate(pdf, start=1):
                text = page.get_text().strip()
                has_text_layer = len(text) >= TEXT_LAYER_MIN_CHARS
                if has_text_layer and not self.force_ocr:
                    blocks.append(Block(text=text, page=page_number))
                else:
                    pages_for_ocr.append(page_number)

            # Без Docling страницы-сканы пропускаем, если в документе есть
            # текст; если текста нет совсем — понятная ошибка с подсказкой
            if pages_for_ocr and not docling_available():
                if not blocks:
                    raise AppError(
                        f"В «{path.name}» нет текстового слоя, а OCR не установлен.",
                        hint=OCR_HINT,
                    )
                logger.warning(
                    "OCR не установлен: пропущены страницы {} файла {}",
                    pages_for_ocr, path.name,
                )
                pages_for_ocr = []

            # Страницы без текстового слоя прогоняем через OCR — каждую
            # отдельно, чтобы сохранить номер страницы в метаданных
            for page_number in pages_for_ocr:
                logger.info("OCR страницы {} файла {}", page_number, path.name)
                text = self._ocr_single_page(pdf, page_number)
                if text.strip():
                    blocks.append(Block(text=text, page=page_number))
                ocr_used = True

        blocks.sort(key=lambda b: b.page or 0)
        return ParsedDocument(blocks=blocks, num_pages=num_pages, ocr_used=ocr_used)

    def _ocr_single_page(self, pdf, page_number: int) -> str:
        """Выделить одну страницу во временный PDF и распознать её Docling-ом."""
        import fitz

        converter = _get_converter(
            do_ocr=True, engine=self.ocr.engine, languages=tuple(self.ocr.languages)
        )
        with TemporaryDirectory() as tmp_dir:
            single_page = fitz.open()
            single_page.insert_pdf(pdf, from_page=page_number - 1, to_page=page_number - 1)
            tmp_path = Path(tmp_dir) / "page.pdf"
            single_page.save(str(tmp_path))
            single_page.close()
            return _docling_to_text(converter, tmp_path)

    # ── Изображения: всегда OCR ──────────────────────────────────────

    def _load_image(self, path: Path) -> ParsedDocument:
        converter = _get_converter(
            do_ocr=True, engine=self.ocr.engine, languages=tuple(self.ocr.languages)
        )
        text = _docling_to_text(converter, path)
        return ParsedDocument(blocks=[Block(text=text)], num_pages=1, ocr_used=True)

    # ── Office-форматы: docx, pptx, xlsx, прочее ─────────────────────

    def _load_office(self, path: Path) -> ParsedDocument:
        converter = _get_converter(
            do_ocr=False, engine=self.ocr.engine, languages=tuple(self.ocr.languages)
        )
        text = _docling_to_text(converter, path)
        return ParsedDocument(blocks=[Block(text=text)])
