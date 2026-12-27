@echo off
set "ROOT=%~dp0.."
if exist "%ROOT%\engines" (
    set "DUZK_CACHE_DIR=%ROOT%\engines"
) else if exist "%ROOT%\..\DuzkBrowserData\cache" (
    set "DUZK_CACHE_DIR=%ROOT%\..\DuzkBrowserData\cache"
)
cd /d "%ROOT%"
if exist "%ROOT%\dist\DuzkBrowserManager\DuzkBrowserManager.exe" (
    start "" "%ROOT%\dist\DuzkBrowserManager\DuzkBrowserManager.exe"
) else (
    start "" "%ROOT%\.venv\Scripts\pythonw.exe" "%ROOT%\app.py"
)
