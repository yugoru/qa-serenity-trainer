"""Тесты дополнений workbench: стоимость, генераторы, CLI, MCP, OTel, лоадеры.

Всё на FakeLLM и FakeEmbedder - без сети, моделей и ключей.
"""

import asyncio
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.core.settings import AppPaths, Secrets, env_overrides
from backend.app.main import create_app
from backend.app.services.container import ServiceContainer
from backend.app.services.pricing import PriceTable
from tests.test_api import PAYMENTS_MD, upload_and_index

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def container(tmp_path):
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
        eval_dir=ROOT / "eval",
        generators_dir=ROOT / "generators",
        prices_file=ROOT / "config" / "prices.yaml",
    )
    return ServiceContainer(paths=paths, secrets=Secrets(_env_file=None))


@pytest.fixture
def client(container):
    with TestClient(create_app(container)) as test_client:
        yield test_client


@pytest.fixture
def indexed(client):
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    return client


# ── стоимость ────────────────────────────────────────────────────────


def test_price_table_known_unknown_and_local(tmp_path):
    table = PriceTable.load(ROOT / "config" / "prices.yaml")
    assert table.cost("openai", "gpt-4o-mini", 1_000_000, 0) == pytest.approx(0.15)
    assert table.cost("openai", "gpt-4o-mini", 0, 1_000_000) == pytest.approx(0.60)
    # шаблон с *
    assert table.cost("openrouter", "deepseek/deepseek-chat-v3", 1_000_000, 0) is not None
    # нет в таблице - цена неизвестна, а не ноль
    assert table.cost("openai", "no-such-model", 10, 10) is None
    # локальные провайдеры бесплатны целиком
    assert table.cost("ollama", "qwen2.5:7b-instruct", 10_000, 10_000) == 0


def test_ask_trace_has_tokens_cost_and_source_path(indexed):
    body = indexed.post("/api/ask", json={"question": "Через какой шлюз идёт оплата?",
                                          "stream": False}).json()
    assert body["usage"]["prompt_tokens"] > 0
    assert body["usage"]["cost_usd"] == 0  # fake - бесплатный провайдер
    assert body["usage"]["provider"] == "fake"
    assert body["refused"] is False

    trace = indexed.get(f"/api/traces/{body['trace_id']}").json()
    assert trace["question"].startswith("Через какой шлюз")
    assert trace["final_prompt"] and trace["answer"]
    assert trace["chunks"][0]["source_path"] == "payments.md"
    assert trace["usage"]["cost_usd"] == 0
    # старый путь тоже работает
    assert indexed.get(f"/api/trace/{body['trace_id']}").status_code == 200


def test_refused_flag_for_trap_question(indexed):
    body = indexed.post("/api/ask", json={"question": "Какова масса Юпитера?",
                                          "stream": False}).json()
    assert body["refused"] is True


def test_get_chunk_endpoint(indexed):
    hit = indexed.post("/api/search", json={"query": "PayFlow"}).json()["results"][0]
    chunk = indexed.get(f"/api/chunks/{hit['chunk_id']}").json()
    assert chunk["text"] == hit["text"]
    assert indexed.get("/api/chunks/nope").status_code == 404


def test_env_overrides_llm_and_embeddings():
    result = env_overrides({"LLM_PROVIDER": "deepseek", "EMBEDDINGS_PROVIDER": "fake"})
    assert result["llm"] == {"provider": "deepseek", "model": "deepseek-flash"}
    assert result["embeddings"] == {"provider": "fake"}
    assert env_overrides({"LLM_PROVIDER": "openrouter", "LLM_MODEL": "x/y"})["llm"]["model"] \
        == "x/y"
    with pytest.raises(ValueError):
        env_overrides({"LLM_PROVIDER": "nope"})


# ── генераторы ───────────────────────────────────────────────────────


def test_generators_registry_lists_all(client):
    generators = {g["id"]: g for g in client.get("/api/generators").json()}
    assert {"test_cases", "test_data", "checklist", "bug_report", "doc_review"} <= set(generators)
    assert generators["doc_review"]["type"] == "doc_analysis"
    assert generators["bug_report"]["use_docs"] is False


def test_generator_runs_on_fake_llm(client):
    result = client.post("/api/generators/checklist/run", json={
        "values": {"feature": "Оплата заказа картой"}, "stream": False,
    }).json()
    assert result["output"]
    assert result["trace_id"]
    trace = client.get(f"/api/traces/{result['trace_id']}").json()
    assert trace["kind"] == "generate"
    assert "Оплата заказа картой" in trace["final_prompt"]


