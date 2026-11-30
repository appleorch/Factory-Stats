@echo off
rem Double-click to run the plant map demo on Windows. Needs Python 3.10+ from python.org.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Setting up for the first time, this takes a minute...
  py -3 -m venv .venv 2>nul || python -m venv .venv
)
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
.venv\Scripts\python.exe run_demo.py %*
pause
