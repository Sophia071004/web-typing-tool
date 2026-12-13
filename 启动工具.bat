@echo off
setlocal
where py.exe >nul 2>&1
if not errorlevel 1 (
    py -3 "%~dp0typing_tool.py"
) else (
    python "%~dp0typing_tool.py"
)
if errorlevel 1 pause
