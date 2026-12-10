# One-time setup for the voice assistant. Run it by double-clicking setup.bat.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}

function Has-Python311 {
    try { & py -3.11 --version *> $null; return $LASTEXITCODE -eq 0 } catch { return $false }
}

Write-Host "== 1/4  Python 3.11 ==" -ForegroundColor Cyan
if (-not (Has-Python311)) {
    Write-Host "Installing Python 3.11..."
    winget install -e --id Python.Python.3.11 --scope user --accept-package-agreements --accept-source-agreements
    Refresh-Path
    if (-not (Has-Python311)) { throw "Python 3.11 didn't install. Install it from python.org, then run setup.bat again." }
}
Write-Host "Python OK"

Write-Host "== 2/4  Claude Code ==" -ForegroundColor Cyan
# Claude Code's installer puts it in ~\.local\bin, which is often not on PATH: look there too,
# so it isn't reinstalled every time setup.bat runs.
$localClaude = Join-Path $env:USERPROFILE ".local\bin\claude.exe"
if ((-not (Get-Command claude -ErrorAction SilentlyContinue)) -and (Test-Path $localClaude)) {
    $env:Path += ";$env:USERPROFILE\.local\bin"   # this window only; your PATH setting is unchanged
}
if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
    Write-Host "Installing Claude Code..."
    Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression
    Refresh-Path
    $env:Path += ";$env:USERPROFILE\.local\bin"
}
Write-Host "Claude Code OK"

Write-Host "== 3/4  Python packages ==" -ForegroundColor Cyan
if (-not (Test-Path .venv)) { & py -3.11 -m venv .venv }
& .venv\Scripts\python -m pip install --upgrade pip --quiet
& .venv\Scripts\pip install -r requirements.txt --quiet
if ($LASTEXITCODE -ne 0) { throw "Installing packages failed (see the messages above)." }

Write-Host "== 4/4  Speech models (about 150 MB, first time only) ==" -ForegroundColor Cyan
& .venv\Scripts\python -c "from listen import Ears; Ears(); print('Models OK')"

Write-Host ""
Write-Host "Almost done! Log in to Claude Code once if you haven't:" -ForegroundColor Green
Write-Host "  a window will open - type /login if it asks, then /exit when you're done."
Read-Host "Press Enter to open Claude Code"
& claude

Write-Host ""
Write-Host "All set. Double-click start.bat and say 'Claude'." -ForegroundColor Green
Write-Host "Want it to start with Windows? Double-click autostart.bat."
