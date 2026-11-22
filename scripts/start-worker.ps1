$ErrorActionPreference = "Stop"

# This script lives at the root of the extracted whisper-gpu-worker bundle.
$bundleRoot = $PSScriptRoot
$expectedFiles = @(
    (Join-Path $bundleRoot "pyproject.toml"),
    (Join-Path $bundleRoot "app\worker\runner.py"),
    (Join-Path $bundleRoot "src\transcription_engine.py"),
    (Join-Path $bundleRoot "start-worker-wsl.sh")
)
foreach ($path in $expectedFiles) {
    if (-not (Test-Path $path -PathType Leaf)) {
        throw "Worker bundle is incomplete. Missing: $path. Extract the complete ZIP while preserving its folder structure."
    }
}

if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    throw "WSL2 is required for the RTX GPU worker. Install/enable WSL2 and an Ubuntu distribution first."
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

$wslBundle = (& wsl.exe --distribution $distro -- wslpath -a $bundleRoot).Trim()
if ($LASTEXITCODE -ne 0 -or -not $wslBundle) {
    throw "Could not map the extracted bundle path into Ubuntu WSL '$distro'. Extract it to a normal local folder and retry."
}
$wslScript = (& wsl.exe --distribution $distro -- wslpath -a (Join-Path $bundleRoot "start-worker-wsl.sh")).Trim()
if ($LASTEXITCODE -ne 0 -or -not $wslScript) {
    throw "Could not map the WSL worker launcher path."
}

Write-Host ""
Write-Host "Whisper GPU worker bundle detected."
Write-Host "Launching inside WSL2 distribution '$distro'."
Write-Host "This package uses your supplied src transcription engine; Git is not required."
Write-Host "You may be asked for your WSL sudo password while installing Python tools."
Write-Host ""

& wsl.exe --distribution $distro --exec bash $wslScript $wslBundle
if ($LASTEXITCODE -ne 0) {
    throw "The WSL worker exited with code $LASTEXITCODE. Copy the final error block into this chat."
}
