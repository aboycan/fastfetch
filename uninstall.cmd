@echo off
rem Remove FastFetch. Options: -Purge -Yes
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\uninstall.ps1" %*
exit /b %ERRORLEVEL%
