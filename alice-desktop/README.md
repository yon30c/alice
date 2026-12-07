# Alice Desktop

Cliente de escritorio Tkinter para Alice. La interfaz y la captura/reproducción de audio viven en Windows; identidad, contexto, memoria, transcript, STT, TTS y modelos permanecen en el Gateway de Debian.

## Estado

- Chat persistente conectado al Gateway.
- Restauración paginada del transcript y recuperación idempotente de turnos incompletos.
- Tema oscuro, selector de núcleos animados, menú principal y tooltips contextuales.
- Reloj local, panel de conversaciones plegable y navegación por el índice canónico del Gateway.
- Contrato de voz definido en [Gateway audio contract](../docs/audio-gateway-contract.md).
- Captura push-to-talk a 16 kHz PCM16, STT remoto, confirmación/edición de transcripción y reproducción Kokoro PCM 24 kHz.
- Botón Interrumpir y Escape interrumpen la generación o reproducción. La voz se puede desactivar desde Ajustes.
- Ajustes permiten elegir micrófono y salida de audio de Windows, además de mantener la ventana encima de otras.
- La captura y reproducción usan `sounddevice`; no se ejecuta Whisper ni Piper en Windows.
- Sin pruebas ejecutadas ni validación contra el servidor Debian.

## Configuración

Variables de entorno del proceso:
- `ALICE_GATEWAY_URL`: URL base del Gateway (por defecto, `http://10.0.0.81:8000`).
- `ALICE_API_KEY`: token Bearer. No se almacena en las preferencias locales.

Las preferencias locales solo contienen ajustes visuales, el interruptor de lectura en voz alta, los índices de dispositivos de audio elegidos y el UUID de la conversación activa. No contienen transcripciones, audio ni secretos. No se guardan transcripciones, mensajes, audio ni secretos.

## Ejecutar desde el repositorio

Desde `alice-desktop/`, con Python y Tkinter disponibles:

```powershell
python -m alice_desktop
```

El lanzador/paquete de Windows aún está pendiente; esta instrucción documenta el punto de entrada previsto y no afirma que el empaquetado esté listo.

## Audio en Windows

Instala la dependencia opcional desde `alice-desktop/`:

```powershell
python -m pip install -r requirements-audio.txt
```

Uso:
1. Mantén pulsado **◉ Mantener para hablar** mientras hablas.
2. Suelta el botón para enviar la grabación WAV mono PCM16 a 16 kHz al Gateway.
3. Revisa o corrige el texto reconocido en el cuadro de escritura.
4. Pulsa **Enviar** para crear el turno persistente normal.
5. Si está activada la lectura en voz alta, Alice reproduce la respuesta mediante PCM recibido desde Kokoro en Debian.
6. **Detener voz** o **Escape** interrumpe la reproducción sin borrar la respuesta textual.

La grabación se mantiene en memoria durante el envío y no se guarda en preferencias ni en el historial local. Windows necesita un dispositivo de entrada compatible con 16 kHz mono PCM16 y un dispositivo de salida. Los dispositivos disponibles se pueden seleccionar en Ajustes; si se elige Predeterminado, se usa el dispositivo predeterminado de Windows. El reconocimiento y la síntesis ocurren exclusivamente en el Gateway; Piper y Whisper locales no se utilizan.

La captura/reproducción y el transporte HTTP se ejecutan en hilos de trabajo, no en el hilo de Tkinter. El cliente exige los encabezados PCM acordados y rechaza formatos de audio inesperados.

Esta integración está implementada en el repositorio, pero todavía no se ha ejecutado ni validado en Windows ni contra el Gateway desplegado. No se han ejecutado pruebas.
