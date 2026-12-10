"""eval --repeat, параметры генерации в трейсе и сравнение отчётов (на фейках)."""

import json

from knowledge_cli.compare import compare_reports
from tests.test_api import upload_and_index
from tests.test_workbench import PAYMENTS_MD, cli, client, container  # noqa: F401

CASES = [
    {"id": "m1", "question": "Через какой шлюз идёт оплата?",
     "expected_keywords": ["PayFlow"]},
    {"id": "m2", "question": "Какова масса Юпитера?", "must_refuse": True},
]


def test_trace_and_settings_have_generation_params(client):  # noqa: F811
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    report = client.post("/api/eval/run", json={"cases": CASES, "dataset_name": "t"}).json()
    settings = report["settings"]
    assert settings["temperature"] == 0.0 and settings["max_tokens"] == 1024
    assert settings["repeat"] == 1 and len(settings["prompt_hash"]) == 12
    trace = client.get(f"/api/traces/{report['rows'][0]['trace_id']}").json()
    for key in ("temperature", "max_tokens", "llm_model", "prompt_hash"):
        assert key in trace["params"]
    assert trace["params"]["prompt_hash"] == settings["prompt_hash"]


def test_repeat_reports_pass_rate_and_chunk_sets(client, container):  # noqa: F811
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    llm = container.get_llm()
    original = llm._answer
    state = {"n": 0}

    def flicker(messages):
        state["n"] += 1
        # у первого вопроса каждый второй ответ без ключевого слова
        if "шлюз" in messages[-1]["content"].split("Вопрос:")[-1] and state["n"] % 2 == 0:
            return "Не знаю [1]"
        return original(messages)

    llm._answer = flicker
    report = client.post(
        "/api/eval/run", json={"cases": CASES, "dataset_name": "t", "repeat": 4}
    ).json()
    assert report["settings"]["repeat"] == 4
    unstable, stable = report["rows"]
    assert 0 < unstable["pass_rate"] < 1
    assert unstable["passed"] is False
    assert len(unstable["runs"]) == 4
    assert len({r["trace_id"] for r in unstable["runs"]}) == 4
    assert {r["passed"] for r in unstable["runs"]} == {True, False}
    assert unstable["distinct_chunk_sets"] == 1
    assert stable["pass_rate"] == 1.0


def test_cli_repeat_prints_unstable_and_writes_json(cli, client, container, tmp_path,  # noqa: F811
                                                    capsys):
    upload_and_index(client, "payments.md", PAYMENTS_MD)
    llm = container.get_llm()
    original = llm._answer
    calls = {"n": 0}

    def flicker(messages):
        calls["n"] += 1
        return "Не знаю [1]" if calls["n"] % 2 == 0 else original(messages)

    llm._answer = flicker
    dataset = tmp_path / "mini.yaml"
    dataset.write_text("cases:\n  - id: m1\n    question: Через какой шлюз идёт оплата?\n"
                       "    expected_keywords: [PayFlow]\n", encoding="utf-8")
    out = tmp_path / "r.json"
    assert cli(["eval", str(dataset), "--repeat", "4", "--json", "--out", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["rows"][0]["repeat"] == 4
    assert cli(["eval", str(dataset), "--repeat", "4"]) == 0
    assert "нестабилен" in capsys.readouterr().out


def _report(passed: dict[str, bool], rate: float, **settings):
    return {
        "settings": {"top_k": 5, "llm_model": "m", **settings},
        "summary": {"passed_rate": rate, "retrieval_hit_rate": 1.0, "avg_latency_ms": 10},
        "rows": [{"case_id": c, "passed": p} for c, p in passed.items()],
    }


def test_compare_reports_broken_fixed_and_threshold():
    before = _report({"a": True, "b": False, "c": True}, 0.67)
    after = _report({"a": False, "b": True, "c": True}, 0.60, top_k=3)
    result = compare_reports(before, after, max_drop=0.05)
    assert result["broken"] == ["a"] and result["fixed"] == ["b"]
    assert result["settings_changed"] == {"top_k": (5, 3)}
    assert result["regressed"] is True
    assert compare_reports(before, after, max_drop=0.1)["regressed"] is False


def test_cli_compare_exit_code(cli, tmp_path, capsys):  # noqa: F811
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(_report({"a": True}, 1.0)), encoding="utf-8")
    b.write_text(json.dumps(_report({"a": False}, 0.0, top_k=1)), encoding="utf-8")
    assert cli(["eval", "compare", str(a), str(b)]) == 1
    out = capsys.readouterr().out
    assert "сломались: a" in out and "top_k: 5 -> 1" in out
    assert cli(["eval", "compare", str(a), str(a)]) == 0
    assert cli(["eval", "compare", str(a), str(b), "--max-drop", "1.0"]) == 0
    assert cli(["eval", "compare", str(a)]) == 2
