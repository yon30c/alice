[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$DesktopRoot = $PSScriptRoot
$Python = Join-Path $DesktopRoot ".venv\Scripts\python.exe"
$GatewayDefault = "http://10.0.0.81:8000"

function Stop-Launcher([string]$Message) {
    Write-Host ""
    Write-Host $Message -ForegroundColor Red
    Read-Host "Pulsa Enter para cerrar"
    exit 1
}

Write-Host "Alice Desktop" -ForegroundColor Cyan
Write-Host "La clave se solicita de forma oculta y solo se entrega al proceso de Alice."
Write-Host "No se escribe en el archivo de preferencias ni en el disco."
Write-Host ""

if (-not (Test-Path $Python)) {
    Stop-Launcher "Alice aún no está preparada. Ejecuta primero 'Preparar Alice.ps1'."
}

$Gateway = $env:ALICE_GATEWAY_URL
if ([string]::IsNullOrWhiteSpace($Gateway)) {
    $Gateway = Read-Host "URL del Gateway [$GatewayDefault]"
    if ([string]::IsNullOrWhiteSpace($Gateway)) { $Gateway = $GatewayDefault }
}
$env:ALICE_GATEWAY_URL = $Gateway.Trim()

$CreatedSecret = $false
$SecureKey = $null
$PushedLocation = $false
$Bstr = [IntPtr]::Zero
try {
    if ([string]::IsNullOrWhiteSpace($env:ALICE_API_KEY)) {
        $SecureKey = Read-Host "Clave ALICE_API_KEY" -AsSecureString
        if ($SecureKey.Length -lt 32) {
            Stop-Launcher "La clave debe tener al menos 32 caracteres."
        }
        $Bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureKey)
        $env:ALICE_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($Bstr)
        $CreatedSecret = $true
    }

    if ($env:ALICE_API_KEY.Length -lt 32) {
        Stop-Launcher "ALICE_API_KEY no cumple el mínimo de 32 caracteres."
    }

    Push-Location -LiteralPath $DesktopRoot
    $PushedLocation = $true
    Write-Host ""
    Write-Host "Conectando con $env:ALICE_GATEWAY_URL ..." -ForegroundColor Cyan
    & $Python -m alice_desktop
    $ExitCode = $LASTEXITCODE
}
catch {
    Write-Host "No se pudo iniciar Alice: $($_.Exception.Message)" -ForegroundColor Red
    $ExitCode = 1
}
finally {
    if ($Bstr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($Bstr)
    }
    if ($null -ne $SecureKey) {
        $SecureKey.Dispose()
    }
    if ($CreatedSecret) {
        Remove-Item Env:ALICE_API_KEY -ErrorAction SilentlyContinue
    }
    if ($PushedLocation) {
        Pop-Location
    }
    Remove-Item Env:ALICE_GATEWAY_URL -ErrorAction SilentlyContinue
}

exit $ExitCode
