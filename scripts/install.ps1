param(
  [ValidateSet("light", "lightgbm", "ml-cpu")]
  [string]$Tier = "light",
  [string]$Prefix = "",
  [string]$BinDir = "",
  [string]$From = "",
  [switch]$WithGrammars,
  [switch]$DryRun,
  [switch]$VerifyOnly,
  [switch]$SkipDoctor,
  [switch]$NoSetupHint,
  [switch]$Help
)

$ErrorActionPreference = "Stop"

function Show-Usage {
  Write-Host @"
Usage: scripts\install.ps1 [options]

Options:
  -Tier light|lightgbm|ml-cpu  Runtime tier (default: light, zero-ML core + [mcp])
  -Prefix DIR                  Isolated install root (default: %LOCALAPPDATA%\ontograph)
  -BinDir DIR                  Stable executable directory (default: %LOCALAPPDATA%\ontograph\bin)
  -From PATH                   Wheel file or local OntoGraph checkout directory
  -DryRun                      Print detected environment and plan without modifying disk
  -VerifyOnly                  Verify an existing installation without reinstalling
  -SkipDoctor                  Skip 'ontograph doctor --mcp' health check
  -NoSetupHint                 Suppress post-install 'ontograph setup' hint
  -Help                        Show this help
"@
}

if ($Help) {
  Show-Usage
  exit 0
}

if (-not $Prefix) {
  if ($env:ONTOGRAPH_HOME) {
    $Prefix = $env:ONTOGRAPH_HOME
  } elseif ($env:LOCALAPPDATA) {
    $Prefix = Join-Path $env:LOCALAPPDATA "ontograph"
  } else {
    $Prefix = Join-Path $HOME ".local\share\ontograph"
  }
}

if (-not $BinDir) {
  if ($env:ONTOGRAPH_BIN_DIR) {
    $BinDir = $env:ONTOGRAPH_BIN_DIR
  } else {
    $BinDir = Join-Path $Prefix "bin"
  }
}

$RepoRoot = ""
if ($PSScriptRoot) {
  $candRoot = Split-Path -Parent $PSScriptRoot
  if ($candRoot -and (Test-Path (Join-Path $candRoot "pyproject.toml"))) {
    $RepoRoot = (Resolve-Path $candRoot).Path
  }
}

if (-not $From) {
  if ($RepoRoot) {
    $From = $RepoRoot
  } else {
    throw "Pass -From C:\path\to\ontograph-checkout-or-wheel or run from an OntoGraph checkout."
  }
}

