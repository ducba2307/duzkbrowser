@echo off
set "CLOAKBROWSER_CACHE_DIR=%~dp0..\CloakBrowserData\cache"
cd /d "%~dp0"
if exist "%~dp0dist\CloakBrowserManager\CloakBrowserManager.exe" (
    start "" "%~dp0dist\CloakBrowserManager\CloakBrowserManager.exe"
) else (
    start "" "%~dp0..\CloakBrowser\.venv\Scripts\pythonw.exe" "%~dp0app.py"
)
