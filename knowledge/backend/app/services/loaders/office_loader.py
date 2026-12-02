"""Лёгкий лоадер docx/pptx без Docling: текст из XML внутри архива.

docx и pptx - это zip с XML. Абзацы (w:p) и текстовые блоки слайдов (a:p)
достаются стандартной библиотекой; таблицы читаются построчно как текст.
Структура (заголовки, вложенные таблицы, картинки) теряется - для неё
установите extra `ocr` (Docling), и registry выберет DoclingLoader.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from backend.app.core.errors import AppError
from backend.app.services.loaders.base import Block, ParsedDocument

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _paragraphs(xml: bytes, para_tag: str, text_tag: str) -> list[str]:
    root = ElementTree.fromstring(xml)
    result = []
    for para in root.iter(para_tag):
        text = "".join(node.text or "" for node in para.iter(text_tag)).strip()
        if text:
            result.append(text)
    return result


class OfficeXMLLoader:
    def load(self, path: Path) -> ParsedDocument:
        extension = path.suffix.lstrip(".").lower()
        try:
            with zipfile.ZipFile(path) as archive:
                if extension == "docx":
                    lines = _paragraphs(archive.read("word/document.xml"), f"{_W}p", f"{_W}t")
                    return ParsedDocument(blocks=[Block(text="\n".join(lines))] if lines else [])
                if extension == "pptx":
                    slides = sorted(
                        (n for n in archive.namelist()
                         if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                        key=lambda n: int(re.search(r"(\d+)", n).group(1)),
                    )
                    blocks = []
                    for number, name in enumerate(slides, start=1):
                        lines = _paragraphs(archive.read(name), f"{_A}p", f"{_A}t")
                        if lines:
                            blocks.append(Block(text="\n".join(lines), page=number))
                    return ParsedDocument(blocks=blocks, num_pages=len(slides))
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
            raise AppError(
                f"Не удалось прочитать «{path.name}»: {exc}",
                hint="Проверьте, что файл открывается в Office, или пересохраните его.",
            ) from exc
        raise AppError(
            f"Формат «.{extension}» без Docling не читается.",
            hint="Установите extra `ocr` или сохраните документ в pdf/docx/md.",
        )
