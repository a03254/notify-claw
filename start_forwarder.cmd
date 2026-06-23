@echo off
REM Launch the clawbot notification forwarder using the project venv + UTF-8.
setlocal
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
"%~dp0.venv\Scripts\python.exe" "%~dp0forwarder.py" %*
