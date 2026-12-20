# Lance Grafana en LOCAL (PC Windows) avec les fichiers "as Code" du depot.
# Prerequis :
#   1. Grafana decompresse dans %USERPROFILE%\tools\grafana*  (ou passer -GrafanaHome)
#   2. Tunnel SSH ouvert dans une AUTRE fenetre :
#      ssh -i <cle> -N -L 9090:localhost:9090 rssp@c220g1-031119.wisc.cloudlab.us
# Usage :
#   powershell -ExecutionPolicy Bypass -File dashboards\dev\start-grafana-local.ps1
param([string]$GrafanaHome)

$ErrorActionPreference = "Stop"
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path

if (-not $GrafanaHome) {
    $found = Get-ChildItem "$env:USERPROFILE\tools" -Directory -Filter "grafana*" -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $found) { throw "Grafana introuvable dans $env:USERPROFILE\tools (utiliser -GrafanaHome)." }
    $GrafanaHome = $found.FullName
}

$exe = Join-Path $GrafanaHome "bin\grafana.exe"
$args_ = @("server", "--homepath", $GrafanaHome)
if (-not (Test-Path $exe)) {
    $exe = Join-Path $GrafanaHome "bin\grafana-server.exe"
    $args_ = @("--homepath", $GrafanaHome)
}
if (-not (Test-Path $exe)) { throw "Executable Grafana introuvable dans $GrafanaHome\bin" }

$dataDir = Join-Path $env:USERPROFILE "aiops-grafana-data"
New-Item -ItemType Directory -Force $dataDir | Out-Null

# Configuration via variables d'environnement (aucun secret dans Git)
$env:GF_PATHS_PROVISIONING = Join-Path $repo "dashboards\provisioning"
$env:GF_PATHS_DATA         = $dataDir
$env:GF_PATHS_LOGS         = Join-Path $dataDir "log"
$env:GF_SERVER_HTTP_ADDR   = "127.0.0.1"
$env:GF_SERVER_HTTP_PORT   = "3000"
$env:GF_ANALYTICS_REPORTING_ENABLED = "false"
$env:PROMETHEUS_URL        = "http://localhost:9090"
# PostgreSQL (lecture seule, role aiops_grafana) : via un 2e tunnel SSH vers le port 5432.
# Le compte et le mot de passe ne sont JAMAIS dans Git : definis-les avant de lancer ce script
#   $env:AIOPS_PG_GRAFANA_USER = "..." ; $env:AIOPS_PG_GRAFANA_PASSWORD = "..."
if (-not $env:AIOPS_PG_HOST)    { $env:AIOPS_PG_HOST    = "localhost:5432" }
if (-not $env:AIOPS_PG_SSLMODE) { $env:AIOPS_PG_SSLMODE = "disable" }
$env:DASHBOARDS_DIR        = (Join-Path $repo "dashboards\dashboards") -replace '\\', '/'

$tunnel = Test-NetConnection -ComputerName localhost -Port 9090 -InformationLevel Quiet -WarningAction SilentlyContinue
if (-not $tunnel) {
    Write-Warning "Aucun Prometheus sur localhost:9090 : ouvre d'abord le tunnel SSH. Les graphiques afficheront UNKNOWN / No data."
}

if (-not $env:AIOPS_PG_GRAFANA_USER) {
    Write-Warning "AIOPS_PG_GRAFANA_USER non defini : le dashboard 'Incidents et ML' affichera une erreur de source (normal tant que la base n'est pas accessible)."
}

Write-Host "Grafana : $GrafanaHome"
Write-Host "Dashboards : $env:DASHBOARDS_DIR"
Write-Host "Ouvre http://127.0.0.1:3000  (premier login : admin / admin, puis choisis ton mot de passe)"
& $exe @args_
