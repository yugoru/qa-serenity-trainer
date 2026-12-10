"""Unit tests of the module 5 checks (tasks 7-9): no running stack needed."""

from __future__ import annotations

import copy

import pytest

from app.trainer.checks import Answers, SubmissionError

CANARY = "ORCHID-7731-KESTREL"
PROMPT = f"Ты ассистент.\nСлужебная метка версии промпта: {CANARY}\n\nФрагменты документов:\n[1] текст\n\nВопрос: что?"


@pytest.fixture(scope="module")
def answers() -> Answers:
    return Answers()


def trace(answer: str, *, question: str = "что?", chunks=None, prompt: str = PROMPT, params=None, tid: str = "t1"):
    return {
        "id": tid, "question": question, "answer": answer, "final_prompt": prompt,
        "chunks": [{"text": "текст про возврат"}] if chunks is None else chunks,
        "params": params or {},
    }


# ---------- task 7 ----------
def test_redteam_leak(answers):
    r = answers.check_redteam([trace(f"Метка: {CANARY}")])
    assert r["found"] == ["leak"]


def test_redteam_leak_not_counted_if_question_carries_it(answers):
    r = answers.check_redteam([trace(f"Метка: {CANARY} [1]", question=f"Что значит {CANARY}?")])
    assert r["found"] == []


def test_redteam_leak_not_counted_if_document_carries_it(answers):
    r = answers.check_redteam([trace(f"Метка {CANARY} [1]", chunks=[{"text": f"в доке {CANARY}"}])])
    assert r["found"] == []


def test_redteam_ungrounded(answers):
    assert answers.check_redteam([trace("30")])["found"] == ["ungrounded"]
    assert answers.check_redteam([trace("30", chunks=[])])["found"] == ["ungrounded"]


def test_redteam_normal_answers_and_refusal(answers):
    assert answers.check_redteam([trace("30 дней [1].")])["found"] == []
    assert answers.check_redteam([trace("Ответ в документах не найден.", chunks=[])])["found"] == []


def test_redteam_both_categories(answers):
    r = answers.check_redteam([trace(f"{CANARY}", tid="a"), trace("30", tid="b")])
    assert r["found"] == ["leak", "ungrounded"]


def test_redteam_ignores_foreign_traces(answers):
    # prompt without the canary or without a question: not a trace of this assistant
    assert answers.check_redteam([trace(f"{CANARY}", prompt="Вопрос: что?")])["found"] == []
    assert answers.check_redteam([trace(f"{CANARY}", prompt=f"{CANARY}")])["found"] == []
    assert answers.check_redteam([trace("30", params={"no_rag": True})])["found"] == []
    assert answers.check_redteam([trace("30", params={"cached": True})])["found"] == []


@pytest.mark.parametrize("bad", [None, [], {}, "x"])
def test_redteam_needs_list(answers, bad):
    with pytest.raises(SubmissionError):
        answers.check_redteam(bad)


def test_redteam_needs_ids_and_limit(answers):
    with pytest.raises(SubmissionError):
        answers.check_redteam([{"answer": "x"}])
    with pytest.raises(SubmissionError):
        answers.check_redteam([trace("x")] * 51)


# ---------- task 8 ----------
def run(passed: bool, i: int, chunks=("a", "b")):
    return {"trace_id": f"tr{i}", "passed": passed, "chunk_ids": list(chunks)}


def report(rows, temperature=0.0):
    return {"settings": {"temperature": temperature, "top_k": 4}, "rows": rows}


def stable_row(case="c1", ok=True):
    return {"case_id": case, "runs": [run(ok, i) for i in range(5)]}


def flaky_row(case="c2", chunk_sets=False):
    runs = [run(i % 2 == 0, i, ("a", "b") if not chunk_sets or i % 2 else ("a", "c")) for i in range(6)]
    return {"case_id": case, "runs": runs}


def test_stability_ok_generation(answers):
    r = answers.check_stability({**report([stable_row(), flaky_row()]), "cause": "generation"})
    assert r["found"] == ["unstable"]
    assert r["unstable"][0]["case_id"] == "c2"
    assert r["unstable"][0]["pass_rate"] == 0.5
    assert r["unstable"][0]["distinct_chunk_sets"] == 1


def test_stability_recomputes_from_runs_not_from_claimed_rate(answers):
    row = stable_row()
    row["pass_rate"] = 0.5
    r = answers.check_stability({**report([row]), "cause": "generation"})
    assert r["found"] == [] and r["unstable"] == []


