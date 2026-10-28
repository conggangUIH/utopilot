@echo off
chcp 936 >nul
setlocal
cd /d %~dp0

echo ============================================
echo   uih.topilot - 安装依赖
echo ============================================

where python >nul 2>nul
if errorlevel 1 (
  echo [错误] 未找到 python，请先安装 Python 3.10+ 并加入 PATH。
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] 创建虚拟环境 .venv ...
  python -m venv .venv
  if errorlevel 1 (
    echo [错误] 创建虚拟环境失败。
    pause
    exit /b 1
  )
) else (
  echo [1/3] 已存在虚拟环境 .venv
)

echo [2/3] 升级 pip ...
call ".venv\Scripts\python.exe" -m pip install --upgrade pip

echo [3/3] 安装依赖（官方 PyPI）...
call ".venv\Scripts\python.exe" -m pip install -r requirements.txt -i https://pypi.org/simple
if errorlevel 1 (
  echo [提示] 官方源失败，尝试清华镜像 ...
  call ".venv\Scripts\python.exe" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
)

echo.
echo 依赖安装完成。双击 run.bat 启动。
pause
