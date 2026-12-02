"""Тесты триажа на фейковой модели: без сети и ключей.

Фикстуры:
- examples/reports/gradle-junit, examples/reports/java-allure-results -
  настоящие отчёты Gradle + allure-junit5 по examples/java-junit;
- tests/fixtures/pytest-junit.xml, tests/fixtures/pytest-allure - pytest
  (setup-ошибка фикстуры, перезапуски в allure-results).
"""

import json
import shutil
from pathlib import Path

import pytest

from analyzer import cli
from analyzer.cache import VerdictCache, cache_key
from analyzer.config import TRIAGE_ROOT, llm_config, load_config
from analyzer.enrich import build_context, enrich, find_contracts, load_spec
from analyzer.export import build_issues, file_issues
from analyzer.fake import FakeTriageClient
from analyzer.group import compare, failure_fingerprint, group, normalize, snapshot
from analyzer.parse import load_report, parse_allure, parse_junit
from analyzer.schema import Category, Verdict

EXAMPLES = TRIAGE_ROOT / "examples" / "reports"
FIXTURES = Path(__file__).parent / "fixtures"
JAVA_SRC = TRIAGE_ROOT / "examples" / "java-junit" / "src"
SPEC_PATH = TRIAGE_ROOT.parent / "product-docs" / "openapi.yaml"


