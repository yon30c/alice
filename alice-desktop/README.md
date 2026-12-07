# Alice Desktop

Cliente de escritorio Tkinter para Alice. La interfaz y la captura/reproducción de audio viven en Windows; identidad, contexto, memoria, transcript, STT, TTS y modelos permanecen en el Gateway de Debian.

## Estado

- Chat persistente conectado al Gateway.
- Restauración paginada del transcript y recuperación idempotente de turnos incompletos.
- Tema oscuro, selector de núcleos animados y preferencias visuales locales.
- Contrato de voz definido en [Gateway audio contract](../docs/audio-gateway-contract.md).
- Captura push-to-talk, STT remoto, TTS Kokoro y cancelación aún no implementados.
- Sin pruebas ejecutadas ni validación contra el servidor Debian.

## Configuración

Variables de entorno del proceso:
- `ALICE_GATEWAY_URL`: URL base del Gateway (por defecto, `http://10.0.0.81:8000`).
- `ALICE_API_KEY`: token Bearer. No se almacena en las preferencias locales.

Las preferencias locales solo contienen ajustes de interfaz y el UUID de la conversación activa. El transcript no se copia al PC.

## Ejecutar desde el repositorio

Desde `alice-desktop/`, con Python y Tkinter disponibles:

```powershell
python -m alice_desktop
```

El lanzador/paquete de Windows aún está pendiente; esta instrucción documenta el punto de entrada previsto y no afirma que el empaquetado esté listo.
