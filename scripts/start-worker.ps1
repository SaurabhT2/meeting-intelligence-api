$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$expectedBranch = "feature/w1.2-api-cors"

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "Git for Windows is required. Install Git, then rerun this script."
}
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    throw "WSL2 is required for the RTX GPU worker. Install/enable WSL2 and an Ubuntu distribution first."
}

$branch = (& git -C $repoRoot branch --show-current).Trim()
if ($LASTEXITCODE -ne 0) {
    throw "This script must be run from a cloned whisper-platform-api repository."
}
if ($branch -ne $expectedBranch) {
    throw "Expected branch '$expectedBranch' but found '$branch'. Switch to the worker branch before starting."
}

$status = & git -C $repoRoot status --porcelain
if ($status) {
    throw "Your repository has uncommitted changes. Commit or stash them before running the worker setup."
}

Write-Host "Updating the worker repository from GitHub..."
& git -C $repoRoot pull --ff-only origin $expectedBranch
if ($LASTEXITCODE -ne 0) {
    throw "Could not fast-forward from origin/$expectedBranch. Resolve the Git update before continuing."
}

$wslRepo = (& wsl.exe wslpath -a $repoRoot).Trim()
if ($LASTEXITCODE -ne 0 -or -not $wslRepo) {
    throw "Could not map the repository path into WSL2. Confirm an Ubuntu WSL2 distribution is installed."
}
$wslScript = (& wsl.exe wslpath -a (Join-Path $PSScriptRoot "start-worker-wsl.sh")).Trim()
if ($LASTEXITCODE -ne 0 -or -not $wslScript) {
    throw "Could not map the WSL worker launcher path."
}

Write-Host ""
Write-Host "Launching the RTX GPU worker inside your default WSL2 distribution."
Write-Host "You may be asked for your WSL sudo password if Python/venv tools need installing."
Write-Host ""

& wsl.exe --exec bash $wslScript $wslRepo
if ($LASTEXITCODE -ne 0) {
    throw "The WSL worker exited with code $LASTEXITCODE. Copy the final error block into this chat."
}
