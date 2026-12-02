"""Тесты анализа документации (ревью коллекции фичи)."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.app.core.settings import AppPaths, Secrets
from backend.app.main import create_app
from backend.app.services.container import ServiceContainer


@pytest.fixture
def client(tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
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


def prepare_feature_collection(client: TestClient) -> None:
    """Коллекция фичи с намеренным противоречием в документах."""
    files = [
        ("payments-req.md",
         "# Оплата\nВозврат средств выполняется в течение 5 рабочих дней.".encode()),
        ("payments-wiki.md",
         "# Вики об оплате\nДеньги возвращаются покупателю за 14 дней.".encode()),
    ]
    for name, content in files:
        response = client.post(
            "/api/documents",
            files=[("files", (name, content, "text/markdown"))],
            data={"collection": "оплата-v2"},
        )
        assert response.status_code == 200, response.text
    task = client.post("/api/index", json={"all": True}).json()
    deadline = time.time() + 30
    while time.time() < deadline:
        progress = client.get(f"/api/index/{task['task_id']}").json()
        if progress["status"] == "done":
            return
        time.sleep(0.05)
    raise TimeoutError


def collect_sse(response) -> dict[str, list]:
    events: dict[str, list] = {}
    for line in response.iter_lines():
        if line.startswith("data: "):
            event = json.loads(line[len("data: "):])
            events.setdefault(event["type"], []).append(event)
    return events


def test_checks_catalog(client):
    checks = client.get("/api/analyze/checks").json()
    ids = {c["id"] for c in checks}
    assert {"contradictions", "completeness", "ambiguity",
            "testability", "consistency"} <= ids
    assert all(c["title"] and c["description"] for c in checks)


def test_analyze_streams_report_and_saves_trace(client):
    prepare_feature_collection(client)
    with client.stream(
        "POST", "/api/analyze",
        json={"collection": "оплата-v2", "checks": ["contradictions"],
              "include_product_context": False},
    ) as response:
        assert response.status_code == 200
        events = collect_sse(response)

    assert "error" not in events
    answer = "".join(e["text"] for e in events["token"])
    assert answer  # FakeLLM вернул отчёт по фрагментам
    assert events["done"][0]["trace_id"]

    # Трейс полон: вся коллекция в контексте, промпт с критерием
    trace = client.get(f"/api/trace/{events['done'][0]['trace_id']}").json()
    assert trace["kind"] == "analysis"
    assert len(trace["chunks"]) == 2  # оба документа фичи попали в анализ
    assert "Непротиворечивость" in trace["final_prompt"]


def test_analyze_pulls_related_product_context(client):
    """Коллекции — фичи одного продукта: анализ подмешивает смежные места."""
    prepare_feature_collection(client)
    # «Остальной продукт»: другая коллекция со связанным (про возвраты)
    # и посторонним документами
    for name, content, collection in [
        ("old-payments.md",
         "# Старые правила\nВозврат средств покупателю занимает 30 дней "
         "по регламенту продукта.".encode(), "продукт-ядро"),
        ("cats.md", "# Коты\nКоты спят большую часть дня.".encode(), "продукт-ядро"),
    ]:
        client.post(
            "/api/documents",
            files=[("files", (name, content, "text/markdown"))],
            data={"collection": collection},
        )
    task = client.post("/api/index", json={"all": True}).json()
    deadline = time.time() + 30
    while time.time() < deadline:
        if client.get(f"/api/index/{task['task_id']}").json()["status"] == "done":
            break
        time.sleep(0.05)

    with client.stream(
        "POST", "/api/analyze",
        json={"collection": "оплата-v2", "checks": ["integration"]},
    ) as response:
        events = collect_sse(response)

    assert "error" not in events
    # Уведомление о подключённом контексте продукта
    notices = " ".join(e["text"] for e in events.get("notice", []))
    assert "контекст остального продукта" in notices

    trace = client.get(f"/api/trace/{events['done'][0]['trace_id']}").json()
    collections_in_context = {c["collection"] for c in trace["chunks"]}
    assert "оплата-v2" in collections_in_context
    assert "продукт-ядро" in collections_in_context  # смежные места подтянулись
    # Связанный документ про возвраты релевантнее котов
    context_files = [c["filename"] for c in trace["chunks"]
                     if c["collection"] == "продукт-ядро"]
    assert "old-payments.md" in context_files
    assert "Связанный контекст остального продукта" in trace["final_prompt"]
    # Сквозная нумерация: номера фрагментов не дублируются
    assert len(trace["chunks"]) == len({c["chunk_id"] for c in trace["chunks"]})


def test_ollama_pull_requires_ollama_provider(client):
    """Скачивание моделей: с другим провайдером — понятная ошибка."""
    response = client.post("/api/settings/ollama-pull", json={"model": "qwen2.5:3b"})
    assert response.status_code == 400
    body = response.json()
    assert "Ollama" in body["error"]
    assert body["hint"]


def test_ollama_pull_unreachable_gives_sse_error(client):
    """Ollama выбран, но не запущен → SSE-событие с подсказкой, не 500."""
    client.put("/api/settings", json={"config": {"llm": {
        "provider": "ollama", "base_url": "http://127.0.0.1:59998/v1",
    }}})
    events = []
    with client.stream(
        "POST", "/api/settings/ollama-pull", json={"model": "qwen2.5:3b"}
    ) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: "):]))
    error_events = [e for e in events if e.get("status") == "error"]
    assert error_events, events
    assert "local-llm" in error_events[0]["hint"]


def test_analyze_empty_collection_gives_friendly_error(client):
    client.post("/api/collections", json={"name": "пустая"})
    with client.stream(
        "POST", "/api/analyze", json={"collection": "пустая", "checks": []}
    ) as response:
        events = collect_sse(response)
    assert "error" in events
    assert "hint" in events["error"][0]
    assert "Документы" in events["error"][0]["hint"]
