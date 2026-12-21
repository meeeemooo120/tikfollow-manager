#Requires -Version 5.1
<#
.SYNOPSIS
    Full release build for TikFollow Manager.

.DESCRIPTION
    1. Runs the automated test-suite (pytest) unless -SkipTests.
    2. Builds the desktop application with PyInstaller (build.spec).
    3. Creates a portable ZIP in dist\.
    4. Compiles the Inno Setup installer (installer\TikFollowManager.iss)
       when ISCC.exe (Inno Setup 6) is available unless -SkipInstaller.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1
#>
[CmdletBinding()]
param(
    [switch]$SkipTests,
    [switch]$SkipZip,
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
$pyinstaller = Join-Path $root ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $python)) {
    throw "Virtual environment not found at $python. Follow the README setup steps first."
}
if (-not (Test-Path $pyinstaller)) {
    throw "PyInstaller not found at $pyinstaller. Install requirements-dev.txt first."
}

if (-not $SkipTests) {
    Write-Host "==> Running tests"
    & $python -m pytest
    if ($LASTEXITCODE -ne 0) {
        throw "Tests failed; release build aborted."
    }
}

Write-Host "==> Building application with PyInstaller"
& $pyinstaller --noconfirm --clean build.spec
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

$distApp = Join-Path $root "dist\TikFollowManager"
$exePath = Join-Path $distApp "TikFollowManager.exe"
if (-not (Test-Path $exePath)) {
    throw "Built executable not found at $exePath."
}
Write-Host "Application: $exePath"

if (-not $SkipZip) {
    Write-Host "==> Creating portable ZIP"
    $zipPath = Join-Path $root "dist\TikFollowManager-2.0.0-win64-portable.zip"
    if (Test-Path $zipPath) {
        Remove-Item -Force $zipPath
    }
    Compress-Archive -Path (Join-Path $distApp "*") -DestinationPath $zipPath -CompressionLevel Optimal
    Write-Host "Portable ZIP: $zipPath"
}

if (-not $SkipInstaller) {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe"
    )
    $iscc = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc) {
        $command = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
        if ($command) {
            $iscc = $command.Source
        }
    }
    if ($iscc) {
        Write-Host "==> Compiling installer with $iscc"
        & $iscc "/Qp" (Join-Path $root "installer\TikFollowManager.iss")
        if ($LASTEXITCODE -ne 0) {
            throw "Inno Setup compilation failed."
        }
        Write-Host "Installer: $(Join-Path $root 'dist\installer\TikFollowManager-Setup-2.0.0.exe')"
    } else {
        Write-Warning "Inno Setup 6 (ISCC.exe) not found; installer step skipped. The portable ZIP is still available."
    }
}

Write-Host "Build finished successfully."
# Any real failure above throws and stops the script; make the successful exit
# code explicit so PyInstaller/ISCC progress output on stderr cannot leak into
# the caller's exit code.
exit 0
