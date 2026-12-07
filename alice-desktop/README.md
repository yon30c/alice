# Alice Desktop

Cliente de escritorio Tkinter para Alice. La aplicación conserva la presentación local y delega conversación, contexto, memoria, resúmenes, recuperación e inferencia al Gateway de Alice.

## Requisitos

- Python 3.11 o posterior.
- Windows 11 (objetivo inicial).
- Gateway de Alice accesible por red.
- Variables de entorno configuradas:
  - `ALICE_GATEWAY_URL` (por defecto `http://10.0.0.81:8000`)
  - `ALICE_API_KEY` (token Bearer; no se guarda en archivos de preferencias).

## Ejecutar desde el repositorio

Desde la raíz del repositorio, en PowerShell:

```powershell
$env:PYTHONPATH = "$PWD\alice-desktop"
$env:ALICE_GATEWAY_URL = "http://10.0.0.81:8000"
$env:ALICE_API_KEY = "<token>"
py -m alice_desktop
```

Todavía no hay instalador ni ejecutable empaquetado; eso queda para una fase posterior.

## Responsabilidades

- UI Tkinter en español y tres núcleos procedurales.
- Preferencias locales limitadas al aspecto y al UUID de la conversación activa.
- Un mensaje de usuario por solicitud persistente al endpoint OpenAI-compatible existente.
- HTTP ejecutado en un worker thread; nunca bloquear el bucle Tk.
- Reintentos de un turno pendiente reutilizan exactamente el mismo `PendingTurn` y `request_id`.

No se persisten localmente el transcript, las claves, la memoria personal ni los resúmenes. El historial canónico permanece en el Gateway.

## Limitaciones conocidas

- El Gateway todavía no ofrece lectura del transcript para reconstruir visualmente los mensajes previos al reiniciar. La aplicación puede continuar el UUID guardado, pero no repuebla el panel con mensajes antiguos.
- No existe aún un contrato Gateway de audio, streaming de voz o cancelación de generación. Micrófono, faster-whisper remoto y Kokoro no están integrados en esta etapa.
- Un cierre durante el primer turno, antes de que el cliente confirme la respuesta, puede dejar incierto si el servidor creó la conversación. La recuperación transaccional de ese caso requiere persistir localmente la identidad del turno o un mecanismo de consulta idempotente.
- El botón de interrupción no se presenta todavía: el endpoint actual no ofrece cancelación remota.
