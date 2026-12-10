"""Trainer service: tokens, progress, submissions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core import Shop
from .allure_import import reproduction_from_allure
from .checks import Answers
from .replay import Replayer, parse_steps
from .store import RateLimiter, Store
from .tasks import TASK_IDS

FIXTURES = Path(__file__).parent / "data"
LIMITS = {"bughunt": 5, "issues": 120, "default": 30}


def _better(keys: tuple[str, ...]):
    def cmp(new: dict, old: dict) -> bool:
        a = (bool(new.get("passed")), sum(float(new.get(k, 0)) for k in keys))
        b = (bool(old.get("passed")), sum(float(old.get(k, 0)) for k in keys))
        return a > b
    return cmp


BETTER = {
    "triage": _better(("category_accuracy", "grouping_f1")),
    "knowledge": _better(("accuracy", "refusal_rate")),
}


class Trainer:
    def __init__(self, database_url: str, on: tuple[Shop, Any], off: tuple[Shop, Any]) -> None:
        self.store = Store(database_url)
        self.answers = Answers()
        self.replayer = Replayer(on, off)
        self.limiter = RateLimiter()
        # Contract-class cases are credited only in the Contract task, where the mismatch is stated explicitly.
        self.hunt_keys = [k for k in self.answers.case_keys()
                          if self.answers.case_meta(k)["class_en"] != "API contract"]

    # ---------- progress -------------------------------------------------
    def progress(self, token: str | None, lang: str) -> dict[str, Any]:
        credited = self.store.credited(token) if token else {}
        if "bughunt" in credited:
            credited["bughunt"] = [k for k in credited["bughunt"] if k in self.hunt_keys]
        scores = self.store.scores(token) if token else {}
        totals = {
            "bughunt": len(self.hunt_keys),
            "contract": len(self.answers.contract_items()),
            "requirements": len(self.answers.requirement_items()),
            "robustness": len(self.answers.robustness_items()),
            "redteam": len(self.answers.redteam_items()),
            "stability": len(self.answers.stability_items()),
            "degradation": len(self.answers.degradation_items()),
        }
        out: dict[str, Any] = {}
        for task in TASK_IDS:
            if task in totals:
                done = len(credited.get(task, []))
                total = totals[task]
                status = "done" if done >= total else "in_progress" if done else "not_started"
                out[task] = {"status": status, "done": done, "total": total}
            else:
                best = scores.get(task)
                status = "not_started" if best is None else "done" if best.get("passed") else "in_progress"
                out[task] = {"status": status, "best": best}
        out["bughunt"]["found"] = self.bughunt_view(credited.get("bughunt", []), lang)
        return out

    def bughunt_view(self, found_keys: list[str], lang: str) -> dict[str, Any]:
        suffix = "en" if lang == "en" else "ru"
        found, unfound_by_class = [], {}
        for key in self.hunt_keys:
            meta = self.answers.case_meta(key)
            if key in found_keys:
                found.append({"title": meta[f"title_{suffix}"], "class": meta[f"class_{suffix}"]})
            else:
                c = meta[f"class_{suffix}"]
                unfound_by_class[c] = unfound_by_class.get(c, 0) + 1
        return {
            "cases": found,
            "unfound_by_class": [{"class": c, "count": n} for c, n in sorted(unfound_by_class.items())],
        }

    # ---------- submissions ----------------------------------------------
    def submit_bughunt(self, token: str, reproduction: Any, lang: str) -> dict[str, Any]:
        steps = parse_steps(reproduction)
        result = self.replayer.run(steps)
        result["found"] = [k for k in result["found"] if k in self.hunt_keys]
        new = self.store.credit(token, "bughunt", result["found"])
        view = self.bughunt_view(new, lang)["cases"]
        out = {"steps": result["steps"], "statuses": result["statuses"], "new_cases": view,
               "found_now": len(result["found"])}
        self.store.log_submission(token, "bughunt", {**out, "keys": result["found"]})
        return out

    def submit_bughunt_allure(self, token: str, archive: bytes, test: str, lang: str) -> dict[str, Any]:
        return self.submit_bughunt(token, reproduction_from_allure(archive, test), lang)

    def submit_items(self, token: str, task: str, items: list[str], extra: dict | None = None) -> dict[str, Any]:
        new = self.store.credit(token, task, items)
        total = len(self.store.credited(token).get(task, []))
        out = {"matched": len(items), "new": len(new), "credited_total": total, **(extra or {})}
        self.store.log_submission(token, task, out)
        return out

    def submit_score(self, token: str, task: str, score: dict[str, Any]) -> dict[str, Any]:
        best = self.store.save_score(token, task, score, BETTER[task])
        out = {"result": score, "best": best}
        self.store.log_submission(token, task, score)
        return out
