@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Iniciar Alice.ps1"
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" (
    echo.
    echo Alice Desktop termino con un error. Revisa el mensaje anterior.
    pause
)
exit /b %RESULT%
