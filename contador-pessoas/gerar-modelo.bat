@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Gerar modelo YOLO

if exist "models\yolov8n.onnx" (
  echo O modelo ja existe em models\yolov8n.onnx
  goto fim
)

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo [ERRO] Python nao encontrado. Instale o Python 3.11+ em https://www.python.org/downloads/
  goto erro
)

echo Instalando ferramentas temporarias de exportacao ^(pode demorar alguns minutos^)...
%PY% -m venv .venv-modelo || goto erro
".venv-modelo\Scripts\python.exe" -m pip install --upgrade pip
".venv-modelo\Scripts\python.exe" -m pip install ultralytics onnx onnxslim || goto erro

if not exist models mkdir models
pushd models
echo Baixando yolov8n.pt e exportando para ONNX...
"..\.venv-modelo\Scripts\yolo.exe" export model=yolov8n.pt format=onnx opset=12 imgsz=640
del /q yolov8n.pt 2>nul
popd

if not exist "models\yolov8n.onnx" goto erro
echo Removendo ferramentas temporarias...
rmdir /s /q .venv-modelo
echo.
echo Pronto! Modelo salvo em models\yolov8n.onnx
goto fim

:erro
echo.
echo Falha ao gerar o modelo. Veja a mensagem acima.
pause
exit /b 1

:fim
pause
