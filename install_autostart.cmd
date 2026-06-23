@echo off
REM Double-click to register notify-claw to start at login (current user).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_autostart.ps1"
echo.
pause
