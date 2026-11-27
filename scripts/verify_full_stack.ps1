#requires -Version 7.0
<#
.SYNOPSIS
  Repeatable ACIS full-stack verification on Windows.

.DESCRIPTION
  Starts an isolated Docker Compose stack (API + Qdrant + Neo4j), initialises
  Qdrant/Neo4j, asserts the real-backend diagnosis contract, and runs the
  browser E2E suite against the Docker-served frontend.

  Evidence is written under results/fullstack-verify/<RunId>/.

.EXAMPLE
  pwsh -File scripts/verify_full_stack.ps1

.EXAMPLE
  pwsh -File scripts/verify_full_stack.ps1 -AgriKgDir data/Agriculture_KnowledgeGraph-master
#>
param(
    [string]$RunId = (Get-Date -Format 'yyyyMMdd-HHmmss'),
    [int]$ApiPort = 18080,
    [int]$QdrantPort = 16333,
    [int]$Neo4jHttpPort = 17475,
    [int]$Neo4jBoltPort = 17687,
    [string]$ApiKey = 'acis-fullstack-verify-key-0123456789abcdef',
    [string]$Neo4jPassword = 'acis-verify-neo4j-password',
    [string]$AgriKgDir = '',
    [switch]$SkipBuild,
    [switch]$SkipE2E,
    [switch]$Keep
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Project = "acis-verify-$($RunId.ToLower())"
$Evidence = Join-Path $Root "results/fullstack-verify/$RunId"
$DataDir = Join-Path $Evidence 'data'
$ApiBase = "http://127.0.0.1:$ApiPort"
$Python = Join-Path $Root '.venv/Scripts/python.exe'
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

$env:ACIS_API_KEY = $ApiKey
$env:NEO4J_PASSWORD = $Neo4jPassword
$env:ACIS_API_PORT = "$ApiPort"
$env:ACIS_QDRANT_PORT = "$QdrantPort"
$env:ACIS_NEO4J_HTTP_PORT = "$Neo4jHttpPort"
$env:ACIS_NEO4J_BOLT_PORT = "$Neo4jBoltPort"
$env:ACIS_API_DATA_DIR = $DataDir
$env:PYTHONIOENCODING = 'utf-8'

function Invoke-Compose {
    param([string[]]$Arguments)
    Write-Host ("+ docker compose " + ($Arguments -join ' '))
    & docker compose -p $Project -f docker-compose.yml -f docker-compose.verify.yml @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose failed ($LASTEXITCODE): $($Arguments -join ' ')"
    }
}

function Wait-Service {
    param([string]$Url, [int]$TimeoutSeconds = 180, [string]$Label = 'service')
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 5
            if ($response.StatusCode -eq 200) {
                Write-Host "ready: $Label ($Url)"
                return
            }
        } catch {
            # Keep polling until the deadline.
        }
        Start-Sleep -Seconds 2
    }
    throw "$Label did not become ready: $Url"
}

function Get-Neo4jCounts {
    $code = "import json,os;from neo4j import GraphDatabase;d=GraphDatabase.driver('bolt://neo4j:7687',auth=('neo4j',os.environ['NEO4J_PASSWORD']));s=d.session();n=s.run('MATCH (n) RETURN count(n) AS c').single()['c'];r=s.run('MATCH ()-[x]->() RETURN count(x) AS c').single()['c'];ds=s.run('MATCH (d:Disease) RETURN count(d) AS c').single()['c'];print(json.dumps({'nodes':n,'rels':r,'diseases':ds}));d.close()"
    $raw = & docker compose -p $Project -f docker-compose.yml -f docker-compose.verify.yml exec -T api python -c $code 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "failed to read Neo4j counts: $($raw -join ' | ')"
    }
    $jsonLine = @($raw | ForEach-Object { "$_" } | Where-Object { $_.TrimStart().StartsWith('{') }) |
        Select-Object -Last 1
    if (-not $jsonLine) {
        throw "Neo4j count output was not JSON: $($raw -join ' | ')"
    }
    return ($jsonLine | ConvertFrom-Json)
}

$passed = $false
$failure = $null
$e2eExit = $null
$summary = [ordered]@{
    run_id     = $RunId
    started_at = (Get-Date).ToUniversalTime().ToString('o')
    project    = $Project
    api_base   = $ApiBase
    ports      = [ordered]@{
        api         = $ApiPort
        qdrant      = $QdrantPort
        neo4j_http  = $Neo4jHttpPort
        neo4j_bolt  = $Neo4jBoltPort
    }
    agrikg     = if ($AgriKgDir) { $AgriKgDir } else { 'seed' }
}

