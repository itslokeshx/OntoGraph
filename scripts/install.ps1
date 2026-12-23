# Native Windows installer skeleton (UNVERIFIED on native Windows; WSL2 + scripts/install.sh is recommended).
param(
  [ValidateSet("light", "lightgbm", "ml-cpu")]
  [string]$Tier = "light",
  [string]$Prefix = $(Join-Path $env:LOCALAPPDATA "ontograph"),
  [string]$BinDir = $(Join-Path $env:LOCALAPPDATA "ontograph\bin"),
  [string]$From = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path,
  [switch]$DryRun
)

$ErrorActionPreference = "Stop"
Write-Host "OntoGraph Windows Installer (UNVERIFIED — WSL2 with scripts/install.sh is recommended)"
Write-Host "  Tier: $Tier | Prefix: $Prefix | BinDir: $BinDir | Source: $From"

if ($DryRun) {
  Write-Host "  Dry run: no files modified."
  exit 0
}

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { throw "Python 3.11+ is required." }

$venv = Join-Path $Prefix "venv"
$stage = Join-Path $Prefix "venv.staging"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force -Path $Prefix, $BinDir | Out-Null
& $py.Source -m venv $stage
$stagePy = Join-Path $stage "Scripts\python.exe"
& $stagePy -m pip install --no-input "$From[mcp]"
if (Test-Path $venv) { Remove-Item -Recurse -Force $venv }
Move-Item $stage $venv

$wrapper = Join-Path $BinDir "ontograph.cmd"
Set-Content -Path $wrapper -Value "@echo off`r`n`"$venv\Scripts\python.exe`" -m ontograph %*`r`n" -Encoding ASCII
if ($Tier -ne "light") {
  & $wrapper runtime install-ml --tier $Tier --install-root $Prefix --from "$From[mcp]"
  if (Test-Path (Join-Path $Prefix "ml-venv\Scripts\python.exe")) {
    Set-Content -Path $wrapper -Value "@echo off`r`n`"$Prefix\ml-venv\Scripts\python.exe`" -m ontograph %*`r`n" -Encoding ASCII
  }
}
& $wrapper doctor --mcp