if ($From -match "://") {
  throw "Remote URL sources are refused by default; clone/download a verified checkout or wheel first."
}
if ($From.StartsWith("-")) {
  throw "Invalid -From path starting with '-': $From"
}
if (-not (Test-Path $From)) {
  throw "-From path does not exist: $From"
}
$FromResolved = (Resolve-Path $From).Path.TrimEnd("\", "/")
$FromItem = Get-Item $FromResolved
$Extras = if ($WithGrammars) { "mcp,grammars" } else { "mcp" }
if ($FromItem.PSIsContainer) {
  if (-not (Test-Path (Join-Path $FromResolved "pyproject.toml"))) {
    throw "-From directory does not contain pyproject.toml: $FromResolved"
  }
  $InstallTarget = "${FromResolved}[${Extras}]"
} elseif ($FromResolved.ToLower().EndsWith(".whl")) {
  $InstallTarget = "${FromResolved}[${Extras}]"
} else {
  throw "-From must be a local OntoGraph checkout directory or .whl file: $FromResolved"
}

function Find-Python311 {
  $candidates = @(
    @{ Cmd = "py"; Args = @("-3.12") },
    @{ Cmd = "py"; Args = @("-3.11") },
    @{ Cmd = "py"; Args = @("-3") },
    @{ Cmd = "python3.12"; Args = @() },
    @{ Cmd = "python3.11"; Args = @() },
    @{ Cmd = "python3"; Args = @() },
    @{ Cmd = "python"; Args = @() }
  )
  foreach ($c in $candidates) {
    $cmdInfo = Get-Command $c.Cmd -ErrorAction SilentlyContinue
    if (-not $cmdInfo) { continue }
    # Skip Windows Store execution alias stubs that exit 9009 / open Store.
    if ($cmdInfo.Source -and $cmdInfo.Source -match "\\Microsoft\\WindowsApps\\python") {
      continue
    }
    try {
      $probe = & $cmdInfo.Source @($c.Args) -c "import sys; print(sys.executable) if sys.version_info >= (3, 11) else sys.exit(1)" 2>$null
      if ($LASTEXITCODE -eq 0 -and $probe) {
        $exePath = ($probe | Select-Object -First 1).ToString().Trim()
        if ($exePath -and (Test-Path $exePath)) {
          return $exePath
        }
      }
    } catch {
      continue
    }
  }
  return $null
}

$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
$UvBin = if ($uvCmd) { $uvCmd.Source } else { $null }
$PyBin = Find-Python311

$VenvDir = Join-Path $Prefix "venv"
$StageDir = Join-Path $Prefix "venv.staging"
$PrevDir = Join-Path $Prefix "venv.prev"
$StateFile = Join-Path $Prefix ".install_state.json"
$Wrapper = Join-Path $BinDir "ontograph.cmd"
$Arch = if ($env:PROCESSOR_ARCHITECTURE) { $env:PROCESSOR_ARCHITECTURE } else { "unknown" }

Write-Host "OntoGraph Native Windows Installer"
Write-Host "  OS/Arch:       windows/$Arch"
Write-Host "  Tier:          $Tier (auto ranking policy default; no model weights downloaded)"
Write-Host "  Install dir:   $Prefix"
Write-Host "  Executable:    $Wrapper"
Write-Host "  Source:        $FromResolved"
Write-Host "  uv found:      $(if ($UvBin) { $UvBin } else { 'no' })"
Write-Host "  Python 3.11+:  $(if ($PyBin) { $PyBin } else { 'missing' })"

if ($DryRun) {
  Write-Host "  Mode:          dry-run (no files modified)"
  if (-not $PyBin -and $UvBin) {
    Write-Host "  Plan:          would provision Python 3.12 via uv"
  } elseif (-not $PyBin) {
    Write-Host "  Plan:          Python 3.11+ required (install Python 3.11+ or uv)"
    exit 1
  }
  Write-Host "  Plan:          stage isolated venv -> install '$InstallTarget' -> atomic swap -> write '$Wrapper' -> doctor --mcp"
  if ($Tier -ne "light") {
    Write-Host "  Plan:          run '$Wrapper runtime install-ml --tier $Tier --install-root $Prefix'"
  }
  exit 0
}

if ($VerifyOnly) {
  if (-not (Test-Path $Wrapper)) {
    Write-Error "Executable not found at $Wrapper"
    exit 1
  }
  & $Wrapper doctor --mcp
  exit $LASTEXITCODE
}

function Write-InstallState([string]$Status, [string]$Message) {
  $stateObj = @{
    status = $Status
    tier = $Tier
    os = "windows"
    arch = $Arch
    message = $Message
  } | ConvertTo-Json -Depth 3
  $tmp = "$StateFile.tmp"
  [System.IO.File]::WriteAllText($tmp, $stateObj + "`r`n", (New-Object System.Text.UTF8Encoding($false)))
  Move-Item -Force $tmp $StateFile
}

function Write-WrapperCmd([string]$PythonExe) {
  $escPy = $PythonExe.Replace("%", "%%")
  $lines = @(
    "@echo off",
    "setlocal DisableDelayedExpansion",
    "`"$escPy`" -m ontograph %*",
    "exit /b %ERRORLEVEL%"
  )
  $content = ($lines -join "`r`n") + "`r`n"
  $tmp = "$Wrapper.$PID.tmp"
  [System.IO.File]::WriteAllText($tmp, $content, (New-Object System.Text.UTF8Encoding($false)))
  Move-Item -Force $tmp $Wrapper
}

function Invoke-Checked([string]$Exe, [string[]]$Arguments, [string]$Label) {
  & $Exe @Arguments
  if ($LASTEXITCODE -ne 0) {
    throw "$Label failed with exit code $LASTEXITCODE"
  }
}

New-Item -ItemType Directory -Force -Path $Prefix, $BinDir | Out-Null

if (Test-Path $StateFile) {
  try {
    $prevState = Get-Content $StateFile -Raw | ConvertFrom-Json
    if ($prevState.status -in @("staging", "failed")) {
      Write-Host "  Recovering from prior interrupted install ($($prevState.status))..."
      if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir }
      if ((-not (Test-Path $VenvDir)) -and (Test-Path $PrevDir)) {
        Move-Item $PrevDir $VenvDir
      }
    }
  } catch {
  }
}

if (-not $PyBin) {
  if ($UvBin) {
    Write-Host "  Provisioning Python 3.12 with uv..."
    Invoke-Checked $UvBin @("python", "install", "3.12") "uv python install 3.12"
    $foundPy = & $UvBin python find 3.12
    if ($LASTEXITCODE -ne 0 -or -not $foundPy) {
      throw "uv failed to locate provisioned Python 3.12."
    }
    $PyBin = ($foundPy | Select-Object -First 1).ToString().Trim()
  } else {
    throw "Python 3.11+ is required (install Python 3.11+ from python.org or install uv first)."
  }
}

if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir }
Write-InstallState "staging" "creating_isolated_venv"

try {
  $StagePy = Join-Path $StageDir "Scripts\python.exe"
  if ($UvBin) {
    Invoke-Checked $UvBin @("venv", $StageDir, "--python", $PyBin) "uv venv"
    & $UvBin pip install --python $StagePy --no-sources $InstallTarget
    if ($LASTEXITCODE -ne 0) {
      Invoke-Checked $UvBin @("pip", "install", "--python", $StagePy, $InstallTarget) "uv pip install"
    }
  } else {
    Invoke-Checked $PyBin @("-m", "venv", $StageDir) "python -m venv"
    Invoke-Checked $StagePy @("-m", "pip", "install", "--no-input", $InstallTarget) "pip install"
  }

  if (-not (Test-Path $StagePy)) {
    throw "Staged install did not produce $StagePy"
  }
  Invoke-Checked $StagePy @("-c", "import ontograph") "ontograph import verification"

  if (Test-Path $PrevDir) { Remove-Item -Recurse -Force $PrevDir }
  if (Test-Path $VenvDir) {
    Move-Item $VenvDir $PrevDir
  }
  try {
    Move-Item $StageDir $VenvDir
  } catch {
    if ((-not (Test-Path $VenvDir)) -and (Test-Path $PrevDir)) {
      Move-Item $PrevDir $VenvDir
    }
    throw
  }
  if (Test-Path $PrevDir) {
    Remove-Item -Recurse -Force $PrevDir -ErrorAction SilentlyContinue
  }

  $VenvPy = Join-Path $VenvDir "Scripts\python.exe"
  Write-WrapperCmd $VenvPy

  if ($Tier -ne "light") {
    $rtArgs = @("runtime", "install-ml", "--tier", $Tier, "--install-root", $Prefix, "--from", $InstallTarget)
    $reqCandidate = Join-Path $FromResolved "requirements-ml-cpu.txt"
    if ($Tier -eq "ml-cpu" -and (Test-Path $reqCandidate)) {
      $rtArgs += @("--requirements", $reqCandidate)
    }
    Invoke-Checked $Wrapper $rtArgs "runtime install-ml"
    $MlPy = Join-Path $Prefix "ml-venv\Scripts\python.exe"
    if (Test-Path $MlPy) {
      Invoke-Checked $MlPy @("-c", "import ontograph") "ml-venv import verification"
      Write-WrapperCmd $MlPy
    }
  }

  $ModelSrc = Join-Path $FromResolved "artifacts\models\compact_typed_s42_full_v1"
  if ($FromItem.PSIsContainer -and (Test-Path $ModelSrc)) {
    $ModelDst = Join-Path $Prefix "models\compact_typed_s42_full_v1"
    New-Item -ItemType Directory -Force -Path $ModelDst | Out-Null
    Copy-Item -Force -Path (Join-Path $ModelSrc "*") -Destination $ModelDst
    Write-Host "  [OK] Provisioned local Pure-NumPy Compact GNN weights into $ModelDst"
  }

  Write-InstallState "complete" "ok"
} catch {
  if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir -ErrorAction SilentlyContinue }
  if ((-not (Test-Path $VenvDir)) -and (Test-Path $PrevDir)) {
    Move-Item $PrevDir $VenvDir -ErrorAction SilentlyContinue
  }
  Write-InstallState "failed" ($_.Exception.Message)
  throw
}

Write-Host "  [OK] Installed OntoGraph into $VenvDir"
Write-Host "  [OK] Executable ready at $Wrapper"

if (-not $SkipDoctor) {
  & $Wrapper doctor --mcp
  if ($LASTEXITCODE -ne 0) {
    throw "ontograph doctor --mcp failed with exit code $LASTEXITCODE"
  }
}

$pathEntries = ($env:PATH -split ";") | ForEach-Object { $_.TrimEnd("\") }
$normBin = $BinDir.TrimEnd("\")
if (-not ($pathEntries -contains $normBin)) {
  Write-Host "  Note: add '$BinDir' to your User PATH, e.g.:"
  Write-Host "    [Environment]::SetEnvironmentVariable('Path', [Environment]::GetEnvironmentVariable('Path', 'User') + ';$BinDir', 'User')"
}

if (-not $NoSetupHint) {
  Write-Host "  Next: run '$Wrapper setup --client <ide> --workspace C:\path\to\project' (or add --dynamic)."
}
