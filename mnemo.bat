@echo off
cd /d "%~dp0"
where mnemo >nul 2>nul
if %ERRORLEVEL% equ 0 (
    mnemo %*
) else (
    python -m mnemo.cli.app %*
)
