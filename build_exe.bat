@echo off
REM Construit la version distribuable (dossier + installateur + archive portable).
REM Détails : scripts\build.py et docs\DEVELOPMENT.md
cd /d "%~dp0"
if not exist .venv (
    python -m venv .venv
)
.venv\Scripts\pip install --quiet -r requirements-lock.txt "pyinstaller>=6.5,<7"
.venv\Scripts\python scripts\build.py %*
