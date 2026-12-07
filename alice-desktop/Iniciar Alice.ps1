[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$DesktopRoot = $PSScriptRoot
$Python = Join-Path $DesktopRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $Python)) {
    Write-Host ""
    Write-Host "Alice aún no está preparada. Ejecuta primero 'Preparar Alice.ps1'." -ForegroundColor Red
    Read-Host "Pulsa Enter para cerrar"
    exit 1
}

$PushedLocation = $false
try {
    Push-Location -LiteralPath $DesktopRoot
    $PushedLocation = $true
    & $Python -m alice_desktop
    $ExitCode = $LASTEXITCODE
}
catch {
    Write-Host "No se pudo iniciar Alice: $($_.Exception.Message)" -ForegroundColor Red
    Read-Host "Pulsa Enter para cerrar"
    $ExitCode = 1
}
finally {
    if ($PushedLocation) {
        Pop-Location
    }
}

exit $ExitCode
