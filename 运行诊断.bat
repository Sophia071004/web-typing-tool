@echo off
setlocal
where py.exe >nul 2>&1
if not errorlevel 1 (
    py -3 "%~dp0diag_focus.py"
) else (
    python "%~dp0diag_focus.py"
)
pause
