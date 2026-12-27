@echo off
set "ROOT=%~dp0.."
if exist "%ROOT%\engines" (
    set "DUZK_CACHE_DIR=%ROOT%\engines"
) else if exist "%ROOT%\..\DuzkBrowserData\cache" (
    set "DUZK_CACHE_DIR=%ROOT%\..\DuzkBrowserData\cache"
)
cd /d "%ROOT%"
"%ROOT%\.venv\Scripts\python.exe" "%ROOT%\app.py"
pause
