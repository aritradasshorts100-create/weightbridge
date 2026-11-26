<#
.SYNOPSIS
    Builds WeighBridge Auto Logger Windows executable and single-file installer (.exe).
#>

param(
    [switch]$SkipTests,
    [switch]$SkipOneFile
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

Write-Host "=== Step 1: Running Automated Test Suite ===" -ForegroundColor Cyan
if (-not $SkipTests) {
    & $Python -m pytest
    if ($LASTEXITCODE -ne 0) {
        throw "Tests failed! Aborting installer build."
    }
}

Write-Host "=== Step 2: Generating Application Icon ===" -ForegroundColor Cyan
& $Python (Join-Path $PSScriptRoot "make_icon.py")

$WorkDir = Join-Path $env:TEMP "weighbridge_pyinstaller_work"
$TempDist = Join-Path $env:TEMP "weighbridge_pyinstaller_dist"
if (Test-Path $TempDist) { Remove-Item $TempDist -Recurse -Force -ErrorAction SilentlyContinue }

Write-Host "=== Step 3: Building PyInstaller App Bundle ===" -ForegroundColor Cyan
& $Python -m PyInstaller --noconfirm --clean --workpath $WorkDir --distpath $TempDist (Join-Path $PSScriptRoot "weighbridge.spec")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller spec build failed."
}

$FinalDist = Join-Path $ProjectRoot "dist"
New-Item -ItemType Directory -Force -Path $FinalDist | Out-Null
$BundleSrc = Join-Path $TempDist "WeighBridgeAutoLogger"
$BundleDst = Join-Path $FinalDist "WeighBridgeAutoLogger"
robocopy $BundleSrc $BundleDst /MIR /R:3 /W:1 /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) {
    throw "Failed copying app bundle to dist\WeighBridgeAutoLogger (robocopy exit $LASTEXITCODE)."
}

if (-not $SkipOneFile) {
    Write-Host "=== Step 4: Building Standalone Single-File Executable (.exe) ===" -ForegroundColor Cyan
    & $Python -m PyInstaller --noconfirm --clean --onefile --windowed `
        --workpath $WorkDir `
        --distpath $TempDist `
        --name "WeighBridgeAutoLogger_Portable" `
        --icon (Join-Path $ProjectRoot "build\app.ico") `
        --exclude-module PySide6.QtWebEngineCore `
        --exclude-module PySide6.QtWebEngineWidgets `
        --exclude-module PySide6.QtWebEngineQuick `
        --exclude-module PySide6.QtMultimedia `
        --exclude-module tkinter `
        --hidden-import serial.tools.list_ports `
        --hidden-import PySide6.QtPrintSupport `
        main.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller standalone onefile build failed."
    }
    Copy-Item (Join-Path $TempDist "WeighBridgeAutoLogger_Portable.exe") (Join-Path $FinalDist "WeighBridgeAutoLogger_Portable.exe") -Force
}

Write-Host "=== Step 5: Compiling Windows Installer (.exe) via Inno Setup ===" -ForegroundColor Cyan
$IsccCandidates = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles}\Inno Setup 6\ISCC.exe",
    "${env:LOCALAPPDATA}\Programs\Inno Setup 6\ISCC.exe"
)
$Iscc = $IsccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) {
    $Cmd = Get-Command iscc -ErrorAction SilentlyContinue
    if ($Cmd) { $Iscc = $Cmd.Source }
}

if ($Iscc) {
    & $Iscc (Join-Path $PSScriptRoot "installer.iss")
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup compiler failed."
    }
    Write-Host "SUCCESS: Single Windows installer created in dist\WeighBridgeAutoLogger_Setup_v1.0.0.exe" -ForegroundColor Green
} else {
    Write-Host "NOTE: Inno Setup 6 (ISCC.exe) is not installed on this PC." -ForegroundColor Yellow
    Write-Host "App folder bundle is ready at: dist\WeighBridgeAutoLogger\WeighBridgeAutoLogger.exe" -ForegroundColor Green
    Write-Host "To produce the Setup installer .exe, install Inno Setup 6 (winget install JRSoftware.InnoSetup) and re-run this script." -ForegroundColor Yellow
}
