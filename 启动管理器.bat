@echo off
setlocal
set "APP_DIR=%~dp0"
if exist "%APP_DIR%dist\MihomoInstanceManager.exe" (
  start "Mihomo 实例管理器" "%APP_DIR%dist\MihomoInstanceManager.exe"
  exit /b 0
)
where pyw >nul 2>nul
if %errorlevel%==0 (
  start "Mihomo 实例管理器" pyw -3 "%APP_DIR%app.pyw"
  exit /b 0
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "Mihomo 实例管理器" pythonw "%APP_DIR%app.pyw"
  exit /b 0
)
echo 找不到 Python。请运行 build.ps1 生成独立 EXE，或安装 Python 3.10+。
pause
