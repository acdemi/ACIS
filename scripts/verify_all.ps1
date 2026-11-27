#requires -Version 7.0
<#
.SYNOPSIS
  Run all ACIS verification layers with one command.

.DESCRIPTION
  Layer 1: Ruff + pytest + Vitest + production build (fast, no external services)
  Layer 2: local real-API browser E2E (memory backends)
  Layer 3: Docker full-stack (real Qdrant/Neo4j + Docker-served frontend E2E)

  The Docker layer uses isolated ports so it does not collide with an already
  running local demo stack.

.EXAMPLE
  pwsh -File scripts/verify_all.ps1

.EXAMPLE
  pwsh -File scripts/verify_all.ps1 -SkipPytest
#>
param(
    [switch]$SkipPytest,
    [switch]$SkipDocker,
    [switch]$KeepDocker,
    [string]$AgriKgDir = '',
    [int]$DockerApiPort = 18090,
    [int]$DockerQdrantPort = 16350,
    [int]$DockerNeo4jHttpPort = 17492,
    [int]$DockerNeo4jBoltPort = 17699
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root '.venv/Scripts/python.exe'
$results = [System.Collections.Generic.List[object]]::new()

function Invoke-Step {
    param([string]$Name, [scriptblock]$Action)
    Write-Host ""
    Write-Host "=== $Name ===" -ForegroundColor Cyan
    $started = Get-Date
    & $Action
    if ($LASTEXITCODE -ne 0) {
        throw "$Name failed with exit code $LASTEXITCODE"
    }
    $results.Add([pscustomobject]@{
        step     = $Name
        seconds  = [math]::Round(((Get-Date) - $started).TotalSeconds, 1)
        exit_code = 0
    })
}

Push-Location $Root
try {
    Invoke-Step 'ruff' {
        & $Python -m ruff check acis tests scripts orchestrator.py ui
    }

    if (-not $SkipPytest) {
        Invoke-Step 'pytest' {
            & $Python -m pytest -q
        }
    }

    Invoke-Step 'vitest' {
        & npm --prefix web run test
    }

    Invoke-Step 'frontend-build' {
        & npm --prefix web run build
    }

    Invoke-Step 'local-e2e' {
        & npm --prefix web run test:e2e
    }

    if (-not $SkipDocker) {
        $dockerArgs = @(
            '-NoProfile', '-File', (Join-Path $Root 'scripts/verify_full_stack.ps1'),
            '-RunId', "verify-all-$(Get-Date -Format 'yyyyMMdd-HHmmss')",
            '-ApiPort', "$DockerApiPort",
            '-QdrantPort', "$DockerQdrantPort",
            '-Neo4jHttpPort', "$DockerNeo4jHttpPort",
            '-Neo4jBoltPort', "$DockerNeo4jBoltPort"
        )
        if ($AgriKgDir) { $dockerArgs += @('-AgriKgDir', $AgriKgDir) }
        if ($KeepDocker) { $dockerArgs += '-Keep' }
        Invoke-Step 'docker-fullstack' {
            & pwsh @dockerArgs
        }
    }
} finally {
    Pop-Location
    Write-Host ""
    Write-Host "=== verification summary ===" -ForegroundColor Cyan
    $results | Format-Table -AutoSize
}

Write-Host "all selected verification layers passed" -ForegroundColor Green