def test_generator_with_docs_adds_context_and_citations(indexed):
    result = indexed.post("/api/generators/test_cases/run", json={
        "values": {"requirement": "Оплата картой через шлюз PayFlow"},
        "use_docs": True, "stream": False,
    }).json()
    assert result["notices"] and "Контекст из базы знаний" in result["notices"][0]
    trace = indexed.get(f"/api/traces/{result['trace_id']}").json()
    assert "Фрагменты документов продукта" in trace["final_prompt"]
    assert trace["chunks"]
    assert result["citations"]


def test_generator_validation_and_unknown(client):
    response = client.post("/api/generators/checklist/run",
                           json={"values": {}, "stream": False})
    assert response.status_code == 400
    assert "обязательные" in response.json()["error"]
    response = client.post("/api/generators/nope/run", json={"stream": False})
    assert response.status_code == 400  # ошибка приходит событием error


def test_doc_review_generator(indexed):
    result = indexed.post("/api/generators/doc_review/run", json={
        "values": {"collection": "default", "checks": ["contradictions"]},
        "stream": False,
    }).json()
    assert result["output"]
    assert indexed.get(f"/api/traces/{result['trace_id']}").json()["kind"] == "analysis"


# ── CLI ──────────────────────────────────────────────────────────────


@pytest.fixture
def cli(client, monkeypatch):
    """CLI, у которого HTTP-клиент - TestClient приложения."""
    from knowledge_cli import client as client_module
    from knowledge_cli import main as cli_main

    class _Client(client_module.KnowledgeClient):
        def __init__(self, *args, **kwargs):
            self.base_url = "http://testserver"
            self._http = client

        def close(self):
            pass

    monkeypatch.setattr(cli_main, "KnowledgeClient", _Client)
    return cli_main.main


def test_cli_ingest_search_ask_batch_trace(cli, tmp_path, capsys):
    docs = tmp_path / "docs"
    (docs / "pages").mkdir(parents=True)
    (docs / "pages" / "payments.md").write_bytes(PAYMENTS_MD)
    (docs / ".hidden.md").write_text("скрытый", encoding="utf-8")
    assert cli(["ingest", str(docs), "--collection", "demo"]) == 0
    out = capsys.readouterr().out
    assert "новых: 1" in out and "проиндексировано: 1" in out

    assert cli(["search", "PayFlow", "--collection", "demo"]) == 0
    assert "pages/payments.md" in capsys.readouterr().out

    questions = tmp_path / "questions.json"
    questions.write_text(json.dumps([
        {"id": "q1", "question": "Через какой шлюз идёт оплата?"},
        {"id": "q2", "question": "Какова масса Юпитера?"},
    ], ensure_ascii=False), encoding="utf-8")
    answers_path = tmp_path / "answers.json"
    assert cli(["ask", "--batch", str(questions), "--out", str(answers_path)]) == 0
    answers = json.loads(answers_path.read_text(encoding="utf-8"))
    assert [a["id"] for a in answers] == ["q1", "q2"]
    assert set(answers[0]) == {"id", "answer", "refused", "trace_id"}
    assert answers[0]["refused"] is False and answers[1]["refused"] is True

    trace_path = tmp_path / "trace.json"
    assert cli(["trace", "export", answers[0]["trace_id"], "--format", "json",
                "--out", str(trace_path)]) == 0
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    assert trace["chunks"][0]["source_path"] == "pages/payments.md"
    assert trace["final_prompt"] and trace["answer"]


def test_cli_eval_and_generate(cli, client, tmp_path, capsys):
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    dataset = tmp_path / "mini.yaml"
    dataset.write_text(
        "cases:\n  - id: m1\n    question: Через какой шлюз идёт оплата?\n"
        "    expected_keywords: [PayFlow]\n  - id: m2\n"
        "    question: Какова масса Юпитера?\n    must_refuse: true\n",
        encoding="utf-8",
    )
    assert cli(["eval", str(dataset), "--out", str(tmp_path / "report.md")]) == 0
    out = capsys.readouterr().out
    assert "retrieval hit rate" in out and "стоимость прогона" in out
    assert "Стоимость прогона" in (tmp_path / "report.md").read_text(encoding="utf-8")

    req = tmp_path / "req.md"
    req.write_text("Оплата картой через PayFlow", encoding="utf-8")
    assert cli(["generate", "test_cases", "--set", f"requirement=@{req}", "--use-docs"]) == 0
    assert cli(["generate", "list"]) == 0
    assert "doc_review" in capsys.readouterr().out


# ── MCP ──────────────────────────────────────────────────────────────


