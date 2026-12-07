[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$DesktopRoot = $PSScriptRoot
$VenvPython = Join-Path $DesktopRoot ".venv\Scripts\python.exe"
$AudioRequirements = Join-Path $DesktopRoot "requirements-audio.txt"

function Stop-Setup([string]$Message) {
    Write-Host ""
    Write-Host $Message -ForegroundColor Red
    Read-Host "Pulsa Enter para cerrar"
    exit 1
}

Write-Host "Preparación de Alice Desktop" -ForegroundColor Cyan
Write-Host "Directorio: $DesktopRoot"
Write-Host ""

$PyLauncher = Get-Command "py.exe" -ErrorAction SilentlyContinue
if (-not $PyLauncher) {
    Stop-Setup "No encuentro el lanzador py.exe. Instala Python 3.13 de 64 bits desde python.org y activa Python Launcher."
}

& $PyLauncher.Source -3.13 -c "import sys, tkinter; assert sys.version_info[:2] == (3, 13); print('Python', sys.version.split()[0], '- Tkinter disponible')"
if ($LASTEXITCODE -ne 0) {
    Stop-Setup "No pude iniciar Python 3.13 o Tkinter no está instalado. Reinstala Python 3.13 de 64 bits incluyendo Tcl/Tk y Python Launcher."
}

if (-not (Test-Path $VenvPython)) {
    Write-Host "Creando entorno virtual..." -ForegroundColor Cyan
    & $PyLauncher.Source -3.13 -m venv (Join-Path $DesktopRoot ".venv")
    if ($LASTEXITCODE -ne 0) { Stop-Setup "No se pudo crear el entorno virtual." }
} else {
    Write-Host "Entorno virtual existente: se conservará." -ForegroundColor DarkGray
}

if (-not (Test-Path $AudioRequirements)) {
    Stop-Setup "No encuentro requirements-audio.txt. Comprueba que descargaste el proyecto completo."
}

Write-Host "Instalando soporte de micrófono y reproducción..." -ForegroundColor Cyan
& $VenvPython -m pip install -r $AudioRequirements
if ($LASTEXITCODE -ne 0) {
    Stop-Setup "Falló la instalación de sounddevice. Revisa la conexión y vuelve a ejecutar este preparador."
}

& $VenvPython -c "import tkinter, sounddevice; print('Tkinter y sounddevice disponibles')"
if ($LASTEXITCODE -ne 0) {
    Stop-Setup "La comprobación final de dependencias no fue satisfactoria."
}

Write-Host ""
Write-Host "Alice Desktop está preparada." -ForegroundColor Green
Write-Host "Inicia la aplicación con: Iniciar Alice.cmd"
Read-Host "Pulsa Enter para cerrar"
