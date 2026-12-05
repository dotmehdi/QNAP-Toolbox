@echo off
cd /d "%~dp0"
if not exist .venv (
    echo Premiere execution : creation de l'environnement Python...
    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
)
start "" .venv\Scripts\pythonw.exe main.py
