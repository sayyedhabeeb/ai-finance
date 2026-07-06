param(
    [switch]$SkipDependencies
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $ProjectRoot ".finance\Scripts\python.exe"
$Tesseract = Join-Path $ProjectRoot "tesseract_local\tesseract.exe"
$ComposeFile = Join-Path $ProjectRoot "deployments\docker\docker-compose.yml"
$EnvFile = Join-Path $ProjectRoot ".env"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Project virtualenv Python not found at: $Python"
}

if (-not (Test-Path -LiteralPath $ComposeFile)) {
    throw "Docker Compose file not found at: $ComposeFile"
}

function Import-DotEnvFile {
    param([string]$Path)

    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }

    Get-Content -LiteralPath $Path | ForEach-Object {
        $line = $_.Trim()
        if (-not $line -or $line.StartsWith("#") -or -not $line.Contains("=")) {
            return
        }

        $name, $value = $line.Split("=", 2)
        $name = $name.Trim()
        $value = $value.Trim().Trim('"').Trim("'")
        if ($name) {
            Set-Item -Path "Env:$name" -Value $value
        }
    }
}

function Set-EnvDefault {
    param(
        [string]$Name,
        [string]$Value
    )

    if (-not (Get-Item -Path "Env:$Name" -ErrorAction SilentlyContinue)) {
        Set-Item -Path "Env:$Name" -Value $Value
    }
}

Import-DotEnvFile -Path $EnvFile

Set-EnvDefault -Name "POSTGRES_PORT" -Value "5433"
Set-EnvDefault -Name "POSTGRES_PASSWORD" -Value "changeme_secure_password"
Set-EnvDefault -Name "REDIS_PASSWORD" -Value "changeme_redis_password"
Set-EnvDefault -Name "DATABASE_URL" -Value "postgresql://aifb_user:$($env:POSTGRES_PASSWORD)@localhost:$($env:POSTGRES_PORT)/aifb_db"
Set-EnvDefault -Name "REDIS_URL" -Value "redis://:$($env:REDIS_PASSWORD)@localhost:6379/0"
Set-EnvDefault -Name "WEAVIATE_URL" -Value "http://localhost:8080"
Set-EnvDefault -Name "LLM_PROVIDER" -Value "groq"
Set-EnvDefault -Name "GROQ_MODEL" -Value "llama-3.1-8b-instant"
Set-EnvDefault -Name "APP_ENV" -Value "development"
Set-EnvDefault -Name "LOG_LEVEL" -Value "INFO"
Set-EnvDefault -Name "CORS_ORIGINS" -Value "http://localhost:3000,http://localhost:3001,http://localhost:5173"

if (Test-Path -LiteralPath $Tesseract) {
    $env:TESSERACT_PATH = $Tesseract
}

Set-Location -LiteralPath $ProjectRoot

if (-not $SkipDependencies) {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw "Docker CLI was not found. Install/start Docker Desktop, or rerun with -SkipDependencies if services are already available."
    }

    docker info *> $null
    if ($LASTEXITCODE -ne 0) {
        throw "Docker Desktop is not running. Start Docker Desktop, wait until it is ready, then rerun this script."
    }

    $composeArgs = @("compose")
    if (Test-Path -LiteralPath $EnvFile) {
        $composeArgs += @("--env-file", $EnvFile)
    }
    $composeArgs += @("-f", $ComposeFile, "up", "-d", "postgres", "redis", "weaviate")

    & docker @composeArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to start required Docker services."
    }

    $deadline = (Get-Date).AddSeconds(60)
    do {
        $dbStatus = & docker inspect --format "{{.State.Health.Status}}" aifb-postgres 2>$null
        if ($dbStatus -eq "healthy") {
            break
        }

        if ((Get-Date) -ge $deadline) {
            throw "PostgreSQL did not become healthy within 60 seconds. Check with: docker logs aifb-postgres"
        }

        Start-Sleep -Seconds 2
    } while ($true)
}

try {
    $existingHealth = Invoke-RestMethod -Uri "http://localhost:8000/health" -Method GET -TimeoutSec 3
    if ($existingHealth.status) {
        throw "A backend is already responding at http://localhost:8000 with status '$($existingHealth.status)'. Use that service, or stop the running backend/container before starting a local backend."
    }
} catch {
    if ($_.Exception.Message -like "A backend is already responding*") {
        throw
    }
}

$port8000 = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($null -ne $port8000) {
    $processName = "unknown"
    try {
        $processName = (Get-Process -Id $port8000.OwningProcess -ErrorAction Stop).ProcessName
    } catch {
        $processName = "pid $($port8000.OwningProcess)"
    }

    throw "Port 8000 is already in use by $processName. Stop the running backend/container first, or use the existing http://localhost:8000 service."
}

& $Python -m uvicorn backend.api.app:app --host 0.0.0.0 --port 8000
