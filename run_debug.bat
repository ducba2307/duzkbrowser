@echo off
if exist "%~dp0..\DuzkBrowserData\cache" (
    set "DUZK_CACHE_DIR=%~dp0..\DuzkBrowserData\cache"
) else (
    set "DUZK_CACHE_DIR=%~dp0..\CloakBrowserData\cache"
)
cd /d "%~dp0"
"%~dp0..\CloakBrowser\.venv\Scripts\python.exe" "%~dp0app.py"
pause
