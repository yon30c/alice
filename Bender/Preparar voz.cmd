@echo off
setlocal
cd /d "%~dp0"
set "BENDER_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%BENDER_PY%" (
  "%BENDER_PY%" prepare_voice.py
) else (
  py -3 prepare_voice.py
)
if errorlevel 1 (
  echo No se pudo completar la preparacion. Revisa los mensajes anteriores.
) else (
  echo Voz local preparada. Ya puedes abrir Bender.
)
pause
