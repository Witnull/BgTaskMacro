@echo off
cd /d "%~dp0"
echo Starting Background Task Automator...
call venv\Scripts\activate.bat
python bg_task_automator.py
pause
