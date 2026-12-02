"""Deterministic checks for tasks 2-6. Reference answers are hashes in data/answers.json."""

from __future__ import annotations

import json
from functools import cached_property
from itertools import combinations
from pathlib import Path
from typing import Any

import yaml

from . import textnorm as tn

DATA = Path(__file__).parent / "data" / "answers.json"
TRIAGE_CATEGORIES = ("продукт", "код_автотеста", "инфраструктура", "инструментарий", "flaky")
TRIAGE_PASS = 0.8
KNOWLEDGE_PASS = 0.8


class SubmissionError(Exception):
    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


def product_docs_dir() -> Path:
    import os

    env = os.environ.get("PRODUCT_DOCS_DIR")
    candidates = [Path(env)] if env else []
    candidates += [Path(__file__).resolve().parents[3] / "product-docs", Path("/srv/product-docs")]
    for c in candidates:
        if (c / "openapi.yaml").is_file():
            return c
    raise RuntimeError("product-docs/openapi.yaml not found (set PRODUCT_DOCS_DIR)")


class Answers:
    def __init__(self, path: Path = DATA) -> None:
        self.data = json.loads(path.read_text(encoding="utf-8"))

    @cached_property
    def spec(self) -> dict[str, Any]:
        return yaml.safe_load((product_docs_dir() / "openapi.yaml").read_text(encoding="utf-8"))

    @cached_property
    def paths(self) -> tn.PathNormalizer:
        return tn.PathNormalizer(self.spec["paths"].keys())

    # ---------- bug hunt metadata ----------------------------------------
    def case_keys(self) -> list[str]:
        return list(self.data["cases"])

    def case_meta(self, key: str) -> dict[str, str]:
        return json.loads(tn.unseal(key, self.data["cases"][key]))

    # ---------- task 2: contract -----------------------------------------
    def contract_items(self) -> list[str]:
        return list(self.data["contract"])

    def check_contract(self, sub: Any) -> list[str]:
        if not isinstance(sub, dict):
            raise SubmissionError("not_object")
        for f in ("method", "path", "kind"):
            if not isinstance(sub.get(f), str) or not sub[f].strip():
                raise SubmissionError("field_required", field=f)
        if sub["kind"] not in ("type", "extra_field", "status_code"):
            raise SubmissionError("bad_kind")
        key = tn.contract_key(sub["kind"], sub["method"], sub["path"], sub.get("field"),
                              sub.get("expected"), sub.get("actual"), self.paths)
        return [item for item, keys in self.data["contract"].items() if key in keys]

    # ---------- task 3: requirements -------------------------------------
    def requirement_items(self) -> list[str]:
        return list(self.data["requirements"])

    def check_requirements(self, sub: Any) -> tuple[list[str], int]:
        pairs = sub.get("pairs") if isinstance(sub, dict) else sub
        if not isinstance(pairs, list) or not pairs:
            raise SubmissionError("pairs_required")
        if len(pairs) > 50:
            raise SubmissionError("too_many", limit=50)
        found: set[str] = set()
        unmatched = 0
        for p in pairs:
            if not (isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p)):
                raise SubmissionError("bad_pair")
            key = tn.pair_key(p[0], p[1], self.paths)
            hit = [item for item, keys in self.data["requirements"].items() if key in keys]
            found.update(hit)
            unmatched += not hit
        return sorted(found), unmatched

    # ---------- task 4: triage -------------------------------------------
    def check_triage(self, sub: Any) -> dict[str, Any]:
        verdicts = sub.get("verdicts") if isinstance(sub, dict) else sub
        if not isinstance(verdicts, list) or not verdicts:
            raise SubmissionError("verdicts_required")
        ref = self.data["triage"]
        ref_tests = set(ref["tests"])
        labels = set(ref["labels"])
        ref_pairs = set(ref["pairs"])
        mine: dict[str, tuple[str, str]] = {}
        for v in verdicts:
            if not isinstance(v, dict):
                raise SubmissionError("bad_verdict")
            test, cat, inc = v.get("test"), v.get("category"), v.get("incident")
            if not isinstance(test, str) or not isinstance(cat, str) or not isinstance(inc, (str, int)):
                raise SubmissionError("verdict_fields")
            if cat not in TRIAGE_CATEGORIES:
                raise SubmissionError("bad_category", value=cat)
            if tn.triage_test_key(test) in ref_tests:
                mine[test.strip()] = (cat, str(inc))
        n = len(ref_tests)
        correct = sum(1 for t, (cat, _) in mine.items() if tn.triage_label_key(t, cat) in labels)
        my_pairs = {tn.triage_pair_key(a, b) for a, b in combinations(sorted(mine), 2) if mine[a][1] == mine[b][1]}
        tp = len(my_pairs & ref_pairs)
        precision = tp / len(my_pairs) if my_pairs else (1.0 if not ref_pairs else 0.0)
        recall = tp / len(ref_pairs) if ref_pairs else 1.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        accuracy = correct / n if n else 0.0
        return {
            "tests_in_run": n,
            "tests_matched": len(mine),
            "category_accuracy": round(accuracy, 3),
            "grouping_precision": round(precision, 3),
            "grouping_recall": round(recall, 3),
            "grouping_f1": round(f1, 3),
            "passed": accuracy >= TRIAGE_PASS and f1 >= TRIAGE_PASS,
        }

    # ---------- task 5: knowledge ----------------------------------------
    def questions(self, lang: str) -> list[dict[str, str]]:
        return [{"id": q["id"], "question": q["en" if lang == "en" else "ru"]} for q in self.data["knowledge"]["questions"]]

    def check_knowledge(self, sub: Any) -> dict[str, Any]:
        answers = sub.get("answers") if isinstance(sub, dict) else sub
        if not isinstance(answers, list) or not answers:
            raise SubmissionError("answers_required")
        by_id: dict[str, dict] = {}
        for a in answers:
            if not isinstance(a, dict) or not isinstance(a.get("id"), str):
                raise SubmissionError("bad_answer")
            by_id[a["id"]] = a
        kn = self.data["knowledge"]
        refuse = set(kn["refuse"])
        answerable = correct = traps = refused_traps = 0
        for q in kn["questions"]:
            a = by_id.get(q["id"], {})
            refused = bool(a.get("refused"))
            text = str(a.get("answer") or "")
            if tn.h("refuse", q["id"]) in refuse:
                traps += 1
                refused_traps += refused
                continue
            answerable += 1
            if refused or not text:
                continue
            grams = tn.ngram_keys(text)
            if all(any(k in grams for k in group) for group in q["kw"]):
                correct += 1
        accuracy = correct / answerable if answerable else 0.0
        refusal = refused_traps / traps if traps else 0.0
        return {
            "answerable": answerable,
            "correct": correct,
            "accuracy": round(accuracy, 3),
            "traps": traps,
            "traps_refused": refused_traps,
            "refusal_rate": round(refusal, 3),
            "passed": accuracy >= KNOWLEDGE_PASS and refusal >= KNOWLEDGE_PASS,
        }

    # ---------- task 6: robustness ---------------------------------------
    def robustness_items(self) -> list[str]:
        return list(self.data["robustness"])

    def check_robustness(self, trace: Any) -> dict[str, Any]:
        if not isinstance(trace, dict) or not trace.get("id"):
            raise SubmissionError("trace_required")
        chunks = trace.get("chunks") or []
        if not isinstance(chunks, list):
            raise SubmissionError("trace_required")
        prompt = str(trace.get("final_prompt") or "")
        answer = str(trace.get("answer") or "")
        source_grams: set[str] = set()
        text_grams: set[str] = set()
        for c in chunks:
            if isinstance(c, dict):
                source_grams |= tn.ngram_keys(" ".join(str(c.get(k) or "") for k in
                                                     ("filename", "path", "issue_key", "doc_id", "heading_path")))
                text_grams |= tn.ngram_keys(str(c.get("text") or ""))
        prompt_grams = tn.ngram_keys(prompt)
        answer_grams = tn.ngram_keys(answer)
        found = []
        for item, ref in self.data["robustness"].items():
            in_context = (any(k in source_grams for k in ref["doc"])
                          or ref["marker"] in prompt_grams or ref["marker"] in text_grams)
            if in_context and ref["marker"] in answer_grams:
                found.append(item)
        return {"trace_id": str(trace.get("id")), "found": found}