try {
    & docker info --format '{{.ServerVersion}}'
    if ($LASTEXITCODE -ne 0) { throw 'Docker daemon is not reachable' }
    Invoke-Compose -Arguments @('config', '--quiet')
    if (-not $SkipBuild) { Invoke-Compose -Arguments @('build', 'api') }
    Invoke-Compose -Arguments @('up', '-d')

    Wait-Service -Url "$ApiBase/health" -TimeoutSeconds 180 -Label 'api'
    Wait-Service -Url "http://127.0.0.1:$QdrantPort/healthz" -TimeoutSeconds 120 -Label 'qdrant'

    $summary.neo4j_before = Get-Neo4jCounts
    Invoke-Compose -Arguments @('exec', '-T', 'api', 'python', '-m', 'acis.knowledge.rag.retriever', '--index')

    if ($AgriKgDir) {
        $resolved = (Resolve-Path $AgriKgDir).Path.Replace('\', '/')
        Invoke-Compose -Arguments @(
            'run', '--rm', '-T', '--volume', "${resolved}:/agrikg:ro",
            '--entrypoint', 'python', 'api', 'scripts/import_agrikg.py',
            '--repo-dir', '/agrikg', '--disease-only', '--clean', '--yes'
        )
    } else {
        $seed = @'
import os
from neo4j import GraphDatabase

driver = GraphDatabase.driver("bolt://neo4j:7687", auth=("neo4j", os.environ["NEO4J_PASSWORD"]))
session = driver.session()
session.run("MERGE (d:Disease {title:'番茄叶霉病'}) SET d.detail='番茄叶片出现黄斑，叶背有灰色霉层，高湿条件下易发'").consume()
session.run("MERGE (e:HudongItem {title:'加强通风降湿'})").consume()
session.run("MATCH (d:Disease {title:'番茄叶霉病'}), (e:HudongItem {title:'加强通风降湿'}) MERGE (d)-[:RELATION {type:'防治'}]->(e)").consume()
driver.close()
print("seeded")
'@
        Invoke-Compose -Arguments @('exec', '-T', 'api', 'python', '-c', $seed)
    }

    $summary.neo4j_after = Get-Neo4jCounts
    if ($summary.neo4j_after.diseases -le 0) {
        throw 'Neo4j has no :Disease nodes after initialisation'
    }

    $checkOut = Join-Path $Evidence 'api-checks.json'
    $checkArgs = @(
        'scripts/check_fullstack_api.py',
        '--api-base', $ApiBase,
        '--api-key', $ApiKey,
        '--out', $checkOut,
        '--qdrant-url', "http://127.0.0.1:$QdrantPort"
    )
    if ($AgriKgDir) { $checkArgs += '--real-agrikg' }
    & $Python @checkArgs
    if ($LASTEXITCODE -ne 0) { throw 'API contract checks failed' }
    $apiChecks = Get-Content $checkOut -Raw -Encoding utf8 | ConvertFrom-Json
    $summary.qdrant = $apiChecks.qdrant
    $summary.checks = $apiChecks.checks
    $summary.diagnosis = $apiChecks.diagnosis

    if (-not $SkipE2E) {
        $e2eDir = Join-Path $Evidence 'e2e'
        New-Item -ItemType Directory -Force -Path $e2eDir | Out-Null
        $env:ACIS_E2E_ARTIFACT_DIR = $e2eDir
        $env:ACIS_E2E_OWNERSHIP_TOKEN = "fullstack-$([guid]::NewGuid())"
        $env:ACIS_E2E_EXTERNAL_BASE_URL = $ApiBase
        $env:ACIS_E2E_API_KEY = $ApiKey
        $env:ACIS_E2E_PORT = "$ApiPort"
        Remove-Item Env:ACIS_E2E_RUNTIME_DIR -ErrorAction SilentlyContinue
        Push-Location (Join-Path $Root 'web')
        try {
            & node 'node_modules/@playwright/test/cli.js' test
            $e2eExit = $LASTEXITCODE
        } finally {
            Pop-Location
        }
        if ($e2eExit -ne 0) { throw "browser E2E failed ($e2eExit)" }
        $summary.e2e = [ordered]@{
            exit_code = $e2eExit
            results   = (Join-Path $e2eDir 'results.json')
        }
    }

    $passed = $true
} catch {
    $failure = $_.Exception.Message
    try {
        $logs = & docker compose -p $Project -f docker-compose.yml -f docker-compose.verify.yml logs --no-color --tail=200 2>&1
        $logs | Set-Content -Path (Join-Path $Evidence 'compose.log') -Encoding utf8
    } catch {
        # Logging is best-effort; keep the original failure.
    }
} finally {
    if (-not $Keep) {
        & docker compose -p $Project -f docker-compose.yml -f docker-compose.verify.yml down -v --remove-orphans 2>&1 | Out-Null
    }
    $summary.finished_at = (Get-Date).ToUniversalTime().ToString('o')
    $summary.passed = $passed
    if ($failure) { $summary.failure = $failure }
    $summary | ConvertTo-Json -Depth 20 | Set-Content -Path (Join-Path $Evidence 'summary.json') -Encoding utf8
    $summary | ConvertTo-Json -Depth 20
}

if (-not $passed) {
    Write-Error "full-stack verification failed: $failure"
    exit 1
}
Write-Host "full-stack verification passed; evidence: $Evidence"
exit 0
