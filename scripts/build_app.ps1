<#
.SYNOPSIS
    Build DuzkBrowser Manager Windows desktop app cleanly without including local user data.
#>
param(
    [string]$PythonExe = "",
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $ScriptDir
Set-Location $Root

if (-not $PythonExe) {
    $candidates = @(
        (Join-Path $Root ".venv\Scripts\python.exe"),
        (Join-Path $Root "archive\cloakbrowser-upstream\.venv\Scripts\python.exe"),
        "python"
    )
    foreach ($cand in $candidates) {
        if ($cand -eq "python" -or (Test-Path $cand)) {
            $PythonExe = $cand
            break
        }
    }
}

Write-Host "[1/4] Checking PyInstaller with $PythonExe ..."
& $PythonExe -m PyInstaller --version | Out-Null

Write-Host "[2/4] Building dist\DuzkBrowserManager\DuzkBrowserManager.exe ..."
& $PythonExe -m PyInstaller --noconfirm (Join-Path $Root "DuzkBrowserManager.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed ($LASTEXITCODE)" }

$DistDir = Join-Path $Root "dist\DuzkBrowserManager"
foreach ($privateName in @("data", "backups", "logs", "profiles.json", "proxies.json", "api_config.json")) {
    $leak = Join-Path $DistDir $privateName
    if (Test-Path $leak) {
        Remove-Item -Recurse -Force $leak
    }
}

Write-Host "[3/4] Running EXE smoke test ..."
& (Join-Path $DistDir "DuzkBrowserManager.exe") --smoke-test
if ($LASTEXITCODE -ne 0) { throw "EXE smoke test failed ($LASTEXITCODE)" }

if (-not $SkipZip) {
    $RelDir = Join-Path $Root "releases"
    New-Item -ItemType Directory -Force -Path $RelDir | Out-Null
    $ZipPath = Join-Path $RelDir "DuzkBrowserManager-7.0.0-win64-portable.zip"
    if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
    Write-Host "[4/4] Creating clean portable archive: $ZipPath ..."
    & $PythonExe -c "
import zipfile
from pathlib import Path
dist_dir = Path(r'$DistDir')
out_zip = Path(r'$ZipPath')
with zipfile.ZipFile(out_zip, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for item in sorted(dist_dir.rglob('*')):
        if item.is_file():
            rel = Path('DuzkBrowserManager') / item.relative_to(dist_dir)
            zf.write(item, rel.as_posix())
    for extra in ('README.md', 'CHANGELOG.md', 'requirements.txt'):
        p = Path(r'$Root') / extra
        if p.is_file():
            zf.write(p, f'DuzkBrowserManager/{extra}')
print(f'ZIP_CREATED={out_zip} SIZE_MB={out_zip.stat().st_size / (1024*1024):.2f}')
"
    if ($LASTEXITCODE -ne 0) { throw "ZIP creation failed ($LASTEXITCODE)" }
}
Write-Host "Build completed cleanly (no user data included)."
