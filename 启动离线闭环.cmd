@echo off
setlocal
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo Missing local .venv. See README.md for offline setup.
    pause
    exit /b 1
)
cd /d "%~dp0SSVEP-Experiment\_internal\ssvep_project" || exit /b 1
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH="
set "PYTHONDONTWRITEBYTECODE=1"
set "OPENBLAS_NUM_THREADS=1"
set "OMP_NUM_THREADS=1"
"%PY%" -m bci %*
if errorlevel 1 (
    if "%~1"=="" pause
    exit /b 1
)
