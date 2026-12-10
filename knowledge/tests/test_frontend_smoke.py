"""Smoke-тесты frontend: страницы Streamlit рендерятся без исключений.

Используется штатный streamlit.testing.AppTest. Backend в тестах недоступен
(мёртвый порт) — проверяем главный сценарий отказоустойчивости UI:
страница обязана показать человеческую ошибку, а не упасть с трейсбеком.
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# Streamlit добавляет каталог frontend/ в sys.path при обычном запуске —
# в тестах делаем то же самое
sys.path.insert(0, str(ROOT / "frontend"))

from streamlit.testing.v1 import AppTest  # noqa: E402


@pytest.fixture(autouse=True)
def dead_backend(monkeypatch):
    """Backend и тренажёр гарантированно недоступны + кэш клиента сброшен."""
    monkeypatch.setenv("BACKEND_URL", "http://127.0.0.1:59999")
    monkeypatch.setenv("TRAINER_URL", "http://127.0.0.1:59998")
    import streamlit as st

    st.cache_resource.clear()


def run_page(relative_path: str) -> AppTest:
    at = AppTest.from_file(str(ROOT / relative_path), default_timeout=30)
    at.run()
    return at


def test_app_shows_error_instead_of_crash():
    at = run_page("frontend/app.py")
    assert not at.exception
    assert any("Backend недоступен" in e.value for e in at.error)


@pytest.mark.parametrize("page", [
    "docs", "chat", "lab", "generators", "evaluation", "trace", "settings",
    "selfcheck_questions", "selfcheck_practice",
])
def test_page_renders_without_backend(page):
    at = run_page(f"frontend/views/{page}.py")
    assert not at.exception


def test_nav_matches_pages():
    """Иконки меню идут в том же порядке, что и страницы app.py."""
    from components.icons import NAV_ORDER, SELFCHECK_ORDER

    app_source = (ROOT / "frontend" / "app.py").read_text(encoding="utf-8")
    main, _, section = app_source.partition("selfcheck = [")
    assert main.count("st.Page(") == len(NAV_ORDER)
    assert section.count("st.Page(") == len(SELFCHECK_ORDER)


def test_all_svg_icons_are_valid_xml():
    """Data-URI в CSS требует строго валидного XML: битая иконка
    молча не отрисуется в меню. Проверяем каждую."""
    from components.icons import ICONS, NAV_ORDER, SELFCHECK_ORDER, validate_icons_xml

    assert validate_icons_xml() == []
    # и все иконки меню существуют в наборе
    assert set(NAV_ORDER + SELFCHECK_ORDER) <= set(ICONS)
