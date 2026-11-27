@echo off
rem FastFetch installer for Windows (needs an internet connection). Options: -Dev -NoFFmpeg -Yes -ExtensionId ID
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1" %*
set RC=%ERRORLEVEL%
if not "%RC%"=="0" pause
exit /b %RC%
