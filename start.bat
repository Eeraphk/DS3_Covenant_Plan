@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist "apps\atlas\bin\Release\全收集图鉴.exe" (
  echo 请先运行 apps\atlas\build.ps1，或使用已编译的便携包。
  pause
  exit /b 1
)
start "" /d "%~dp0apps\atlas\bin\Release" "apps\atlas\bin\Release\全收集图鉴.exe"