def test_mcp_tools_in_memory(indexed, monkeypatch):
    from mcp import Client

    from knowledge_cli import client as client_module
    from knowledge_cli import mcp_server

    knowledge = client_module.KnowledgeClient.__new__(client_module.KnowledgeClient)
    knowledge.base_url = "http://testserver"
    knowledge._http = indexed
    monkeypatch.setattr(mcp_server, "_client", knowledge)

    async def scenario():
        async with Client(mcp_server.mcp) as session:
            names = {tool.name for tool in (await session.list_tools()).tools}
            assert names == {"search_docs", "get_chunk", "list_collections"}
            found = await session.call_tool("search_docs", {"query": "PayFlow", "top_k": 3})
            assert not found.is_error
            hits = found.structured_content["results"]
            assert hits[0]["source_path"] == "payments.md"
            chunk = await session.call_tool("get_chunk", {"chunk_id": hits[0]["chunk_id"]})
            assert "PayFlow" in chunk.structured_content["text"]
            collections = await session.call_tool("list_collections", {})
            assert collections.structured_content["collections"][0]["name"] == "default"

    asyncio.run(scenario())


# ── OpenTelemetry ────────────────────────────────────────────────────


def test_otel_export_uses_genai_conventions(indexed, container):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from backend.app.services.otel import OTelExporter

    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(memory))
    container.traces.exporter = OTelExporter(provider.get_tracer("test"))

    indexed.post("/api/ask", json={"question": "Через какой шлюз идёт оплата?",
                                   "stream": False})
    spans = {span.name: span for span in memory.get_finished_spans()}
    chat_name = next(name for name in spans if name.startswith("chat "))
    assert "ask" in spans and "retrieval" in spans
    chat = spans[chat_name].attributes
    assert chat["gen_ai.operation.name"] == "chat"
    assert chat["gen_ai.provider.name"] == "fake"
    assert chat["gen_ai.usage.input_tokens"] > 0
    # содержимое промптов по умолчанию не экспортируется
    assert "gen_ai.input.messages" not in chat
    assert spans["retrieval"].attributes["gen_ai.operation.name"] == "retrieval"
    assert chat_name == f"chat {chat['gen_ai.request.model']}"
    assert spans[chat_name].parent.span_id == spans["ask"].context.span_id


def test_otel_disabled_by_default(monkeypatch):
    from backend.app.services.otel import build_exporter

    monkeypatch.delenv("OTEL_ENABLED", raising=False)
    assert build_exporter() is None


# ── лоадеры без OCR ──────────────────────────────────────────────────


def _docx(text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>",
        )
    return buffer.getvalue()


def test_docx_indexed_without_docling(client):
    upload_and_index(client, "spec.docx", _docx("Возврат возможен в течение 30 дней"))
    hits = client.post("/api/search", json={"query": "возврат 30 дней"}).json()["results"]
    assert hits and "30 дней" in hits[0]["text"]


def test_scan_pdf_without_ocr_gives_hint(client):
    import fitz

    from backend.app.services.loaders.docling_loader import docling_available

    if docling_available():
        pytest.skip("установлен extra ocr")
    pdf = fitz.open()
    pdf.new_page()
    content = pdf.tobytes()
    response = client.post("/api/documents",
                           files=[("files", ("scan.pdf", content, "application/pdf"))])
    assert response.status_code == 200
    task = client.post("/api/index", json={"all": True}).json()["task_id"]
    import time

    for _ in range(200):
        progress = client.get(f"/api/index/{task}").json()
        if progress["status"] in ("done", "error"):
            break
        time.sleep(0.05)
    file = progress["files"][0]
    assert file["status"] == "error"
    assert "OCR" in file["error"]


def test_autoload_fills_empty_base_once(container, monkeypatch, tmp_path):
    import time

    from backend.app.services.autoload import autoload

    docs = tmp_path / "docs"
    (docs / "pages").mkdir(parents=True)
    (docs / "pages" / "payments.md").write_bytes(PAYMENTS_MD)
    monkeypatch.setenv("KNOWLEDGE_AUTOLOAD_DIR", str(docs))
    task_id = autoload(container)
    assert task_id
    for _ in range(200):
        if container.ingestion.progress(task_id)["status"] in ("done", "error"):
            break
        time.sleep(0.05)
    names = [d["filename"] for d in container.documents.list_documents("serenity")]
    assert names == ["pages/payments.md"]
    assert autoload(container) is None  # база не пуста - повторно не грузим


def test_citations_accept_number_lists():
    from backend.app.services.chat import extract_citations

    hits = [{"chunk_id": f"c{i}", "doc_id": "d", "filename": "f", "text": "t", "score": 0.1}
            for i in range(4)]
    numbers = [c["number"] for c in extract_citations("блокировка [2, 4], см. [1][3]", hits)]
    assert numbers == [1, 2, 3, 4]