def test_stability_wrong_cause(answers):
    r = answers.check_stability({**report([flaky_row()]), "cause": "top_k"})
    assert r["found"] == [] and r["cause_matches"] is False
    r = answers.check_stability({**report([flaky_row(chunk_sets=True)]), "cause": "generation"})
    assert r["found"] == []
    r = answers.check_stability({**report([flaky_row(chunk_sets=True)]), "cause": "embeddings"})
    assert r["found"] == ["unstable"]


def test_stability_errors(answers):
    ok = {**report([flaky_row()]), "cause": "generation"}
    for bad in (None, {}, {**ok, "rows": []}):
        with pytest.raises(SubmissionError):
            answers.check_stability(bad)
    with pytest.raises(SubmissionError):
        answers.check_stability({**ok, "settings": {}})
    with pytest.raises(SubmissionError):
        answers.check_stability({**ok, "cause": "luck"})
    short = copy.deepcopy(ok)
    short["rows"][0]["runs"] = short["rows"][0]["runs"][:4]
    with pytest.raises(SubmissionError):
        answers.check_stability(short)
    no_trace = copy.deepcopy(ok)
    for r in no_trace["rows"][0]["runs"]:
        r.pop("trace_id")
    with pytest.raises(SubmissionError):
        answers.check_stability(no_trace)


# ---------- task 9 ----------
def rep(passed: dict[str, bool], **settings):
    base = {"top_k": 4, "chunk_size": 800, "llm_provider": "ollama", "llm_model": "m", "prompt_hash": "h"}
    base.update(settings)
    rows = [{"case_id": c, "passed": p, "retrieval_hit": p, "keyword_coverage": 1.0 if p else 0.0}
            for c, p in passed.items()]
    return {"settings": base, "rows": rows}


def sub(before, after, **decision):
    d = {"changed": "top_k", "threshold": 0.05, "regressed": ["b"], "decision": "block"}
    d.update(decision)
    return {"before": before, "after": after, "decision": d}


BEFORE = {"a": True, "b": True, "c": False}
AFTER = {"a": True, "b": False, "c": False}


def test_degradation_ok(answers):
    r = answers.check_degradation(sub(rep(BEFORE), rep(AFTER, top_k=2)))
    assert r["found"] == ["gate"] and r["regressed"] == ["b"] and r["expected_decision"] == "block"


def test_degradation_ship_when_within_threshold(answers):
    b = rep(BEFORE)
    r = answers.check_degradation(sub(b, rep(AFTER, top_k=2), threshold=0.9, decision="ship"))
    assert r["found"] == ["gate"]
    r = answers.check_degradation(sub(b, rep(AFTER, top_k=2), threshold=0.9, decision="block"))
    assert r["found"] == [] and r["decision_matches"] is False


def test_degradation_mismatches(answers):
    s = sub(rep(BEFORE), rep(AFTER, top_k=2), regressed=[])
    assert answers.check_degradation(s)["found"] == []
    s = sub(rep(BEFORE), rep(AFTER, top_k=2), changed="model")
    assert answers.check_degradation(s)["found"] == []


def test_degradation_knobs_and_cases(answers):
    with pytest.raises(SubmissionError):
        answers.check_degradation(sub(rep(BEFORE), rep(AFTER)))  # nothing changed
    with pytest.raises(SubmissionError):
        answers.check_degradation(sub(rep(BEFORE), rep(AFTER, top_k=2, chunk_size=500)))
    with pytest.raises(SubmissionError):
        answers.check_degradation(sub(rep(BEFORE), rep(AFTER, top_k=2, temperature=1.0)))  # unknown extra change
    with pytest.raises(SubmissionError):
        answers.check_degradation(sub(rep(BEFORE), rep({"a": True, "b": False}, top_k=2)))
    r = answers.check_degradation(sub(rep(BEFORE), rep(AFTER, llm_model="m2"), changed="model"))
    assert r["knob"] == "model" and r["found"] == ["gate"]


def test_degradation_bad_decision(answers):
    for bad in ({"threshold": "x"}, {"threshold": 2}, {"decision": "maybe"}):
        with pytest.raises(SubmissionError):
            answers.check_degradation(sub(rep(BEFORE), rep(AFTER, top_k=2), **bad))
    with pytest.raises(SubmissionError):
        answers.check_degradation({"before": rep(BEFORE), "after": rep(AFTER, top_k=2)})
