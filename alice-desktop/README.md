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
- Los endpoints STT/TTS del Gateway pasaron pruebas de humo en Debian el 7 de diciembre de 2026; la aplicación de escritorio aún requiere validación manual en Windows.

## Configuración

La URL del Gateway y la API key Bearer se configuran desde **Ajustes** dentro de la aplicación. El lanzador no solicita datos ni intenta conectarse antes de abrir la interfaz. El botón **Probar conexión** verifica la dirección, la autenticación Bearer y el almacenamiento persistente de conversaciones. La URL se guarda en preferencias; la API key solo permanece en memoria durante la sesión y nunca se escribe en disco. Como alternativa avanzada, se aceptan las variables de entorno `ALICE_GATEWAY_URL` y `ALICE_API_KEY`.

Las preferencias locales contienen ajustes visuales, la URL del Gateway, el interruptor de lectura en voz alta, índices de dispositivos de audio y el UUID de la conversación activa. No contienen transcripciones, mensajes, audio ni secretos.

## Instalación y lanzamiento en Windows 11

Requisitos: Windows 10/11 de 64 bits, Python 3.13 de 64 bits instalado desde python.org con **Python Launcher** y **Tcl/Tk** habilitados, y acceso de red al Gateway de Debian. El instalador no descarga ni instala Python por su cuenta.

1. Descarga o clona el repositorio y conserva la carpeta `alice-desktop` completa.
2. Haz clic derecho en `Preparar Alice.ps1` y ejecútalo con PowerShell, o abre PowerShell en esta carpeta y ejecuta:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\\Preparar Alice.ps1"
   ```

   El preparador crea `.venv` local e instala `sounddevice` para el micrófono y la salida de audio. No modifica Python global ni instala nada en Debian.
3. Inicia Alice con doble clic en `Iniciar Alice.cmd`.
4. Alice abre directamente, sin pedir URL ni API key en PowerShell. En la ventana, entra en **Ajustes**, introduce la URL del Gateway y la API key, y pulsa **Probar conexión**. Cuando el resultado sea correcto, pulsa **Guardar conexión y preferencias**. La URL se conservará para próximos inicios; la API key solo vivirá en memoria hasta cerrar Alice.

El lanzador no solicita ni recibe credenciales. Si la clave ya se introdujo en Ajustes durante esta sesión, el campo puede dejarse vacío para conservarla en memoria. El secreto no se escribe en `settings.json`, scripts ni repositorio.

Para iniciar desde una terminal sin el script interactivo, con el entorno preparado y ambas variables definidas, ejecuta `python -m alice_desktop` desde esta carpeta. El paquete aún no incluye un ejecutable autónomo `.exe`; el lanzador utiliza el Python 3.13 instalado en Windows.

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

El Gateway desplegado ya respondió correctamente a las pruebas de humo de STT/TTS en Debian. La aplicación Alice Desktop todavía no se ha ejecutado ni validado en Windows contra ese Gateway. Sigue la [guía de validación manual](../docs/alice-desktop-validation.md); el usuario ejecuta las pruebas en su PC y no se deben atribuir resultados de escritorio a las pruebas del servidor.
