@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo.
echo   第11组 · 多智能体软件工程工作台
echo   ================================
echo.

rem 找一个真能用的 Python。PATH 里的 python 可能是 Windows 商店的占位程序，
rem 它不执行脚本、只会弹商店，所以必须逐个试跑，不能只看名字存在。
set "PY="
for %%P in (
  "D:\python\python.exe"
  "C:\Python313\python.exe"
  "C:\Python312\python.exe"
  "C:\Python311\python.exe"
  "C:\Python310\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
) do (
  if not defined PY (
    if exist %%P (
      %%P -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1
      if !errorlevel! equ 0 set "PY=%%~P"
    )
  )
)

rem 上面都没找到，再试 PATH 里的 python 和 py（同样要试跑，排除商店占位）
if not defined PY (
  for %%C in (python py) do (
    if not defined PY (
      %%C -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1
      if !errorlevel! equ 0 set "PY=%%C"
    )
  )
)

if not defined PY (
  echo   [X] 没有找到可用的 Python 3.10 或更高版本。
  echo.
  echo   请到 https://www.python.org/downloads/ 安装，
  echo   安装时勾选 "Add Python to PATH"。
  echo.
  pause
  exit /b 1
)

echo   [√] Python: %PY%
for /f "delims=" %%V in ('%PY% -V 2^>^&1') do echo   [√] 版本: %%V
echo.
echo   [>] 正在启动工作台，请保持本窗口开着...
echo       关闭本窗口 = 停止服务
echo.

%PY% app.py --port 8765

echo.
echo   工作台已停止。
pause
