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

$distros = @(& wsl.exe --list --quiet | ForEach-Object {
    ($_ -replace "`0", "").Trim().TrimStart("*").Trim()
} | Where-Object { $_ })
if ($LASTEXITCODE -ne 0) {
    throw "Could not list WSL distributions. Run 'wsl --status' and confirm WSL2 is installed."
}
$ubuntuDistros = @($distros | Where-Object { $_ -match "^Ubuntu" })
if ($ubuntuDistros.Count -eq 0) {
    throw "No Ubuntu WSL distribution was found. Install one with: wsl --install -d Ubuntu-24.04"
}
$distro = $ubuntuDistros[0]

$wslRepo = (& wsl.exe --distribution $distro -- wslpath -a $repoRoot).Trim()
if ($LASTEXITCODE -ne 0 -or -not $wslRepo) {
    throw "Could not map the repository path into the Ubuntu WSL distribution '$distro'."
}
$wslScript = (& wsl.exe --distribution $distro -- wslpath -a (Join-Path $PSScriptRoot "start-worker-wsl.sh")).Trim()
if ($LASTEXITCODE -ne 0 -or -not $wslScript) {
    throw "Could not map the WSL worker launcher path."
}

Write-Host ""
Write-Host "Launching the RTX GPU worker inside WSL2 distribution '$distro'."
Write-Host "You may be asked for your WSL sudo password if Python/venv tools need installing."
Write-Host ""

& wsl.exe --distribution $distro --exec bash $wslScript $wslRepo
if ($LASTEXITCODE -ne 0) {
    throw "The WSL worker exited with code $LASTEXITCODE. Copy the final error block into this chat."
}
