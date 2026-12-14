@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "VENV=.venv\Scripts\python.exe"
if exist "%VENV%" goto check
python -c "import sys;assert sys.version_info >= (3,11)" >nul 2>&1
if not errorlevel 1 (
    python -m venv --system-site-packages .venv || goto fail
) else (
    py -3 -m venv --system-site-packages .venv || goto fail
)
:check
"%VENV%" -c "import sys;assert sys.version_info >= (3,11)" || goto fail
"%VENV%" -c "import numpy" >nul 2>&1
if errorlevel 1 (
    "%VENV%" -m pip install -r requirements.txt || goto fail
)
"%VENV%" lab.py demo || goto fail
"%VENV%" lab.py serve --port 0 --open || goto fail
popd
exit /b 0
:fail
echo Check Python 3.11 or later, NumPy, and the messages above.
pause
popd
exit /b 1
