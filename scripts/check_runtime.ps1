param(
    [string]$BaseUrl = "http://127.0.0.1:8000",
    [int]$TimeoutSec = 10
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Net.Http -ErrorAction Stop

$handler = New-Object System.Net.Http.HttpClientHandler
$handler.UseProxy = $false
$handler.UseCookies = $true
$handler.CookieContainer = New-Object System.Net.CookieContainer
$client = New-Object System.Net.Http.HttpClient($handler)
$client.Timeout = [TimeSpan]::FromSeconds($TimeoutSec)

try {
    $health = $client.GetAsync("$BaseUrl/health").GetAwaiter().GetResult()
    if ([int]$health.StatusCode -ne 200) {
        throw "GET /health -> HTTP $([int]$health.StatusCode)"
    }

    $sessionBody = New-Object System.Net.Http.StringContent("")
    $session = $client.PostAsync("$BaseUrl/session", $sessionBody).GetAwaiter().GetResult()
    if ([int]$session.StatusCode -ne 200) {
        throw "POST /session -> HTTP $([int]$session.StatusCode)"
    }

    $decisions = $client.GetAsync("$BaseUrl/decisions?limit=1").GetAwaiter().GetResult()
    if ([int]$decisions.StatusCode -ne 200) {
        throw "GET /decisions with session cookie -> HTTP $([int]$decisions.StatusCode)"
    }

    $root = $client.GetAsync("$BaseUrl/").GetAwaiter().GetResult()
    $rootBody = $root.Content.ReadAsStringAsync().GetAwaiter().GetResult()
    if ([int]$root.StatusCode -ne 200 -or $rootBody -notmatch 'id="app"') {
        throw "GET / did not serve the Vue shell"
    }

    Write-Host "[ACIS] runtime self-check passed: health + session + protected API + frontend" -ForegroundColor Green
    exit 0
} catch {
    Write-Host "[ACIS] runtime self-check failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
} finally {
    $sessionBody = $null
    $client.Dispose()
    $handler.Dispose()
}
