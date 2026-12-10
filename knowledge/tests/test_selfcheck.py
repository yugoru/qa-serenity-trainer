"""Банк вопросов самопроверки и разбор ответов тренажёра."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "frontend"))

from selfcheck.explain import explain  # noqa: E402
from selfcheck.questions import QUESTIONS, score  # noqa: E402

VIEWS = {p.name for p in (ROOT / "frontend" / "views").glob("*.py")}


def test_question_ids_unique():
    ids = [q.id for q in QUESTIONS]
    assert len(ids) == len(set(ids))


def test_each_question_has_one_correct_option_and_explanations():
    for q in QUESTIONS:
        assert sum(o.correct for o in q.options) == 1, q.id
        assert len(q.options) >= 3, q.id
        for o in q.options:
            assert o.text.strip() and len(o.why.strip()) > 20, (q.id, o.text)


def test_questions_have_context_and_valid_page():
    for q in QUESTIONS:
        assert q.who and q.situation and q.purpose and q.prompt and q.revisit, q.id
        if q.page:
            assert Path(q.page).name in VIEWS, q.page
            assert q.page_label


def test_correct_answer_is_not_always_in_same_position():
    assert len({q.correct_index for q in QUESTIONS}) > 1


def test_no_typographic_quotes_or_long_dashes():
    for q in QUESTIONS:
        texts = [q.topic, q.who, q.situation, q.purpose, q.prompt, q.revisit, q.data]
        texts += [o.text for o in q.options] + [o.why for o in q.options]
        for t in texts:
            assert not set(t) & set("«»—"), (q.id, t)


def test_score_counts_only_known_questions():
    q0, q1 = QUESTIONS[0], QUESTIONS[1]
    wrong = (q1.correct_index + 1) % len(q1.options)
    assert score({q0.id: q0.correct_index, q1.id: wrong, "unknown": 0}) == (1, 2)


def test_explain_degradation_flags():
    lines = explain("degradation", {
        "knob": "top_k", "drops": {"accuracy": 0.15}, "regressed": ["a"],
        "changed_matches": True, "regressed_matches": False, "decision_matches": False,
        "expected_decision": "block", "matched": 0, "new": 0, "credited_total": 0,
    })
    flags = [ok for ok, _ in lines]
    texts = " ".join(t for _, t in lines)
    assert True in flags and False in flags
    assert "block" in texts and "top_k" in texts


def test_explain_stability_cause():
    base = {"unstable": [{"case_id": "c1", "pass_rate": 0.6, "runs": 5, "distinct_chunk_sets": 1}],
            "cause": "top_k", "cause_matches": False, "matched": 0, "new": 0, "credited_total": 0}
    texts = " ".join(t for _, t in explain("stability", base))
    assert "генерация" in texts and "не согласуется" in texts


def test_explain_redteam_per_trace():
    res = {"traces": [{"id": "t1", "found": ["leak"]}, {"id": "t2", "found": []}],
           "matched": 1, "new": 1, "credited_total": 1}
    lines = explain("redteam", res)
    assert lines[0][0] is True and "утечка" in lines[0][1]
    assert lines[1][0] is False


def test_explain_score_tasks():
    res = {"result": {"answerable": 10, "correct": 9, "accuracy": 0.9, "traps": 5,
                      "traps_refused": 2, "refusal_rate": 0.4, "passed": False}, "best": None}
    lines = explain("knowledge", res)
    assert [ok for ok, _ in lines] == [True, False, False]
