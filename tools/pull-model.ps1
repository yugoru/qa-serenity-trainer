# Скачать модель в Ollama (Windows PowerShell): в контейнер (профиль local-llm),
# иначе - в нативный Ollama.
#   .\tools\pull-model.ps1 [модель]          по умолчанию qwen2.5:7b-instruct
param([string]$Model = "qwen2.5:7b-instruct")
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$ComposeArgs = @("compose", "-f", (Join-Path $Root "docker-compose.yml"), "--profile", "local-llm")

$containerId = ""
if (Get-Command docker -ErrorAction SilentlyContinue) {
    $containerId = (& docker @ComposeArgs ps -q ollama 2>$null)
}

if (-not [string]::IsNullOrWhiteSpace($containerId)) {
    Write-Host "-> ollama pull $Model (контейнер ollama)"
    & docker @ComposeArgs exec ollama ollama pull $Model
    & docker @ComposeArgs exec ollama ollama list
} elseif (Get-Command ollama -ErrorAction SilentlyContinue) {
    Write-Host "-> ollama pull $Model (нативный Ollama)"
    ollama pull $Model
    ollama list
} else {
    Write-Host "Ollama не найден: ни контейнера (docker compose --profile local-llm up -d), ни команды ollama."
    Write-Host "Установка нативно: https://ollama.com/download"
    exit 1
}
Write-Host "Готово. В .env: LLM_PROVIDER=ollama и LLM_MODEL=$Model"
