@echo off
rem Launch FastFetch.   fastfetch.cmd [--add URL]   or   fastfetch.cmd cli <command> ...
set "PYDIR=%~dp0.venv\Scripts"
if not exist "%PYDIR%\python.exe" (
    echo FastFetch is not installed yet. Run install.cmd first.
    exit /b 1
)
cd /d "%~dp0"
if /i "%~1"=="cli" (
    "%PYDIR%\python.exe" -m fastfetch.main %*
    exit /b %ERRORLEVEL%
)
rem pythonw: start the window without leaving a console open
start "" "%PYDIR%\pythonw.exe" -m fastfetch.main %*
