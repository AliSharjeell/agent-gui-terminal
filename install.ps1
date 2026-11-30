<#
.SYNOPSIS
  Single-line Windows installer for agent-gui-terminal (WSL2 + Windows Terminal CLI).
.EXAMPLE
  irm https://raw.githubusercontent.com/AliSharjeell/agent-gui-terminal/main/install.ps1 | iex
#>
$ErrorActionPreference = "Stop"

$RepoUrl = if ($env:AGUI_REPO_URL) { $env:AGUI_REPO_URL } else { "https://github.com/AliSharjeell/agent-gui-terminal.git" }
$InstallDir = if ($env:AGUI_INSTALL_DIR) { $env:AGUI_INSTALL_DIR } else { Join-Path $HOME ".agent-gui-terminal\src" }
$VenvDir = Join-Path $HOME ".agent-gui-terminal\win-venv"
$WslDistro = if ($env:AGUI_WSL_DISTRO) { $env:AGUI_WSL_DISTRO } else { "Ubuntu" }

Write-Host "[agui] Installing agent-gui-terminal for Windows + WSL2 ($WslDistro)..." -ForegroundColor Cyan

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "git is required. Install Git for Windows first."
}
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3.11+ is required on Windows. Install via: winget install Python.Python.3.12"
}
if (-not (Get-Command wsl -ErrorAction SilentlyContinue)) {
    throw "WSL2 is required. Run: wsl --install -d Ubuntu"
}

if (Test-Path (Join-Path $InstallDir ".git")) {
    Write-Host "[agui] Updating existing checkout at $InstallDir..."
    git -C $InstallDir pull --ff-only
} else {
    New-Item -ItemType Directory -Force -Path (Split-Path $InstallDir) | Out-Null
    Write-Host "[agui] Cloning $RepoUrl -> $InstallDir..."
    git clone $RepoUrl $InstallDir
}

if (-not (Test-Path $VenvDir)) {
    Write-Host "[agui] Creating Windows CLI virtualenv at $VenvDir..."
    python -m venv $VenvDir
}

$PyExe = Join-Path $VenvDir "Scripts\python.exe"
& $PyExe -m pip install -q --upgrade pip
& $PyExe -m pip install -q -e $InstallDir

# Add venv Scripts to user PATH so `agui` and `agui-mcp` work globally in Windows Terminal
$ScriptsDir = Join-Path $VenvDir "Scripts"
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($UserPath -notlike "*$ScriptsDir*") {
    [Environment]::SetEnvironmentVariable("Path", "$UserPath;$ScriptsDir", "User")
    $env:Path = "$env:Path;$ScriptsDir"
    Write-Host "[agui] Added $ScriptsDir to User PATH."
}

# Run WSL2 setup inside Ubuntu
$Drive = $InstallDir.Substring(0, 1).ToLower()
$RelPath = $InstallDir.Substring(2).Replace("\", "/")
$WslPath = "/mnt/$Drive$RelPath"

Write-Host "[agui] Provisioning WSL2 ($WslDistro) with Xvfb, Openbox, noVNC, Chrome, test apps, and trycua cua-driver..."
wsl -d $WslDistro -- bash "$WslPath/scripts/wsl_setup.sh" "$WslPath"

Write-Host ""
Write-Host "[agui] Ready! Open a new Windows Terminal (or use current shell) and run:" -ForegroundColor Green
Write-Host "  agui master                      # Log into your apps once"
Write-Host "  agui spawn --agent demo          # Spawn an isolated mini-GUI"
Write-Host "  agui ls --active                 # List active agent GUIs"
Write-Host "  agui view                        # Open minimal dark-zinc live web viewer"
Write-Host "  agui attach <name>               # Control live inside Windows Terminal"
Write-Host "  agui skill                       # Print agent skill instructions"
