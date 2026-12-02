"""Тесты специализированных лоадеров (OpenAPI, Jira, Confluence, код)."""

import io
import zipfile
from pathlib import Path

from backend.app.core.settings import OCRSettings
from backend.app.services.loaders.confluence_loader import (
    ConfluenceHTMLLoader,
    detect_confluence_html,
)
from backend.app.services.loaders.jira_loader import JiraCSVLoader, detect_jira_csv
from backend.app.services.loaders.openapi_loader import OpenAPILoader
from backend.app.services.loaders.registry import LoaderRegistry
from backend.app.services.loaders.text_loader import CodeLoader

FIXTURES = Path(__file__).parent / "fixtures"


# ── OpenAPI ──────────────────────────────────────────────────────────


def test_openapi_one_endpoint_one_chunk():
    parsed = OpenAPILoader().load(FIXTURES / "openapi.yaml")
    # 3 операции в фикстуре: GET /cart, POST /cart, DELETE /orders/{order_id}
    assert len(parsed.blocks) == 3
    assert all(b.is_atomic for b in parsed.blocks)


def test_openapi_block_contains_essentials():
    parsed = OpenAPILoader().load(FIXTURES / "openapi.yaml")
    get_cart = next(b for b in parsed.blocks if b.text.startswith("GET /cart"))
    assert "Получить содержимое корзины" in get_cart.text
    assert "user_id" in get_cart.text
    assert get_cart.metadata["method"] == "GET"
    assert get_cart.path == "/cart"
    # сжатая схема ответа раскрыта на один уровень
    assert "items" in get_cart.text


# ── Jira CSV ─────────────────────────────────────────────────────────


def test_jira_detection():
    assert detect_jira_csv((FIXTURES / "jira.csv").read_text(encoding="utf-8"))
    assert not detect_jira_csv("a,b,c\n1,2,3\n")


def test_jira_one_issue_one_atomic_block():
    parsed = JiraCSVLoader().load(FIXTURES / "jira.csv")
    assert len(parsed.blocks) == 3
    assert all(b.is_atomic for b in parsed.blocks)
    keys = [b.issue_key for b in parsed.blocks]
    assert keys == ["SHOP-101", "SHOP-102", "SHOP-103"]


def test_jira_comments_included_in_text():
    parsed = JiraCSVLoader().load(FIXTURES / "jira.csv")
    bug = parsed.blocks[0]
    assert "двойном клике" in bug.text
    assert "дебаунс" in bug.text  # комментарий QA попал в текст
    assert bug.metadata["status"] == "Open"
    assert bug.metadata["issue_type"] == "Bug"


def test_jira_flexible_column_mapping():
    csv_text = "Ключ,Тема,Статус\nABC-1,Первая задача,Открыта\n"
    path = FIXTURES / "_tmp_jira_ru.csv"
    path.write_text(csv_text, encoding="utf-8")
    try:
        parsed = JiraCSVLoader().load(path)
        assert parsed.blocks[0].issue_key == "ABC-1"
        assert "Первая задача" in parsed.blocks[0].text
    finally:
        path.unlink()


# ── Confluence HTML ──────────────────────────────────────────────────


def test_confluence_detection():
    html = (FIXTURES / "confluence.html").read_text(encoding="utf-8")
    assert detect_confluence_html(html)


def test_confluence_strips_navigation_and_footer():
    parsed = ConfluenceHTMLLoader().load(FIXTURES / "confluence.html")
    all_text = "\n".join(b.text for b in parsed.blocks)
    assert "Сгенерировано Confluence" not in all_text  # футер вычищен
    assert "Минимальная сумма заказа" in all_text


def test_confluence_heading_path_and_metadata():
    parsed = ConfluenceHTMLLoader().load(FIXTURES / "confluence.html")
    min_sum = next(b for b in parsed.blocks if "500 рублей" in b.text)
    assert "Минимальная сумма" in min_sum.heading_path
    assert min_sum.metadata["page_title"] == "Правила оформления заказа"
    assert min_sum.metadata["space"] == "Магазин"


# ── Код ──────────────────────────────────────────────────────────────


def test_code_loader_sets_language_and_path(tmp_path):
    file = tmp_path / "service.py"
    file.write_text("def hello():\n    return 'мир'\n", encoding="utf-8")
    parsed = CodeLoader(relative_path="src/service.py").load(file)
    block = parsed.blocks[0]
    assert block.language == "python"
    assert block.path == "src/service.py"


# ── Registry: автоопределение типа ───────────────────────────────────


def test_registry_detects_source_types():
    registry = LoaderRegistry()
    openapi = (FIXTURES / "openapi.yaml").read_bytes()
    jira = (FIXTURES / "jira.csv").read_bytes()
    html = (FIXTURES / "confluence.html").read_bytes()

    assert registry.detect_source_type("api.yaml", openapi) == "api"
    assert registry.detect_source_type("export.csv", jira) == "jira"
    assert registry.detect_source_type("page.html", html) == "confluence"
    assert registry.detect_source_type("readme.md", b"# hi") == "generic"
    assert registry.detect_source_type("screen.png", b"...") == "scan"
    assert registry.detect_source_type("main.py", b"print(1)", from_zip=True) == "code"
    # md из репозитория остаётся документом, а не кодом
    assert registry.detect_source_type("docs/a.md", b"# doc", from_zip=True) == "generic"


def test_registry_returns_loaders_without_heavy_imports():
    registry = LoaderRegistry()
    ocr = OCRSettings()
    assert isinstance(registry.get_loader("api", "a.yaml", ocr), OpenAPILoader)
    assert isinstance(registry.get_loader("jira", "a.csv", ocr), JiraCSVLoader)
    assert isinstance(registry.get_loader("code", "a.py", ocr), CodeLoader)


def make_repo_zip() -> bytes:
    """Собрать zip «репозитория» в памяти для теста распаковки."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("repo/src/main.py", "print('hello')")
        archive.writestr("repo/README.md", "# Репозиторий")
        archive.writestr("repo/.git/config", "[core]")           # игнорируется
        archive.writestr("repo/node_modules/x/index.js", "x")    # игнорируется
        archive.writestr("repo/logo.exe", "MZ")                  # не в whitelist
    return buffer.getvalue()
