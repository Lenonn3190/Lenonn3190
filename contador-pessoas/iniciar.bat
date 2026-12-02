@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Contador de Pessoas

rem ---- Localiza o Python (lancador "py" ou "python" no PATH) ----
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo [ERRO] Python nao encontrado. Instale o Python 3.11+ em https://www.python.org/downloads/
  echo        e marque a opcao "Add python.exe to PATH" na instalacao.
  goto erro
)

rem ---- Primeira execucao: cria o ambiente e instala as dependencias ----
if not exist ".venv\Scripts\python.exe" (
  echo Criando ambiente virtual ^(so na primeira vez^)...
  %PY% -m venv .venv || goto erro
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto erro
)

rem ---- Configuracao padrao: webcam de frente para a porta ----
if not exist "config\config.yaml" (
  copy /y "config\config.frente-porta.yaml" "config\config.yaml" >nul
  echo Criado config\config.yaml a partir de config.frente-porta.yaml
)

if not exist "models\yolov8n.onnx" (
  echo.
  echo [AVISO] Modelo YOLO nao encontrado em models\yolov8n.onnx
  echo         Rode gerar-modelo.bat uma vez antes ^(o painel abre, mas a camera fica em erro^).
  echo.
)

echo Abrindo o painel em http://localhost:8000  ^(feche esta janela para parar^)
start "" /min cmd /c "timeout /t 5 >nul & start http://localhost:8000"
".venv\Scripts\python.exe" -m app
goto fim

:erro
echo.
echo Algo deu errado. Veja a mensagem acima.
pause
exit /b 1

:fim
pause
