@echo off
setlocal
cd /d "%~dp0"
set "DS3_CORE=import struct,cv2,mss,numpy; assert struct.calcsize('P') == 8"
set "DS3_WITH_CAPTURE=%DS3_CORE%; import windows_capture"
set "DS3_UI=import webview; from importlib.metadata import version; assert version('pywebview') == '6.2.1'"
set "DS3_PYPI=--index-url https://pypi.org/simple --disable-pip-version-check --no-input"
set "DS3_LOCAL=.venv"

if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B -c "%DS3_WITH_CAPTURE%" >nul 2>&1
  if not errorlevel 1 goto install_ui
  ".venv\Scripts\python.exe" -B -c "import sys" >nul 2>&1
  if errorlevel 1 set "DS3_LOCAL=.venv-ui"
)

if exist "%DS3_LOCAL%\Scripts\python.exe" goto install_core
py -3.12 -B -c "import struct; assert struct.calcsize('P') == 8" >nul 2>&1
if not errorlevel 1 (
  py -3.12 -m venv "%DS3_LOCAL%"
  if errorlevel 1 goto fail
  goto install_core
)

py -3 -B -c "%DS3_CORE%" >nul 2>&1
if errorlevel 1 (
  echo Install official Python 3.12 64-bit with the Python launcher first.
  echo https://www.python.org/downloads/windows/
  goto fail
)
set "DS3_LOCAL=.venv-ui"
if not exist "%DS3_LOCAL%\Scripts\python.exe" (
  py -3 -m venv --system-site-packages "%DS3_LOCAL%"
  if errorlevel 1 goto fail
)

:install_core
"%DS3_LOCAL%\Scripts\python.exe" -B -c "%DS3_WITH_CAPTURE%" >nul 2>&1
if not errorlevel 1 goto install_ui
"%DS3_LOCAL%\Scripts\python.exe" -m pip install %DS3_PYPI% --only-binary=:all: -r requirements.txt
if errorlevel 1 goto fail
"%DS3_LOCAL%\Scripts\python.exe" -B -c "%DS3_WITH_CAPTURE%"
if errorlevel 1 goto fail
"%DS3_LOCAL%\Scripts\python.exe" -B capture.py --self-test
if errorlevel 1 goto fail

:install_ui
"%DS3_LOCAL%\Scripts\python.exe" -B -c "%DS3_UI%" >nul 2>&1
if not errorlevel 1 goto done
"%DS3_LOCAL%\Scripts\python.exe" -m pip install %DS3_PYPI% -r requirements-ui.txt
if errorlevel 1 goto fail
"%DS3_LOCAL%\Scripts\python.exe" -B -c "%DS3_UI%"
if errorlevel 1 goto fail

:done
echo Setup complete. Double-click start.bat.
exit /b 0

:fail
echo Setup failed. Read the error above and check your Python and PyPI connection.
pause
exit /b 1
