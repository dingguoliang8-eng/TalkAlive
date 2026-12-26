param(
    [ValidateSet("", "cpu", "demo", "mock", "gpu")]
    [string]$Mode = "",
    [switch]$Help
)

$ErrorActionPreference = "Stop"

if ($Help) {
    Write-Host "Usage: .\scripts\quickstart.ps1 [-Mode cpu|demo|mock|gpu]"
    Write-Host "  cpu/demo/mock (default): Zero-GPU rehearsal mode (config/talkalive.example.yaml)."
    Write-Host "  gpu                    : All open-source zero-Key local stack (config/talkalive.gpu.yaml)."
    Write-Host "Priority: Explicit env vars > SQLite defaults in /admin#models > startup mode baseline."
    exit 0
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..")).Path
Set-Location $RepoRoot

$RawMode = if ($Mode) { $Mode } elseif ($env:TALKALIVE_START_MODE) { $env:TALKALIVE_START_MODE } else { "cpu" }
$RawMode = $RawMode.Trim().ToLowerInvariant()
switch ($RawMode) {
    { $_ -in @("", "cpu", "demo", "mock") } {
        $StartMode = "cpu"
        $BaselineFile = "config/talkalive.example.yaml"
    }
    "gpu" {
        $StartMode = "gpu"
        $BaselineFile = "config/talkalive.gpu.yaml"
    }
    default {
        Write-Host "[quickstart] ERROR: Invalid TALKALIVE_START_MODE='$RawMode'. Expected 'cpu' or 'gpu'." -ForegroundColor Red
        exit 2
    }
}

$Port = if ($env:TALKALIVE_PORT) { $env:TALKALIVE_PORT } else { "8000" }
$BindHost = if ($env:TALKALIVE_HOST) { $env:TALKALIVE_HOST } else { "127.0.0.1" }

# Pass ONLY TALKALIVE_START_MODE — do NOT unconditionally set LIPSYNC_BACKEND / ASR_PROVIDER / TTS_PROVIDER
# so persisted SQLite defaults in /admin#models stay higher priority than the startup mode baseline.
$env:TALKALIVE_START_MODE = $StartMode

function Test-HttpEndpoint([string]$Label, [string]$Url, [string]$Hint) {
    try {
        $resp = Invoke-WebRequest -Uri $Url -Method Get -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
        Write-Host "   [check] $Label : reachable (HTTP $($resp.StatusCode), $Url)"
    } catch {
        $status = $null
        if ($_.Exception.Response -and $_.Exception.Response.StatusCode) {
            $status = [int]$_.Exception.Response.StatusCode
        }
        if ($status) {
            Write-Host "   [check] $Label : reachable (HTTP $status, $Url)"
        } else {
            Write-Host "   [check] $Label : offline ($Url) - $Hint"
        }
    }
}

$AccelStatus = "not detected (CPU / Mock fallback)"
$NvidiaSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($NvidiaSmi) {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $GpuName = (& $NvidiaSmi.Source --query-gpu=name --format=csv,noheader 2>$null | Select-Object -First 1)
    $ErrorActionPreference = $prevEap
    if ($GpuName) { $AccelStatus = "CUDA: $($GpuName.ToString().Trim())" }
}

$AsrDisplay = if ($env:ASR_PROVIDER) { $env:ASR_PROVIDER } else { "<auto>" }
$TtsDisplay = if ($env:TTS_PROVIDER) { $env:TTS_PROVIDER } else { "<auto>" }
$LipDisplay = if ($env:LIPSYNC_BACKEND) { $env:LIPSYNC_BACKEND } else { "<auto>" }

Write-Host "============================================================"
Write-Host " TalkAlive Quickstart + Studio Admin"
Write-Host "   START_MODE      : $StartMode ($BaselineFile)"
Write-Host "   ACCELERATOR     : $AccelStatus"
Write-Host "   SLOT_OVERRIDES  : ASR=$AsrDisplay TTS=$TtsDisplay LIPSYNC=$LipDisplay"
Write-Host "   BIND_HOST       : $BindHost"
Write-Host "   Test Page       : http://localhost:$Port/"
Write-Host "   Studio Admin    : http://localhost:$Port/admin"
Write-Host "============================================================"

if ($StartMode -eq "gpu") {
    $OllamaUrl = if ($env:OLLAMA_BASE_URL) { $env:OLLAMA_BASE_URL.TrimEnd("/") } else { "http://127.0.0.1:11434/v1" }
    $OllamaProbe = ($OllamaUrl -replace "/v1$", "") + "/api/tags"
    $SenseVoiceProbe = if ($env:SENSEVOICE_URL) { $env:SENSEVOICE_URL } else { "http://127.0.0.1:50000/api/v1/asr" }
    $WorkerProbe = (if ($env:LIVETALKING_URL) { $env:LIVETALKING_URL.TrimEnd("/") } else { "http://127.0.0.1:8010" }) + "/health"
    Test-HttpEndpoint "Ollama" $OllamaProbe "start Ollama & pull qwen3.5:4b (or switch LLM in /admin#models)"
    Test-HttpEndpoint "SenseVoice" $SenseVoiceProbe "start SenseVoice on :50000 (or switch ASR in /admin#models)"
    Test-HttpEndpoint "LipSync Worker" $WorkerProbe "start MuseTalk 1.5 worker on :8010 (auto-falls back to Mock until ready)"
}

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

Write-Host "[quickstart] Starting TalkAlive server on http://${BindHost}:$Port ..."
& $VenvPython -m uvicorn runtime.server:app --host $BindHost --port $Port
exit $LASTEXITCODE
