"""Лоадер HTML-экспорта Confluence.

Экспорт Confluence («Space export → HTML») — это страницы, обёрнутые
в навигацию, хлебные крошки и футеры. Лоадер вычищает всё лишнее
и сохраняет иерархию заголовков в heading_path.
"""

from __future__ import annotations

from pathlib import Path

from bs4 import BeautifulSoup

from backend.app.services.loaders.base import Block, ParsedDocument
from backend.app.services.loaders.text_loader import read_text_safely

# Элементы, которые никогда не несут смысла страницы
NOISE_SELECTORS = [
    "script", "style", "nav", "header", "footer",
    "#breadcrumbs", "#breadcrumb-section", ".breadcrumbs",
    "#footer", ".footer", "#header", ".aui-header",
    "#navigation", ".page-metadata", ".footer-body",
    "#space-menu-link", ".hidden",
]


def detect_confluence_html(text: str) -> bool:
    """Похоже ли на экспорт Confluence?"""
    markers = ("confluence", "wiki-content", "breadcrumb")
    lowered = text.lower()
    return any(marker in lowered for marker in markers)


class ConfluenceHTMLLoader:
    """HTML-страница → блоки по разделам с heading_path и метаданными."""

    def load(self, path: Path) -> ParsedDocument:
        html = read_text_safely(path)
        soup = BeautifulSoup(html, "html.parser")

        # Название страницы и пространство — до чистки, пока навигация ещё на месте
        page_title = self._extract_title(soup)
        space = self._extract_space(soup)

        for selector in NOISE_SELECTORS:
            for element in soup.select(selector):
                element.decompose()

        # Основной контент: у Confluence это #main-content или .wiki-content
        content = (
            soup.select_one("#main-content")
            or soup.select_one(".wiki-content")
            or soup.body
            or soup
        )

        blocks = self._split_by_headings(content, page_title, space)
        if not blocks:
            text = content.get_text(separator="\n", strip=True)
            if text:
                blocks = [Block(
                    text=text,
                    heading_path=page_title or None,
                    metadata={"space": space, "page_title": page_title},
                )]
        return ParsedDocument(blocks=blocks)

    @staticmethod
    def _extract_title(soup: BeautifulSoup) -> str:
        title_el = soup.select_one("#title-text") or soup.find("title")
        if title_el is None:
            return ""
        title = title_el.get_text(strip=True)
        # Confluence пишет "Пространство : Страница" — берём часть после двоеточия
        if " : " in title:
            title = title.split(" : ", 1)[1]
        return title

    @staticmethod
    def _extract_space(soup: BeautifulSoup) -> str:
        # В экспорте пространство видно в хлебных крошках или в <title> до " : "
        title_el = soup.find("title")
        if title_el is not None:
            title = title_el.get_text(strip=True)
            if " : " in title:
                return title.split(" : ", 1)[0]
        crumb = soup.select_one("#breadcrumbs li a, .breadcrumbs a")
        return crumb.get_text(strip=True) if crumb else ""

    @staticmethod
    def _split_by_headings(content, page_title: str, space: str) -> list[Block]:
        """Пройти по DOM и сгруппировать текст по заголовкам h1–h6."""
        blocks: list[Block] = []
        heading_stack: list[tuple[int, str]] = []
        current_lines: list[str] = []

        def flush() -> None:
            text = "\n".join(current_lines).strip()
            if text:
                titles = [page_title] if page_title else []
                titles += [title for _, title in heading_stack]
                blocks.append(Block(
                    text=text,
                    heading_path=" > ".join(titles) or None,
                    metadata={"space": space, "page_title": page_title},
                ))
            current_lines.clear()

        for element in content.find_all(
            ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "td", "th", "pre"]
        ):
            if element.name.startswith("h"):
                flush()
                level = int(element.name[1])
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, element.get_text(strip=True)))
            else:
                text = element.get_text(separator=" ", strip=True)
                if text:
                    current_lines.append(text)
        flush()
        return blocks
