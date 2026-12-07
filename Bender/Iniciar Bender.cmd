@echo off
setlocal
cd /d "%~dp0"
set "BENDER_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%BENDER_PY%" goto bundled
py -3 -c "import tkinter" >nul 2>&1
if not errorlevel 1 goto launcher
echo Bender necesita Python 3.10 o posterior con Tkinter.
echo Instala Python para Windows desde python.org y vuelve a abrir este archivo.
pause
exit /b 1
:bundled
set "BENDER_PYW=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe"
if exist "%BENDER_PYW%" (
  start "Bender" "%BENDER_PYW%" app.py
) else (
  start "Bender" "%BENDER_PY%" app.py
)
exit /b
:launcher
start "Bender" pyw -3 app.py
exit /b
