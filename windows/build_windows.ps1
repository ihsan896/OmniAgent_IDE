# ==============================================================================
# OmniAgent_IDE - Windows Native Build Pipeline (windows/build_windows.ps1)
# Outputs directly inside windows\:
#   - windows\dist\OmniAgent_IDE\OmniAgent_IDE.exe (Standalone Executable)
#   - windows\OmniAgent_IDE_Setup.exe (One-Click Installer via Inno Setup 6)
# ==============================================================================
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$WinDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $WinDir "..")).Path
Set-Location $RepoRoot

$OmniAgentCoreDeps = @(
    "PySide6>=6.5.0",
    "ollama>=0.4.0",
    "requests>=2.31.0",
    "beautifulsoup4>=4.12.0",
    "duckduckgo-search>=6.0.0",
    "psutil>=5.9.0",
    "Pygments>=2.17.0",
    "tenacity>=8.2.0",
    "openai>=1.14.0",
    "google-genai>=0.1.0",
    "pyinstaller"
)

Write-Host "====================================================" -ForegroundColor Cyan
Write-Host "  OMNIAGENT_IDE - Windows Native Build Pipeline" -ForegroundColor Cyan
Write-Host "====================================================" -ForegroundColor Cyan

$VenvPy = Join-Path $RepoRoot "venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Write-Host "[1/4] Creating build virtual environment..." -ForegroundColor Yellow
    python -m venv (Join-Path $RepoRoot "venv")
}

Write-Host "[2/4] Installing mandatory core Python dependencies and PyInstaller..." -ForegroundColor Yellow
& $VenvPy -m pip install --upgrade pip --quiet
& $VenvPy -m pip install @OmniAgentCoreDeps --quiet

Write-Host "[2b/4] Installing optional OCR engine (non-fatal on Python 3.13)..." -ForegroundColor Yellow
$PrevPref = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    & $VenvPy -m pip install "rapidocr-onnxruntime>=1.3.0" --quiet 2>$null
    if ($LASTEXITCODE -ne 0) {
        & $VenvPy -m pip install rapidocr onnxruntime --quiet 2>$null
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[WARN] Optional OCR package skipped (Python 3.13 compatibility; IDE builds normally)." -ForegroundColor Yellow
    }
} catch {
    Write-Host "[WARN] Optional OCR package skipped: $_" -ForegroundColor Yellow
} finally {
    $ErrorActionPreference = $PrevPref
}

Write-Host "[3/4] Building standalone OmniAgent_IDE.exe (--uac-admin, embedded icon)..." -ForegroundColor Yellow
& $VenvPy -m PyInstaller --noconfirm --clean `
    --distpath (Join-Path $WinDir "dist") `
    --workpath (Join-Path $WinDir "build") `
    (Join-Path $WinDir "OmniAgent_IDE.spec")

$ExePath = Join-Path $WinDir "dist\OmniAgent_IDE\OmniAgent_IDE.exe"
if (-not (Test-Path $ExePath)) {
    throw "Build failed: $ExePath not found."
}
Write-Host "[OK] Standalone executable ready: $ExePath" -ForegroundColor Green

Write-Host "[4/4] Checking Inno Setup 6 (ISCC.exe) for windows\OmniAgent_IDE_Setup.exe..." -ForegroundColor Yellow
$IsccCandidates = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles}\Inno Setup 6\ISCC.exe",
    (Get-Command ISCC.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue)
) | Where-Object { $_ -and (Test-Path $_) }

if ($IsccCandidates.Count -gt 0) {
    $Iscc = $IsccCandidates[0]
    Write-Host "- Compiling installer with $Iscc..." -ForegroundColor Cyan
    & $Iscc (Join-Path $WinDir "OmniAgent_IDE_Setup.iss")
    Write-Host "[OK] Installer created: windows\OmniAgent_IDE_Setup.exe" -ForegroundColor Green
} else {
    Write-Host "[INFO] Inno Setup 6 (ISCC.exe) not found. Standalone build ready at: $ExePath" -ForegroundColor Yellow
    Write-Host "       Install Inno Setup 6 to compile windows\OmniAgent_IDE_Setup.iss -> windows\OmniAgent_IDE_Setup.exe." -ForegroundColor Yellow
}