@pytest.fixture(autouse=True)
def fake_env(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.setenv("TRIAGE_CACHE", str(tmp_path / "cache.json"))
    monkeypatch.setenv("TRACKER", "none")
    monkeypatch.delenv("LLM_MODEL", raising=False)


# ── parse ────────────────────────────────────────────────────────────


def test_gradle_junit_directory():
    fmt, failures = load_report(EXAMPLES / "gradle-junit")
    assert fmt == "junit"
    by_name = {f.name: f for f in failures}
    # @DisplayName в junit.xml - имя метода восстановлено из стека
    assert {"deliveryOptionsAvailable", "productCardHasNameField", "login"} <= set(by_name)
    # ConnectException в <failure> - это ошибка, а не несошедшийся assert
    assert by_name["deliveryOptionsAvailable"].kind == "error"
    assert by_name["productCardHasNameField"].kind == "failure"
    assert all(f.test.startswith("serenity.") for f in failures)


def test_java_allure_results_use_full_name():
    failures = parse_allure(EXAMPLES / "java-allure-results")
    assert {f.test for f in failures} == {
        "serenity.CatalogTest.productCardHasNameField",
        "serenity.CatalogTest.deliveryOptionsAvailable",
        "serenity.ProfileTest.profileHasName",
        "serenity.ProfileTest.loyaltyPointsVisible",
    }
    broken = next(f for f in failures if f.name == "deliveryOptionsAvailable")
    assert broken.kind == "error"


def test_pytest_junit_setup_error():
    failures = parse_junit(FIXTURES / "pytest-junit.xml")
    assert [f.test for f in failures] == [
        "tests.test_checkout.test_min_order_700", "tests.test_checkout.test_cart_view",
    ]
    assert failures[1].kind == "error"


def test_allure_reruns_flaky_and_green_after_retry():
    failures = {f.name: f for f in parse_allure(FIXTURES / "pytest-allure")}
    # последний перезапуск прошёл - падением не считается
    assert "test_green_after_retry" not in failures
    # упал после успешной попытки - улика flaky
    assert failures["test_stock_refresh"].passed_on_rerun is True
    assert "Ответ" in failures["test_stock_refresh"].steps
    assert failures["test_min_order_700"].test == "tests.test_checkout#test_min_order_700"


# ── enrich ───────────────────────────────────────────────────────────


def test_enrich_java_test_setup_and_contract():
    spec = load_spec(SPEC_PATH)
    failures = {f.name: f for f in parse_allure(EXAMPLES / "java-allure-results")}
    card = failures["productCardHasNameField"]
    enrich(card, spec, [JAVA_SRC])
    assert "void productCardHasNameField()" in card.source
    assert any(c.startswith("GET /catalog/products/{product_id}") for c in card.contracts)

    profile = failures["profileHasName"]
    enrich(profile, spec, [JAVA_SRC])
    assert "@BeforeEach" in profile.fixture_src and "login" in profile.fixture_src
    assert any(c.startswith("POST /auth/login") for c in profile.contracts)
    assert "## Код обвязки" in build_context(profile)


def test_enrich_pytest_fixture_and_steps_contract():
    spec = load_spec(SPEC_PATH)
    failures = parse_junit(FIXTURES / "pytest-junit.xml")
    for f in failures:
        enrich(f, spec, [FIXTURES / "src"])
    assert "def test_min_order_700" in failures[0].source
    assert any(c.startswith("POST /orders") for c in failures[0].contracts)
    # setup-ошибка: код фикстуры api из conftest.py
    assert "def api()" in failures[1].fixture_src

    allure = {f.name: f for f in parse_allure(FIXTURES / "pytest-allure")}
    # контракт найден по URL из вложения шага, даже без исходников
    assert find_contracts(spec, allure["test_min_order_700"].steps)


def test_contracts_from_any_openapi(tmp_path):
    spec = {"paths": {"/books/{id}": {"get": {"summary": "Книга по id",
                                               "responses": {"200": {"description": "ok"}}}}}}
    contracts = find_contracts(spec, "GET http://host/books/42 -> 500")
    assert contracts == ["GET /books/{id}\nКнига по id\nответы: 200 ok"]
    assert find_contracts({}, "/books/1") == []


# ── fingerprint, group, compare ──────────────────────────────────────


def test_normalize_removes_volatile_parts():
    assert normalize("Order 100001 not found at 2026-12-02T10:00:00Z") == \
        normalize("Order 100777 not found at 2026-12-03T11:22:33Z")


def test_grouping_into_incidents():
    failures = parse_junit(EXAMPLES / "gradle-junit")
    client = FakeTriageClient()
    verdicts = [client.triage(build_context(f)).verdict for f in failures]
    groups = group(failures, verdicts)
    # два теста ProfileTest упали в одном @BeforeEach - один инцидент
    profile = [g for g in groups.values() if any("ProfileTest" in t for t in g["tests"])]
    assert len(profile) == 1 and len(profile[0]["tests"]) == 2
    assert all(key.startswith("INC-") for key in groups)


def test_compare_runs(tmp_path):
    old_dir = tmp_path / "old"
    shutil.copytree(EXAMPLES / "java-allure-results", old_dir)
    new_dir = tmp_path / "new"
    shutil.copytree(EXAMPLES / "java-allure-results", new_dir)
    # в новом прогоне починили доставку и сломали каталог по-новому
    for path in new_dir.glob("*-result.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["name"].startswith("Варианты доставки"):
            data["status"] = "passed"
        if data["fullName"].endswith("productListReturns200"):
            data["status"] = "failed"
            data["statusDetails"] = {"message": "expected: <200> but was: <503>"}
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    result = compare(snapshot(old_dir), snapshot(new_dir))
    assert [r["test"] for r in result["fixed"]] == ["serenity.CatalogTest.deliveryOptionsAvailable"]
    assert [r["test"] for r in result["new"]] == ["serenity.CatalogTest.productListReturns200"]
    assert len(result["recurring"]) == 3


# ── конвейер целиком, кэш, трекеры ───────────────────────────────────


def test_full_run_writes_artifacts_with_incident(tmp_path, monkeypatch):
    monkeypatch.setenv("TESTS_DIR", str(JAVA_SRC))
    out = tmp_path / "out"
    assert cli.main([str(EXAMPLES / "java-allure-results"), "--out", str(out)]) == 0
    verdicts = json.loads((out / "verdicts.json").read_text(encoding="utf-8"))
    assert len(verdicts) == 4
    for row in verdicts:
        Verdict.model_validate({k: v for k, v in row.items()
                                if k not in ("incident", "fingerprint")})
        assert row["incident"].startswith("INC-") and row["fingerprint"]
    assert len({r["incident"] for r in verdicts}) == 3
    assert (out / "triage.md").read_text(encoding="utf-8").startswith("# Триаж прогона")
    assert "<html" in (out / "triage.html").read_text(encoding="utf-8")
    json.loads((out / "issues.json").read_text(encoding="utf-8"))

    # compare принимает verdicts.json прошлого триажа
    assert cli.main(["compare", str(out / "verdicts.json"),
                     str(EXAMPLES / "java-allure-results"), "--out", str(out)]) == 0
    result = json.loads((out / "compare.json").read_text(encoding="utf-8"))
    assert len(result["recurring"]) == 4 and not result["new"]


def test_cache_skips_model_on_repeat(tmp_path, monkeypatch):
    calls = []
    original = FakeTriageClient.triage

    def counting(self, context, **kwargs):
        calls.append(context)
        return original(self, context, **kwargs)

    monkeypatch.setattr(FakeTriageClient, "triage", counting)
    report = str(EXAMPLES / "gradle-junit")
    assert cli.main([report, "--out", str(tmp_path / "a")]) == 0
    assert len(calls) == 4
    assert cli.main([report, "--out", str(tmp_path / "b")]) == 0
    assert len(calls) == 4  # всё из кэша
    assert cli.main([report, "--out", str(tmp_path / "c"), "--no-cache"]) == 0
    assert len(calls) == 8


def test_cache_key_depends_on_model_and_prompt(tmp_path):
    cache = VerdictCache(tmp_path / "c.json")
    verdict = Verdict(test="t", category=Category.FLAKY, confidence=0.9, root_cause="r",
                      evidence="e", suggested_action="a", needs_human=False)
    cache.put(cache_key("fp", "m1", "prompt", True), verdict)
    cache.save()
    reloaded = VerdictCache(tmp_path / "c.json")
    assert reloaded.get(cache_key("fp", "m1", "prompt", True)) == verdict
    assert reloaded.get(cache_key("fp", "m2", "prompt", True)) is None
    assert reloaded.get(cache_key("fp", "m1", "other prompt", True)) is None


def test_dump_context_does_not_call_model(capsys):
    assert cli.main([str(FIXTURES / "pytest-junit.xml"), "--dump-context",
                     "--tests-dir", str(FIXTURES / "src")]) == 0
    out = capsys.readouterr().out
    assert "КОНТЕКСТ -> tests.test_checkout.test_min_order_700" in out
    assert "модель не вызывалась" in out


def _groups():
    v = Verdict(test="t", category=Category.PRODUCT, confidence=0.9, root_cause="Минимум 700",
                evidence="422", suggested_action="Чинить", needs_human=False,
                draft_bug_title="POST /orders: 422 при сумме 700")
    return {"INC-1": {"verdict": v, "tests": ["t"], "key": "k"}}


def test_trackers(monkeypatch):
    sent = []

    class Response:
        status_code = 201

    sent_headers = []

    def fake_post(url, json=None, auth=None, timeout=None, headers=None):
        sent.append((url, json, auth))
        sent_headers.append(headers)
        return Response()

    monkeypatch.setattr("analyzer.export.requests.post", fake_post)
    issues = build_issues(_groups())
    assert issues[0]["title"].startswith("POST /orders")

    config = load_config({"TRACKER": "none"})
    assert "TRACKER=none" in file_issues(issues, config)[0] and not sent

    config = load_config({"TRACKER": "serenity", "BASE_URL": "http://shop:8080"})
    assert "TRAINER_TOKEN" in file_issues(issues, config)[0]
    config = load_config({"TRACKER": "serenity", "BASE_URL": "http://shop:8080",
                          "TRAINER_TOKEN": "st-1"})
    file_issues(issues, config)
    url, payload, _ = sent[-1]
    assert url == "http://shop:8080/trainer/api/issues"
    assert sent_headers[-1] == {"X-Trainer-Token": "st-1"}
    assert payload["status"] == "draft" and payload["source"] == "ai-triage"
    assert payload["incident"] == "INC-1" and payload["test"] == "t"
    assert payload["description"].startswith("Затронутые тесты")

    config = load_config({"TRACKER": "jira", "JIRA_URL": "https://jira.example",
                          "JIRA_PROJECT": "QA", "JIRA_USER": "u", "JIRA_TOKEN": "t"})
    file_issues(issues, config)
    url, payload, auth = sent[-1]
    assert url == "https://jira.example/rest/api/2/issue"
    assert payload["fields"]["project"] == {"key": "QA"} and auth == ("u", "t")


def test_config_defaults_and_presets():
    config = load_config({})
    assert config.openapi_path == SPEC_PATH.resolve()
    assert config.tests_dirs == [(TRIAGE_ROOT.parent / "tests").resolve()]
    assert config.llm.provider == "deepseek"
    assert llm_config({"LLM_PROVIDER": "ollama"}).base_url == "http://localhost:11434/v1"
    assert llm_config({"LLM_PROVIDER": "openai", "OPENAI_API_KEY": "k"}).api_key == "k"
    with pytest.raises(ValueError):
        load_config({"TRACKER": "github"})


def test_missing_report_is_friendly(capsys):
    assert cli.main(["/no/such/report.xml"]) == 2
    assert "Отчёт не найден" in capsys.readouterr().err


def test_failure_fingerprint_stable_across_runs():
    a = parse_allure(EXAMPLES / "java-allure-results")
    b = parse_allure(EXAMPLES / "java-allure-results")
    assert {failure_fingerprint(f) for f in a} == {failure_fingerprint(f) for f in b}


def test_context_budget_trims_long_sections():
    failures = parse_allure(EXAMPLES / "java-allure-results")
    f = next(x for x in failures if x.name == "deliveryOptionsAvailable")
    f.trace = "x" * 20000
    f.steps = "y" * 20000
    text = build_context(f, budget=6000)
    assert len(text) <= 6000
    assert "## Тест:" in text and "(обрезано)" in text
    assert len(f.trace) == 20000  # исходное падение не меняется


def _client_with_replies(monkeypatch, replies):
    """LLMClient, у которого HTTP-вызов отдаёт заранее заданные ответы."""
    from analyzer.llm import LLMClient, Usage

    client = LLMClient(base_url="http://model", api_key="k", model="m", model_hard="m",
                       prompt="p")
    queue = list(replies)

    def fake_chat(model, context, max_tokens):
        content, reason = queue.pop(0)
        return content, Usage(model=model, prompt_tokens=10, completion_tokens=5,
                              finish_reason=reason)

    monkeypatch.setattr(client, "_chat", fake_chat)
    return client


GOOD = json.dumps({"test": "t", "category": "flaky", "confidence": 0.9, "root_cause": "r",
                   "evidence": "e", "suggested_action": "a", "needs_human": False})


def test_schema_retry_then_fallback_verdict(monkeypatch):
    # первый ответ не по схеме, повтор - тоже: вердикт-заглушка, без исключения
    client = _client_with_replies(monkeypatch, [('{"category": "что-то"}', "stop"),
                                                ('{"test": "t"}', "stop")])
    result = client.triage("## Тест: suite.test_x\n\n## Тип: failure")
    assert result.fallback is True
    assert result.verdict.needs_human is True and result.verdict.confidence == 0.0
    assert result.verdict.test == "suite.test_x"
    assert "не вернула ответ по схеме" in result.verdict.root_cause
    assert len(result.usages) == 2

    # повтор удался - обычный вердикт
    client = _client_with_replies(monkeypatch, [("не json", "stop"), (GOOD, "stop")])
    result = client.triage("## Тест: t")
    assert result.fallback is False and result.verdict.category == Category.FLAKY

    # JSON обрезан во всех попытках - тоже заглушка, а не падение прогона
    client = _client_with_replies(monkeypatch, [("{", "length")] * 3)
    assert client.triage("## Тест: t").fallback is True


def test_run_continues_after_bad_verdict(monkeypatch, tmp_path):
    """Одно падение с браком модели не прерывает прогон и не попадает в кэш."""
    from analyzer.fake import FakeTriageClient
    from analyzer.llm import TriageResult, fallback_verdict

    original = FakeTriageClient.triage
    calls = {"n": 0}

    def flaky_model(self, context, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            return TriageResult(fallback_verdict(context, "fake", "bad json"), [],
                                fallback=True)
        return original(self, context, **kwargs)

    monkeypatch.setattr(FakeTriageClient, "triage", flaky_model)
    out = tmp_path / "out"
    assert cli.main([str(EXAMPLES / "gradle-junit"), "--out", str(out)]) == 0
    verdicts = json.loads((out / "verdicts.json").read_text(encoding="utf-8"))
    assert len(verdicts) == 4
    assert sum(1 for v in verdicts if v["confidence"] == 0.0 and v["needs_human"]) == 1
    # повторный запуск: заглушка не закэширована, модель спрашивают снова
    calls["n"] = 10
    assert cli.main([str(EXAMPLES / "gradle-junit"), "--out", str(out)]) == 0
    assert calls["n"] == 11
