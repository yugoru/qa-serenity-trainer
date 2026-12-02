"""Интеграционные тесты REST API: полный путь ingest → search → ask.

Работают на FakeLLM и FakeEmbedder — без сети, моделей и ключей.
"""

import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.app.core.constants import NOT_FOUND_PHRASE
from backend.app.core.settings import AppPaths, Secrets
from backend.app.main import create_app
from backend.app.services.container import ServiceContainer


@pytest.fixture
def client(tmp_path):
    """TestClient с контейнером на временных каталогах и фейках."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    # Дефолтные настройки для тестов: фейковые LLM и эмбеддер
    (config_dir / "settings.default.json").write_text(
        json.dumps({"llm": {"provider": "fake"}, "embeddings": {"provider": "fake"}}),
        encoding="utf-8",
    )
    paths = AppPaths(
        storage_dir=tmp_path / "storage",
        documents_dir=tmp_path / "documents",
        config_dir=config_dir,
    )
    container = ServiceContainer(paths=paths, secrets=Secrets(_env_file=None))
    app = create_app(container)
    with TestClient(app) as test_client:
        yield test_client


def upload_and_index(client: TestClient, filename: str, content: bytes) -> str:
    """Помощник: загрузить файл и дождаться индексации. Возвращает doc_id."""
    response = client.post(
        "/api/documents",
        files=[("files", (filename, content, "application/octet-stream"))],
    )
    assert response.status_code == 200, response.text
    doc_id = response.json()["documents"][0]["id"]

    task = client.post("/api/index", json={"all": True}).json()
    deadline = time.time() + 30
    while time.time() < deadline:
        progress = client.get(f"/api/index/{task['task_id']}").json()
        if progress["status"] in ("done", "error"):
            assert progress["status"] == "done", progress
            return doc_id
        time.sleep(0.05)
    raise TimeoutError("индексация не завершилась")


PAYMENTS_MD = (
    "# Оплата\nОплата заказа выполняется картой через шлюз PayFlow. "
    "Возврат средств занимает пять рабочих дней.\n"
).encode()


def test_health(client):
    data = client.get("/api/health").json()
    assert data["status"] == "ok"
    assert data["llm"]["provider"] == "fake"
    assert data["index"]["documents"] == 0


def test_upload_index_search_ask_flow(client):
    upload_and_index(client, "payments.md", PAYMENTS_MD)

    # Документ виден в списке со статусом indexed
    docs = client.get("/api/documents").json()
    assert docs[0]["status"] == "indexed"
    assert docs[0]["chunk_count"] >= 1

    # Поиск во всех трёх режимах
    for mode in ("bm25", "vector", "hybrid"):
        result = client.post(
            "/api/search", json={"query": "оплата картой", "mode": mode, "top_k": 3}
        ).json()
        assert result["results"], f"режим {mode} ничего не нашёл"
        assert result["trace_id"]

    # Вопрос без стриминга
    answer = client.post(
        "/api/ask",
        json={"question": "Как выполняется оплата заказа?", "stream": False},
    ).json()
    assert "[1]" in answer["answer"]
    assert answer["citations"][0]["filename"] == "payments.md"
    assert answer["usage"]["prompt_tokens"] > 0

    # Трейс доступен и полон
    trace = client.get(f"/api/trace/{answer['trace_id']}").json()
    assert trace["final_prompt"]
    assert trace["chunks"]
    assert any(s["name"] == "Генерация ответа" for s in trace["stages"])


def test_ask_streaming_sse(client):
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    with client.stream(
        "POST", "/api/ask",
        json={"question": "Как выполняется оплата?", "stream": True},
    ) as response:
        assert response.status_code == 200
        events = []
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: "):]))
    types = [e["type"] for e in events]
    assert "token" in types
    assert "citations" in types
    assert types[-1] == "done"


def test_ask_refusal_and_compare_no_rag(client):
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    answer = client.post(
        "/api/ask",
        json={
            "question": "Какая столица Франции?",
            "stream": False,
            "compare_no_rag": True,
        },
    ).json()
    assert answer["answer"] == NOT_FOUND_PHRASE
    assert answer["citations"] == []
    assert answer["answer_no_rag"] is not None


def test_settings_update_marks_index_stale(client):
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    settings = client.get("/api/settings").json()
    assert settings["index_stale"] is False

    updated = client.put(
        "/api/settings", json={"config": {"chunking": {"chunk_size": 300}}}
    ).json()
    assert updated["config"]["chunking"]["chunk_size"] == 300
    assert updated["index_stale"] is True
    assert "chunk_size" in updated["index_stale_reason"]


def test_settings_export_import_roundtrip(client):
    profile = client.get("/api/settings/export").json()
    profile["retrieval"]["top_k"] = 9
    response = client.post("/api/settings/import", json=profile)
    assert response.status_code == 200
    assert client.get("/api/settings").json()["config"]["retrieval"]["top_k"] == 9


def test_settings_include_provider_presets(client):
    presets = client.get("/api/settings").json()["llm_presets"]
    ids = {p["id"] for p in presets}
    # Развилка провайдеров: облачные с ключами и локальные без
    assert {"openai", "deepseek", "ollama", "lmstudio", "custom"} <= ids
    openai_preset = next(p for p in presets if p["id"] == "openai")
    assert openai_preset["needs_key"] is True
    assert openai_preset["key_env_var"] == "OPENAI_API_KEY"


def test_collections_crud(client):
    client.post("/api/collections", json={"name": "проект-х"})
    names = [c["name"] for c in client.get("/api/collections").json()]
    assert "проект-х" in names
    client.delete("/api/collections/проект-х")
    names = [c["name"] for c in client.get("/api/collections").json()]
    assert "проект-х" not in names


def test_history_flow(client):
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    client.post(
        "/api/ask",
        json={"question": "Что такое PayFlow?", "stream": False, "session_id": "s1"},
    )
    history = client.get("/api/history", params={"session_id": "s1"}).json()
    assert [m["role"] for m in history] == ["user", "assistant"]

    exported = client.get(
        "/api/history/export", params={"session_id": "s1", "format": "md"}
    ).text
    assert "PayFlow" in exported

    client.delete("/api/history", params={"session_id": "s1"})
    assert client.get("/api/history", params={"session_id": "s1"}).json() == []


def test_eval_run_with_inline_cases(client):
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    report = client.post(
        "/api/eval/run",
        json={
            "dataset_name": "тестовый",
            "cases": [
                {
                    "id": "1",
                    "question": "Как выполняется оплата заказа?",
                    "expected_keywords": ["PayFlow", "картой"],
                },
                {
                    "id": "2",
                    "question": "Какая столица Марса?",
                    "must_refuse": True,
                },
            ],
        },
    ).json()
    assert report["summary"]["total"] == 2
    assert report["summary"]["refusal_accuracy"] == 1.0
    assert report["summary"]["retrieval_hit_rate"] == 1.0

    # Отчёт сохранён и доступен для сравнения «до/после»
    reports = client.get("/api/eval/reports").json()
    assert reports[0]["run_id"] == report["run_id"]
    markdown = client.get(f"/api/eval/reports/{report['run_id']}/export").text
    assert "Eval-отчёт" in markdown


def test_stats(client):
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    client.post("/api/ask", json={"question": "оплата", "stream": False})
    stats = client.get("/api/stats").json()
    assert stats["documents"] == 1
    assert stats["chunks"] >= 1
    assert stats["questions_asked"] >= 1
    assert stats["recent_traces"]


def test_danger_zone(client):
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    client.post("/api/danger/reset-index")
    assert client.get("/api/health").json()["index"]["stale"] is True

    client.post("/api/danger/wipe-all")
    assert client.get("/api/documents").json() == []
    assert client.get("/api/stats").json()["documents"] == 0


def test_error_format_is_unified(client):
    response = client.delete("/api/documents/nonexistent")
    assert response.status_code == 404
    body = response.json()
    assert "error" in body and "hint" in body
    assert body["hint"]  # подсказка не пустая
