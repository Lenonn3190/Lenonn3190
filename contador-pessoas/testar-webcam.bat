@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Rode iniciar.bat uma vez antes ^(ele instala as dependencias^).
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m app.check_cameras
echo.
echo Use o numero encontrado em "source:" no arquivo config\config.yaml
pause
