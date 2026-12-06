@echo off
rem KeyAssort OSS launcher: starts the local web UI and opens the browser.
rem Usage: run-ui.cmd [project.kap]
rem        KA_NO_BROWSER=1  - do not open the browser (for scripts/tests)
setlocal EnableExtensions
set "ROOT=%~dp0"
set "PY=%ROOT%.venv\Scripts\python.exe"
set "PORT=8765"
set "URL=http://127.0.0.1:%PORT%/"
set "LAST=%ROOT%.ka-last-project"

if not exist "%PY%" (
  echo Не найден Python в .venv: %PY%
  echo Создайте окружение: python -m venv .venv ^&^& .venv\Scripts\pip install -e .[dev]
  pause
  exit /b 1
)

rem --- сервер уже поднят? просто открываем браузер ---
"%PY%" -c "import socket,sys; s=socket.socket(); s.settimeout(0.4); sys.exit(0 if s.connect_ex(('127.0.0.1',%PORT%))==0 else 1)" >nul 2>&1
if not errorlevel 1 goto open_only

rem --- проект: аргумент -> последний -> диалог выбора ---
set "PROJ=%~1"
if not "%PROJ%"=="" goto have_proj
if exist "%LAST%" for /f "usebackq delims=" %%P in ("%LAST%") do set "PROJ=%%~P"
:have_proj
if not "%PROJ%"=="" if exist "%PROJ%" goto run
echo Выберите файл проекта KeyAssort (*.kap)...
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "Add-Type -AssemblyName System.Windows.Forms; $d = New-Object System.Windows.Forms.OpenFileDialog; $d.Title = 'Открыть проект KeyAssort'; $d.Filter = 'Проект KeyAssort (*.kap)|*.kap|Все файлы (*.*)|*.*'; if ($d.ShowDialog() -eq 'OK') { Write-Output $d.FileName }"`) do set "PROJ=%%~P"
if "%PROJ%"=="" (
  echo Проект не выбран.
  pause
  exit /b 1
)
if not exist "%PROJ%" (
  echo Проект не найден: %PROJ%
  pause
  exit /b 1
)

:run
echo %PROJ%>"%LAST%"
title KeyAssort OSS - %PROJ%
echo Запуск KeyAssort OSS...
echo Проект: %PROJ%
echo Адрес:  %URL%   (закройте это окно, чтобы остановить сервер)
start "" /b "%PY%" -c "import time, webbrowser; time.sleep(2.5); webbrowser.open(r'%URL%')" >nul 2>&1
"%PY%" -m keyassort.web.app "%PROJ%" --port %PORT%
echo.
echo Сервер остановлен.
pause
exit /b 0

:open_only
if defined KA_NO_BROWSER exit /b 0
start "" "%URL%"
exit /b 0
