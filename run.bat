@echo off
cd /d "%~dp0"
if not exist .venv python -m venv .venv || goto :fail
call .venv\Scripts\activate.bat
pip install -r requirements.txt || goto :fail
python app.py
:fail
pause
