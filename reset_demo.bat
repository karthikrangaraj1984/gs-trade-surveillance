@echo off
cd /d "%~dp0"
rem Deletes every alert review and audit event so the demo starts clean.
.venv\Scripts\python.exe -m surv.cli reset
