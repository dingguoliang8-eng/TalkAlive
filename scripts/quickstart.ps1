$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..")).Path
Set-Location $RepoRoot

$Port = if ($env:TALKALIVE_PORT) { $env:TALKALIVE_PORT } else { "8000" }
$BindHost = if ($env:TALKALIVE_HOST) { $env:TALKALIVE_HOST } else { "0.0.0.0" }

if (-not $env:LIPSYNC_BACKEND) { $env:LIPSYNC_BACKEND = "mock" }
if (-not $env:ASR_PROVIDER) { $env:ASR_PROVIDER = "off" }
if (-not $env:TTS_PROVIDER) { $env:TTS_PROVIDER = "edge_tts" }

Write-Host "============================================================"
Write-Host " TalkAlive 60-Second GPU-Free Quickstart"
Write-Host "   LIPSYNC_BACKEND : $($env:LIPSYNC_BACKEND)"
Write-Host "   ASR_PROVIDER    : $($env:ASR_PROVIDER)"
Write-Host "   TTS_PROVIDER    : $($env:TTS_PROVIDER)"
Write-Host "   URL             : http://localhost:$Port"
Write-Host "============================================================"

function Resolve-Python311 {
    $candidates = @(
        @{ Cmd = "py"; Args = @("-3") },
        @{ Cmd = "py"; Args = @("-3.12") },
        @{ Cmd = "py"; Args = @("-3.11") },
        @{ Cmd = "py"; Args = @("-3.13") },
        @{ Cmd = "python"; Args = @() },
        @{ Cmd = "python3"; Args = @() }
    )
    $probe = "import sys; print(sys.executable) if sys.version_info >= (3, 11) else sys.exit(1)"

    foreach ($item in $candidates) {
        $cmdInfo = Get-Command $item.Cmd -ErrorAction SilentlyContinue
        if (-not $cmdInfo) {
            continue
        }
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $output = & $cmdInfo.Source @($item.Args) -c $probe 2>$null
            $code = $LASTEXITCODE
        } catch {
            $output = $null
            $code = 1
        } finally {
            $ErrorActionPreference = $prevEap
        }
        if ($code -eq 0 -and $output) {
            $exePath = ($output | Select-Object -First 1).ToString().Trim()
            if ($exePath -and (Test-Path $exePath)) {
                return $exePath
            }
        }
    }
    return $null
}

$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$UvCmd = Get-Command uv -ErrorAction SilentlyContinue

if (-not (Test-Path $VenvPython)) {
    $PythonExe = Resolve-Python311
    if ($UvCmd) {
        Write-Host "[quickstart] Creating .venv with uv..."
        if ($PythonExe) {
            & $UvCmd.Source venv --python $PythonExe .venv
        } else {
            & $UvCmd.Source venv --python 3.12 .venv
        }
        if ($LASTEXITCODE -ne 0) {
            Write-Error "[quickstart] Failed to create .venv with uv (exit code $LASTEXITCODE)."
            exit $LASTEXITCODE
        }
    } elseif ($PythonExe) {
        Write-Host "[quickstart] Creating .venv with $PythonExe..."
        & $PythonExe -m venv .venv
        if ($LASTEXITCODE -ne 0) {
            Write-Error "[quickstart] Failed to create .venv (exit code $LASTEXITCODE)."
            exit $LASTEXITCODE
        }
    } else {
        Write-Host "[quickstart] ERROR: Python >= 3.11 is required but was not found." -ForegroundColor Red
        Write-Host "  Install Python 3.11+ from https://www.python.org/downloads/ (check 'Add python.exe to PATH')"
        Write-Host "  or run: winget install Python.Python.3.12"
        exit 1
    }
}

if (-not (Test-Path $VenvPython)) {
    Write-Host "[quickstart] ERROR: Expected virtualenv Python not found at $VenvPython" -ForegroundColor Red
    exit 1
}

$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $VenvPython -c "import fastapi, uvicorn, pydantic, yaml, httpx, websockets, edge_tts" 2>$null
$depsCheckCode = $LASTEXITCODE
$ErrorActionPreference = $prevEap

if ($depsCheckCode -ne 0) {
    Write-Host "[quickstart] Installing runtime dependencies..."
    if ($UvCmd) {
        & $UvCmd.Source pip install --python $VenvPython -e .
    } else {
        & $VenvPython -m pip install -e .
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[quickstart] ERROR: Failed to install dependencies (exit code $LASTEXITCODE)." -ForegroundColor Red
        exit $LASTEXITCODE
    }
}

Write-Host "[quickstart] Starting TalkAlive server on http://localhost:$Port ..."
& $VenvPython -m uvicorn runtime.server:app --host $BindHost --port $Port
exit $LASTEXITCODE
