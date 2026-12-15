@echo off
setlocal
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto :deps
where py >nul 2>nul
if errorlevel 1 goto :usepython
py -3 -m venv .venv
if errorlevel 1 goto :error
goto :deps
:usepython
python -m venv .venv
if errorlevel 1 goto :error
:deps
.venv\Scripts\python.exe -c "import fastapi,uvicorn,httpx" >nul 2>nul
if not errorlevel 1 goto :run
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto :error
:run
.venv\Scripts\python.exe demo_run.py
if errorlevel 1 goto :error
exit /b 0
:error
echo Check Python 3.11+ installation, access to PyPI and port 8090. See README.md.
pause
exit /b 1
