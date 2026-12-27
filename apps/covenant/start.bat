@echo off
setlocal
cd /d "%~dp0"
set "DS3_READY=import struct,cv2,mss,numpy,webview; from importlib.metadata import version; assert struct.calcsize('P') == 8 and version('pywebview') == '6.2.1'"

if exist "..\..\runtime\pythonw.exe" (
  set "DS3_ROUTE_HOME="
  start "" "..\..\runtime\pythonw.exe" -B -X utf8 launcher.py %*
  exit /b 0
)
call :find_local
if defined DS3_LOCAL goto launch
if /i "%~1"=="--from-atlas" exit /b 2
call setup.bat
if errorlevel 1 exit /b 1
call :find_local
if not defined DS3_LOCAL goto fail

:launch
start "" "%DS3_LOCAL%\Scripts\pythonw.exe" -B -X utf8 launcher.py %*
exit /b %errorlevel%

:fail
echo Could not find a working 64-bit Python environment for the DS3 route tool.
echo Run setup.bat and check the error message.
pause
exit /b 1

:find_local
set "DS3_LOCAL="
for %%E in (.venv .venv-ui) do (
  if not defined DS3_LOCAL if exist "%%E\Scripts\python.exe" if exist "%%E\Scripts\pythonw.exe" (
    "%%E\Scripts\python.exe" -B -c "%DS3_READY%" >nul 2>&1
    if not errorlevel 1 set "DS3_LOCAL=%%E"
  )
)
exit /b 0
