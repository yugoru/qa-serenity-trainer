"""Тесты нарезки текста на чанки."""

from backend.app.core.settings import ChunkingSettings
from backend.app.services.chunking import (
    ChunkService,
    split_code_by_lines,
    split_markdown_by_headings,
    split_text_recursive,
)
from backend.app.services.loaders.base import Block, ParsedDocument


def test_short_text_is_single_chunk():
    assert split_text_recursive("короткий текст", 100, 10) == ["короткий текст"]


def test_chunks_respect_max_size():
    text = "Первое предложение о котах. " * 50  # ~1400 символов
    chunks = split_text_recursive(text, 200, 0)
    assert len(chunks) > 1
    assert all(len(c) <= 200 for c in chunks)


def test_overlap_carries_tail_of_previous_chunk():
    paragraphs = "\n\n".join(
        f"Абзац номер {i} содержит уникальное слово слон{i}." for i in range(10)
    )
    chunks = split_text_recursive(paragraphs, 150, 50)
    assert len(chunks) > 1
    # хвост первого чанка должен встретиться в начале второго
    tail = chunks[0][-20:]
    assert tail.strip()[:10] in chunks[1]


def test_long_word_is_hard_split():
    text = "х" * 500  # «слово» без разделителей
    chunks = split_text_recursive(text, 100, 0)
    assert all(len(c) <= 100 for c in chunks)
    assert sum(len(c) for c in chunks) == 500


def test_markdown_headings_build_path():
    text = (
        "# Установка\nОбщий текст об установке.\n"
        "## Docker\nЗапустите docker compose up.\n"
        "## Локально\nУстановите uv.\n"
        "# Использование\nОткройте браузер.\n"
    )
    sections = split_markdown_by_headings(text)
    paths = [p for p, _ in sections]
    assert paths == ["Установка", "Установка > Docker", "Установка > Локально", "Использование"]


def test_code_split_by_lines_with_overlap():
    code = "\n".join(f"line_{i} = {i}" for i in range(100))
    chunks = split_code_by_lines(code, chunk_lines=30, overlap_lines=5)
    assert len(chunks) == 4
    # перекрытие: последняя строка первого чанка встречается во втором
    assert "line_29" in chunks[0] and "line_25" in chunks[1]


def test_atomic_block_never_split():
    settings = ChunkingSettings(chunk_size=100, chunk_overlap=0)
    long_text = "GET /cart — очень длинное описание endpoint. " * 20
    parsed = ParsedDocument(blocks=[Block(text=long_text, is_atomic=True)])
    chunks = ChunkService().split(parsed, settings, "yaml")
    assert len(chunks) == 1  # атомарный блок остался целым, хоть и больше chunk_size


def test_chunk_service_assigns_indices_and_hashes():
    settings = ChunkingSettings(chunk_size=200, chunk_overlap=0)
    parsed = ParsedDocument(blocks=[Block(text="Раз. " * 100), Block(text="Два. " * 100)])
    chunks = ChunkService().split(parsed, settings, "txt")
    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))
    assert all(len(c["sha256"]) == 64 for c in chunks)


def test_markdown_file_gets_heading_path_in_chunks():
    settings = ChunkingSettings(chunk_size=500, chunk_overlap=0)
    text = "# Оплата\nОплата возможна картой.\n## Возвраты\nВозврат в течение 14 дней.\n"
    parsed = ParsedDocument(blocks=[Block(text=text)])
    chunks = ChunkService().split(parsed, settings, "md")
    assert chunks[0]["heading_path"] == "Оплата"
    assert chunks[1]["heading_path"] == "Оплата > Возвраты"
