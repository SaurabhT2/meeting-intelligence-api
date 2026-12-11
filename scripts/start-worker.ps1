$ErrorActionPreference = "Stop"

$launcherDir = $PSScriptRoot

# Support both layouts:
# 1) Git-free package: launcher and worker files are in one extracted directory.
# 2) Source checkout: this launcher lives in <repo>\scripts while the worker
#    package root (pyproject.toml, app/, src/) is the parent directory.
if (Test-Path (Join-Path $launcherDir "pyproject.toml") -PathType Leaf) {
    $bundleRoot = $launcherDir
    $scriptDir = $launcherDir
} elseif (Test-Path (Join-Path (Split-Path $launcherDir -Parent) "pyproject.toml") -PathType Leaf) {
    $bundleRoot = Split-Path $launcherDir -Parent
    $scriptDir = $launcherDir
} else {
    throw "Could not locate pyproject.toml beside the launcher or in its parent directory. Run this script from a complete source checkout or extracted worker package."
}
$expectedFiles = @(
    (Join-Path $bundleRoot "pyproject.toml"),
    (Join-Path $bundleRoot "app\worker\runner.py"),
    (Join-Path $bundleRoot "src\transcription_engine.py"),
    (Join-Path $scriptDir "start-worker-wsl.sh"),
    (Join-Path $scriptDir "ollama-wsl-relay.py")
)
foreach ($path in $expectedFiles) {
    if (-not (Test-Path $path -PathType Leaf)) {
        throw "Meeting Workspace package is incomplete. Missing: $path. Extract the complete ZIP and preserve its folder structure."
    }
}

$ollamaBase = "http://127.0.0.1:11434"
try {
    $ollama = Invoke-RestMethod -Uri "$ollamaBase/api/tags" -TimeoutSec 8
} catch {
    throw "Ollama is not reachable on this PC. Start the Ollama Windows app and confirm http://127.0.0.1:11434 is available."
}
$modelName = "qwen2.5:7b"
$embeddingModel = "nomic-embed-text"
$installedModels = @($ollama.models | ForEach-Object { [string]$_.name })
if (-not ($installedModels | Where-Object { $_ -eq $modelName -or $_.StartsWith($modelName + ":") })) {
    throw "Ollama model '$modelName' is missing. Run 'ollama pull $modelName' once, then start Meeting Workspace again."
}
if (-not ($installedModels | Where-Object { $_ -eq $embeddingModel -or $_.StartsWith($embeddingModel + ":") })) {
    throw "Ollama embedding model '$embeddingModel' is missing. Run 'ollama pull $embeddingModel' once, then start Meeting Workspace again."
}

$python = Get-Command python.exe -ErrorAction SilentlyContinue
if (-not $python) {
    $python = Get-Command python -ErrorAction SilentlyContinue
}
if (-not $python) {
    throw "Python 3 is required for the private Ollama relay. Install Python 3.11 or newer and reopen PowerShell."
}

if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    throw "WSL2 is required for the RTX GPU worker. Install/enable WSL2 and an Ubuntu distribution first."
}

$distros = @(& wsl.exe --list --quiet | ForEach-Object {
    ([string]$_).Replace([string][char]0, "").Trim().TrimStart("*").Trim()
} | Where-Object { $_ })
if ($LASTEXITCODE -ne 0) {
    throw "Could not list WSL distributions. Run 'wsl --status' and confirm WSL2 is installed."
}
$ubuntuDistros = @($distros | Where-Object { $_ -match "^Ubuntu" })
if ($ubuntuDistros.Count -eq 0) {
    throw "No Ubuntu WSL distribution was found. Install one with: wsl --install -d Ubuntu-24.04"
}
$distro = $ubuntuDistros[0]

$gatewayOutput = & wsl.exe --distribution $distro --exec sh -lc "ip route | grep '^default ' | cut -d ' ' -f 3 | head -n 1" 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "Could not determine the Windows host gateway from WSL2. Ensure Ubuntu and its network are running. Details: $gatewayOutput"
}
$hostGateway = ([string]$gatewayOutput | Out-String).Trim()
if ($hostGateway -notmatch '^\d{1,3}(\.\d{1,3}){3}$') {
    throw "WSL returned an invalid Windows host gateway address: $hostGateway"
}

$workspaceDir = Join-Path $env:USERPROFILE ".meeting-workspace"
New-Item -ItemType Directory -Force -Path $workspaceDir | Out-Null
$relayLog = Join-Path $workspaceDir "ollama-relay.log"
$relayScript = Join-Path $scriptDir "ollama-wsl-relay.py"
$relayPort = 11436
$relayProcess = $null

try {
    Write-Host ""
    Write-Host "Meeting Workspace local agent"
    Write-Host "Ollama model: $modelName"
    Write-Host "WSL distribution: $distro"
    Write-Host "Starting private WSL-to-Windows Ollama relay on $($hostGateway):$relayPort ..."

    $relayArguments = @(
        "`"$relayScript`""
        "--listen-host"
        "`"$hostGateway`""
        "--listen-port"
        "$relayPort"
        "--upstream-host"
        "127.0.0.1"
        "--upstream-port"
        "11434"
        "--log-file"
        "`"$relayLog`""
    ) -join " "
    $relayProcess = Start-Process -FilePath $python.Source -ArgumentList $relayArguments -PassThru -WindowStyle Hidden

    Start-Sleep -Seconds 2
    if ($relayProcess.HasExited) {
        throw "The local Ollama relay exited unexpectedly. Check $relayLog."
    }

    $relayReady = Test-NetConnection -ComputerName $hostGateway -Port $relayPort -InformationLevel Quiet
    if (-not $relayReady) {
        throw "The local Ollama relay did not open on $($hostGateway):$relayPort. Check Windows Firewall and $relayLog."
    }

    $wslBundle = ($bundleRoot -replace '\\', '/')
    $wslScript = (Join-Path $scriptDir "start-worker-wsl.sh") -replace '\\', '/'
    $wslBundlePath = (& wsl.exe --distribution $distro -- wslpath -a $wslBundle | Out-String).Trim()
    $wslScriptPath = (& wsl.exe --distribution $distro -- wslpath -a $wslScript | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $wslBundlePath -or -not $wslScriptPath) {
        throw "Could not map the Meeting Workspace package into Ubuntu WSL '$distro'."
    }

    Write-Host "Starting combined transcription and meeting-notes worker..."
    Write-Host "Keep this window open while your PC processes jobs. Press Ctrl+C to stop."
    & wsl.exe --distribution $distro --exec bash $wslScriptPath $wslBundlePath $hostGateway
    if ($LASTEXITCODE -ne 0) {
        throw "The WSL worker exited with code $LASTEXITCODE. Check the last error block above."
    }
}
finally {
    if ($relayProcess -and -not $relayProcess.HasExited) {
        Stop-Process -Id $relayProcess.Id -Force -ErrorAction SilentlyContinue
    }
}
