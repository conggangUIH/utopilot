@echo off
chcp 936 >nul
setlocal
cd /d %~dp0

if not exist ".venv\Scripts\pythonw.exe" (
  echo 首次运行，正在初始化环境（安装依赖）...
  call setup_deps.bat
)

if not exist ".venv\Scripts\pythonw.exe" (
  echo [错误] 环境初始化失败，请手动运行 setup_deps.bat 查看原因。
  pause
  exit /b 1
)

start "" ".venv\Scripts\pythonw.exe" "main.py"
