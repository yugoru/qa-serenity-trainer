#!/usr/bin/env python3
"""QA.GURU AI Workbench - doctor: проверка окружения перед запуском.

Проверяет: Python и uv, Docker и Compose v2, свободные порты, место на диске
и RAM, видеокарту, выбранного в .env провайдера LLM (ключ задан, endpoint
отвечает, модель есть), а если стек уже поднят - здоровье его сервисов.
В конце - рекомендация локальной модели под железо (tools/models.md).

Только стандартная библиотека, Python 3.10+, macOS / Linux / Windows.

    python tools/doctor.py            # Windows: py tools\\doctor.py
    python tools/doctor.py --json     # машинный вывод

Код выхода: 0 - всё в порядке или только предупреждения, 1 - есть ошибки.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OK, WARN, FAIL = "OK", "WARN", "FAIL"

# Провайдеры - общий реестр knowledge/config/providers.toml (тот же, что у knowledge и triage)
PROVIDERS_PY = ROOT / "knowledge" / "backend" / "app" / "core" / "providers.py"


def load_providers():
    """Модуль провайдеров (stdlib, Python 3.11+) или None на старом Python."""
    if sys.version_info < (3, 11):
        return None
    import importlib.util

    spec = importlib.util.spec_from_file_location("workbench_providers", PROVIDERS_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# Порт (переменная .env, по умолчанию, кто его занимает, health-путь)
PORTS = [
    ("SHOP_PORT", 8080, "магазин и тренажёр", "/health"),
    ("KNOWLEDGE_PORT", 8000, "knowledge API", "/api/health"),
    ("KNOWLEDGE_UI_PORT", 8501, "knowledge UI", "/_stcore/health"),
    ("KNOWLEDGE_MCP_PORT", 8765, "MCP по HTTP (профиль full)", "/mcp"),
    ("OLLAMA_PORT", 11434, "Ollama (профиль local-llm)", "/api/tags"),
]

MIN_DISK_GB = 15  # образы (~2 ГБ knowledge + тренажёр) + модель эмбеддингов + запас


class Report:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, status: str, title: str, detail: str = "", hint: str = "") -> None:
        self.items.append({"status": status, "check": title, "detail": detail, "hint": hint})

    @property
    def failed(self) -> bool:
        return any(i["status"] == FAIL for i in self.items)


def run(cmd: list[str], timeout: int = 10) -> tuple[int, str]:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return out.returncode, (out.stdout or "") + (out.stderr or "")
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def read_env() -> dict[str, str]:
    """.env проекта поверх окружения процесса (значения из окружения главнее)."""
    values: dict[str, str] = {}
    env_file = ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.split(" #", 1)[0].strip().strip('"').strip("'")
            values[key.strip()] = value
    values.update({k: v for k, v in os.environ.items() if k in values or k.endswith(
        ("_API_KEY", "_AUTH_KEY", "_PORT", "_URL", "_FOLDER_ID", "_WORKSPACE_ID"))
        or k.startswith(("LLM_", "GIGACHAT_"))})
    return values


def http_get(url: str, headers: dict | None = None, timeout: float = 5) -> tuple[int, str]:
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(200_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        return err.code, ""
    except (urllib.error.URLError, OSError, TimeoutError) as err:
        return 0, str(getattr(err, "reason", err))


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def total_ram_gb() -> float | None:
    try:
        if hasattr(os, "sysconf") and "SC_PHYS_PAGES" in os.sysconf_names:
            return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9, 1)
    except (ValueError, OSError):
        pass
    if platform.system() == "Darwin":
        code, out = run(["sysctl", "-n", "hw.memsize"])
        if code == 0 and out.strip().isdigit():
            return round(int(out.strip()) / 1e9, 1)
    if platform.system() == "Windows":
        try:
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return round(status.ullTotalPhys / 1e9, 1)
        except Exception:
            return None
    return None


def nvidia_vram_gb() -> float | None:
    if not shutil.which("nvidia-smi"):
        return None
    code, out = run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"])
    values = [int(x) for x in out.split() if x.strip().isdigit()]
    return round(max(values) / 1024, 1) if code == 0 and values else None


def recommend(ram: float | None, vram: float | None, apple: bool) -> tuple[str, str]:
    if vram and vram >= 24:
        return "qwen2.5:32b-instruct", "24+ ГБ VRAM: крупная модель, качество ближе к облаку"
    if vram and vram >= 12:
        return "qwen2.5:14b-instruct", "12-16 ГБ VRAM"
    if (vram and vram >= 8) or (ram and ram >= 16) or apple:
        return "qwen2.5:7b-instruct", "8 ГБ VRAM / 16 ГБ RAM / Apple Silicon - модель по умолчанию"
    if ram and ram >= 8:
        return "qwen2.5:3b-instruct", "8 ГБ RAM: маленькая модель или облако"
    return "qwen2.5:1.5b-instruct", "мало памяти: лучше облачный провайдер"


# ── проверки ─────────────────────────────────────────────────────────


def check_tools(report: Report) -> None:
    py = sys.version_info
    report.add(OK if py >= (3, 10) else FAIL, "Python",
               f"{py.major}.{py.minor}.{py.micro}",
               "" if py >= (3, 10) else "нужен Python 3.10+ (для knowledge/triage uv поставит 3.12 сам)")
    uv = shutil.which("uv")
    code, out = run(["uv", "--version"]) if uv else (1, "")
    report.add(OK if code == 0 else WARN, "uv", out.strip() or "не найден",
               "" if code == 0 else "нужен для тестов, triage и CLI knowledge: "
               "https://docs.astral.sh/uv/getting-started/installation/")
    code, out = run(["git", "--version"])
    report.add(OK if code == 0 else WARN, "git", out.strip() or "не найден")


def check_docker(report: Report) -> bool:
    if not shutil.which("docker"):
        report.add(FAIL, "Docker", "не найден",
                   "Docker Desktop (macOS/Windows) или Docker Engine (Linux)")
        return False
    code, out = run(["docker", "version", "--format", "{{.Server.Version}}"])
    if code != 0:
        report.add(FAIL, "Docker", "демон не отвечает", "запустите Docker Desktop / службу docker")
        return False
    report.add(OK, "Docker", f"сервер {out.strip()}")
    code, out = run(["docker", "compose", "version", "--short"])
    report.add(OK if code == 0 else FAIL, "Docker Compose v2",
               out.strip() or "нет команды `docker compose`",
               "" if code == 0 else "обновите Docker: нужен Compose v2 (docker compose, не docker-compose)")
    code, out = run(["docker", "info", "--format", "{{.MemTotal}}"])
    if code == 0 and out.strip().isdigit():
        mem = int(out.strip()) / 1e9
        report.add(OK if mem >= 6 else WARN, "Память Docker", f"{mem:.1f} ГБ",
                   "" if mem >= 6 else "дайте Docker Desktop 6+ ГБ (Settings -> Resources)")
    return True


def check_resources(report: Report) -> tuple[float | None, float | None, bool]:
    usage = shutil.disk_usage(ROOT)
    free = round(usage.free / 1e9, 1)
    report.add(OK if free >= MIN_DISK_GB else (WARN if free >= 8 else FAIL), "Свободно на диске",
               f"{free} ГБ", "" if free >= MIN_DISK_GB else
               f"нужно ~{MIN_DISK_GB} ГБ: образы, модель эмбеддингов (~2 ГБ), модели Ollama")
    ram = total_ram_gb()
    report.add(OK if (ram or 0) >= 8 else WARN, "Оперативная память",
               f"{ram} ГБ" if ram else "не определена",
               "" if (ram or 0) >= 8 else "меньше 8 ГБ: используйте облачного провайдера")
    vram = nvidia_vram_gb()
    apple = platform.system() == "Darwin" and platform.machine() in ("arm64", "aarch64")
    if vram:
        report.add(OK, "GPU", f"NVIDIA, {vram} ГБ VRAM",
                   "для GPU в контейнере нужен NVIDIA Container Toolkit (tools/models.md)")
    elif apple:
        report.add(OK, "GPU", "Apple Silicon",
                   "Docker на Mac не видит GPU: Ollama ставьте нативно (tools/models.md)")
    else:
        report.add(OK, "GPU", "не найден - локальные модели на CPU (медленнее, но работают)")
    return ram, vram, apple


def check_ports(report: Report, env: dict[str, str]) -> None:
    for var, default, who, health in PORTS:
        port = int(env.get(var) or default)
        if not port_in_use(port):
            report.add(OK, f"Порт {port}", f"свободен ({who})")
            continue
        if health:
            code, _ = http_get(f"http://127.0.0.1:{port}{health}", timeout=3)
            # MCP-эндпоинт на GET отвечает 4xx - это тоже "наш сервис жив"
            if code == 200 or (health == "/mcp" and 400 <= code < 500):
                report.add(OK, f"Порт {port}", f"занят: {who} уже запущен")
                continue
        report.add(WARN, f"Порт {port}", f"занят другим процессом ({who})",
                   f"освободите порт или задайте {var}=<другой> в .env")


def check_llm(report: Report, env: dict[str, str]) -> None:
    provider = (env.get("LLM_PROVIDER") or "").lower()
    if not provider:
        report.add(WARN, "LLM", "LLM_PROVIDER не задан",
                   "cp .env.example .env и выберите провайдера (или make up-local для Ollama)")
        return
    providers = load_providers()
    if providers is None:
        report.add(WARN, "LLM", "проверка провайдера пропущена: нужен Python 3.11+",
                   "uv run python tools/doctor.py")
        return
    env = dict(env)
    if provider == "ollama" and not env.get("LLM_BASE_URL"):
        env["LLM_BASE_URL"] = f"http://localhost:{env.get('OLLAMA_PORT') or 11434}/v1"
    try:
        conn = providers.connect(provider, env)
    except ValueError as err:
        report.add(FAIL, "LLM", str(err), "справка: python tools/llm_check.py --providers")
        return
    name = f"LLM {provider}"
    if provider == "fake":
        report.add(OK, "LLM", "fake - детерминированная заглушка без сети")
        return
    if conn.missing:
        report.add(FAIL, name, "не хватает в .env: " + ", ".join(conn.missing),
                   (f"где взять: {conn.provider.signup}; " if conn.provider.signup else "")
                   + "или без ключа: LLM_PROVIDER=ollama в .env и make up-local")
        return
    try:
        headers = conn.auth_headers()
    except ValueError as err:  # GigaChat не выдал токен
        report.add(FAIL, name, str(err)[:200])
        return
    base_url, model = conn.base_url, conn.model
    code, body = http_get(f"{base_url}/models", headers, timeout=8)
    if code == 200:
        models: list[str] = []
        try:
            models = [m.get("id", "") for m in json.loads(body).get("data", [])]
        except (ValueError, AttributeError):
            pass
        has_model = not models or not model or any(
            m == model or m.startswith(model) or m.endswith(model) for m in models)
        report.add(OK if has_model else WARN, name,
                   f"{base_url} отвечает, модель {model or '(по умолчанию)'}"
                   + ("" if has_model else " НЕ найдена"),
                   "полная проверка: make llm-check" if has_model else
                   (f"скачайте: bash tools/pull-model.sh {model}"
                    if provider == "ollama" else "проверьте LLM_MODEL (make llm-check LIST=1)"))
    elif code in (401, 403):
        report.add(FAIL, name, f"{base_url}: ключ отклонён ({code})",
                   f"проверьте {conn.provider.key_env or 'LLM_API_KEY'} в .env")
    elif code:
        report.add(WARN, name, f"{base_url}/models ответил {code}",
                   "часть провайдеров не отдаёт /models - полная проверка: make llm-check")
    else:
        hint = {"ollama": "make up-local (Ollama в Docker) или запустите нативный Ollama",
                "lmstudio": "LM Studio -> Developer -> Start Server"}.get(
            provider, "проверьте интернет, прокси и LLM_BASE_URL")
        report.add(FAIL, name, f"{base_url} недоступен: {body[:80]}", hint)


def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка окружения QA.GURU AI Workbench")
    parser.add_argument("--json", action="store_true", help="машинный вывод")
    args = parser.parse_args()

    env = read_env()
    report = Report()
    report.add(OK, "ОС", f"{platform.system()} {platform.release()} ({platform.machine()})")
    check_tools(report)
    check_docker(report)
    ram, vram, apple = check_resources(report)
    check_ports(report, env)
    check_llm(report, env)
    model, note = recommend(ram, vram, apple)

    if args.json:
        print(json.dumps({"checks": report.items,
                          "recommended_local_model": {"model": model, "note": note}},
                         ensure_ascii=False, indent=2))
        return 1 if report.failed else 0

    print("QA.GURU AI Workbench - doctor")
    print("-" * 64)
    for item in report.items:
        print(f"[{item['status']:<4}] {item['check']}: {item['detail']}")
        if item["hint"] and item["status"] != OK:
            print(f"       -> {item['hint']}")
    print("-" * 64)
    print(f"Локальная модель под это железо: {model} ({note})")
    print(f"  скачать: bash tools/pull-model.sh {model}   "
          f"(Windows: .\\tools\\pull-model.ps1 {model})")
    print("  подробнее: tools/models.md")
    if report.failed:
        print("\nЕсть ошибки (FAIL) - исправьте их перед `make up`.")
        if any(i["check"].startswith("LLM") and i["status"] == FAIL for i in report.items):
            print("Без облачного ключа: LLM_PROVIDER=ollama в .env и `make up-local` "
                  "(локальная модель в контейнере, ключи не нужны).")
    return 1 if report.failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
