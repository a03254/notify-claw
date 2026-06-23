@echo off
REM Remove the notify-claw login autostart entry.
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\notify-claw.vbs" 2>nul && echo Removed autostart entry. || echo No autostart entry found.
echo.
pause
