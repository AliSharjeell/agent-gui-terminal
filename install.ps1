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

# Drop tiny .cmd shims into existing user-writable PATH dirs (e.g. ~/.local/bin, ~/bin, %APPDATA%\npm)
# so already-running apps (T3 Code, Antigravity, Codex, Claude Code, Cursor) detect `agui` immediately
# without needing a restart.
$AguiExe = Join-Path $ScriptsDir "agui.exe"
$AguiMcpExe = Join-Path $ScriptsDir "agui-mcp.exe"
$CandidateShimDirs = @(
    (Join-Path $HOME ".local\bin"),
    (Join-Path $HOME "bin"),
    (Join-Path $env:APPDATA "npm")
)
foreach ($Dir in $CandidateShimDirs) {
    if (Test-Path $Dir) {
        "@echo off`r`n`"$AguiExe`" %*`r`n" | Set-Content -Encoding ASCII -Path (Join-Path $Dir "agui.cmd")
        "@echo off`r`n`"$AguiMcpExe`" %*`r`n" | Set-Content -Encoding ASCII -Path (Join-Path $Dir "agui-mcp.cmd")
        Write-Host "[agui] Installed immediate PATH shims in $Dir"
    }
}

# Auto-install agent-gui-terminal SKILL.md into standard agent skill folders
$SkillSrc = Join-Path $InstallDir "skills\agent-gui-terminal\SKILL.md"
if (Test-Path $SkillSrc) {
    $SkillTargets = @((Join-Path $HOME ".agents\skills\agent-gui-terminal"))
    foreach ($AgentRoot in @(
        (Join-Path $HOME ".gemini\antigravity"),
        (Join-Path $HOME ".claude"),
        (Join-Path $HOME ".codex"),
        (Join-Path $HOME ".cursor")
    )) {
        if (Test-Path $AgentRoot) {
            $SkillTargets += (Join-Path $AgentRoot "skills\agent-gui-terminal")
        }
    }
    foreach ($Target in $SkillTargets) {
        New-Item -ItemType Directory -Force -Path $Target | Out-Null
        Copy-Item -Force $SkillSrc (Join-Path $Target "SKILL.md")
    }
    Write-Host "[agui] Installed agent skill into $($SkillTargets.Count) agent skill directories."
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
