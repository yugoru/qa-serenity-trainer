"""Оценка качества: прогоны датасетов и отчёты."""

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from backend.app.api.deps import get_container
from backend.app.core.errors import AppError
from backend.app.models.schemas import EvalReport, EvalReportListItem, EvalRunRequest
from backend.app.services.container import ServiceContainer

router = APIRouter(tags=["eval"])


@router.get("/api/eval/datasets", response_model=list[str])
def builtin_datasets(container: ServiceContainer = Depends(get_container)) -> list[str]:
    return container.eval.builtin_datasets()


@router.post("/api/eval/run", response_model=EvalReport)
async def run_eval(
    body: EvalRunRequest, container: ServiceContainer = Depends(get_container)
) -> EvalReport:
    if body.dataset:
        cases = container.eval.load_builtin(body.dataset)
        dataset_name = body.dataset
    elif body.cases:
        cases = [c.model_dump() for c in body.cases]
        dataset_name = body.dataset_name or "загруженный датасет"
    else:
        raise AppError(
            "Не передан датасет.",
            hint="Укажите имя встроенного датасета (dataset) или список кейсов (cases).",
        )
    report = await container.eval.run(
        cases,
        dataset_name=dataset_name,
        collection=body.collection,
        use_llm_judge=body.use_llm_judge,
    )
    return EvalReport(**report)


@router.get("/api/eval/reports", response_model=list[EvalReportListItem])
def list_reports(
    container: ServiceContainer = Depends(get_container),
) -> list[EvalReportListItem]:
    return [EvalReportListItem(**r) for r in container.eval.list_reports()]


@router.get("/api/eval/reports/{run_id}", response_model=EvalReport)
def get_report(
    run_id: str, container: ServiceContainer = Depends(get_container)
) -> EvalReport:
    return EvalReport(**container.eval.get_report(run_id))


@router.get("/api/eval/reports/{run_id}/export", response_class=PlainTextResponse)
def export_report(
    run_id: str, container: ServiceContainer = Depends(get_container)
) -> str:
    return container.eval.export_markdown(run_id)


# ── автоподбор настроек ──────────────────────────────────────────────


class AutotuneRequest(BaseModel):
    dataset: str
    collection: str | None = None
    max_experiments: int = Field(8, ge=2, le=30)


@router.post("/api/autotune")
def start_autotune(
    body: AutotuneRequest, container: ServiceContainer = Depends(get_container)
) -> dict:
    task_id = container.autotune.start(
        body.dataset, body.collection, body.max_experiments
    )
    return {"task_id": task_id}


@router.get("/api/autotune/{task_id}")
def autotune_progress(
    task_id: str, container: ServiceContainer = Depends(get_container)
) -> dict:
    return container.autotune.progress(task_id)
