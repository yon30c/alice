# Alice Desktop

Cliente de escritorio PySide6 para Alice. La interfaz y la captura/reproducción de audio viven en Windows; identidad, contexto, memoria, transcript, STT, TTS y modelos permanecen en el Gateway de Debian.

## Estado

- Chat persistente conectado al Gateway.
- Restauración paginada del transcript y recuperación idempotente de turnos incompletos.
- Tema oscuro, acentos personalizables y una interfaz de chat centrada en la conversación.
- Pestañas separadas **Alice** y **Ajustes**; la pestaña de ajustes reúne conexión, voz, dispositivos de audio y preferencias.
- Vista principal de voz con núcleo animado; el chat se puede mostrar/ocultar y recuerda la preferencia.
- Solo los mensajes del usuario se muestran en burbujas; las respuestas de Alice quedan sin caja y aprovechan el ancho disponible.
- Panel de conversaciones, reloj local y navegación por el índice canónico del Gateway.
- Contrato de voz definido en [Gateway audio contract](../docs/audio-gateway-contract.md).
- Escucha automática y continua en la vista de voz: VAD local detecta frases y pausas de 1,2 s; el audio se envía al STT remoto y la transcripción inicia un turno persistente. El botón permite pausar/reactivar el micrófono; mostrar el chat lo pausa.
- La voz del usuario durante TTS interrumpe la reproducción y se procesa como el siguiente turno. Para evitar que los altavoces se confundan con el usuario, se recomienda usar auriculares.
- Botón Interrumpir y Escape interrumpen la generación o reproducción. La lectura en voz alta se puede desactivar desde Ajustes.
- Ajustes permiten elegir micrófono y salida de audio de Windows, además de mantener la ventana encima de otras.
- La captura y reproducción usan `sounddevice`; no se ejecuta Whisper ni Piper en Windows.
- Los endpoints STT/TTS del Gateway pasaron pruebas de humo en Debian el 7 de diciembre de 2026; la aplicación de escritorio aún requiere validación manual en Windows.

## Configuración

La URL del Gateway y la API key Bearer se configuran desde **Ajustes** dentro de la aplicación. El lanzador no solicita datos ni intenta conectarse antes de abrir la interfaz. El botón **Probar conexión** verifica la dirección, la autenticación Bearer y el almacenamiento persistente de conversaciones. La URL se guarda en preferencias; en Windows, la API key se cifra mediante DPAPI y se guarda separada de `settings.json`, ligada a la cuenta de usuario actual. La variable de entorno `ALICE_API_KEY`, cuando está definida, tiene prioridad y desactiva la edición de la clave en la interfaz; `ALICE_GATEWAY_URL` también conserva prioridad sobre la URL guardada.

Las preferencias locales contienen ajustes visuales, la visibilidad del chat, la URL del Gateway, el interruptor de lectura en voz alta, índices de dispositivos de audio y el UUID de la conversación activa. No contienen transcripciones, mensajes, audio ni secretos.

## Instalación y lanzamiento en Windows 11

Requisitos: Windows 10/11 de 64 bits, Python 3.13 de 64 bits instalado desde python.org con **Python Launcher**, y acceso de red al Gateway de Debian. El instalador no descarga ni instala Python por su cuenta.

1. Descarga o clona el repositorio y conserva la carpeta `alice-desktop` completa.
2. Haz clic derecho en `Preparar Alice.ps1` y ejecútalo con PowerShell, o abre PowerShell en esta carpeta y ejecuta:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\\Preparar Alice.ps1"
   ```

   El preparador crea `.venv` local e instala PySide6 y `sounddevice`. No modifica Python global ni instala nada en Debian.
3. Inicia Alice con doble clic en `Iniciar Alice.cmd`.
4. Alice abre directamente, sin pedir URL ni API key en PowerShell. En la ventana, entra en **Ajustes**, introduce la URL del Gateway y la API key, y pulsa **Probar conexión**. Cuando el resultado sea correcto, pulsa **Guardar preferencias**. La URL se conservará para próximos inicios y, en Windows, la API key quedará protegida con DPAPI.

El lanzador no solicita ni recibe credenciales. Si ya existe una clave protegida, el campo puede dejarse vacío para conservarla. La clave nunca se escribe en `settings.json`, scripts ni repositorio. La protección DPAPI está ligada al perfil de Windows: para migrar a otra cuenta o equipo, configura de nuevo la API key.

Para iniciar desde una terminal sin el script interactivo, con el entorno preparado y ambas variables definidas, ejecuta `python -m alice_desktop` desde esta carpeta. El paquete aún no incluye un ejecutable autónomo `.exe`; el lanzador utiliza el Python 3.13 instalado en Windows.

## Audio en Windows

Instala la dependencia opcional desde `alice-desktop/`:

```powershell
python -m pip install -r requirements-audio.txt
```

PySide6 es una dependencia obligatoria de la interfaz y se instala desde `requirements-desktop.txt` durante la preparación.

Uso:
1. Al entrar en la vista de voz, el micrófono se activa automáticamente y permanece abierto entre frases. Habla con normalidad; tras 1,2 segundos de silencio, Alice Desktop envía el segmento.
2. El Gateway transcribe el WAV mono PCM16 a 16 kHz y el escritorio envía automáticamente el texto como un turno persistente. No se ejecuta STT ni se convierte el audio a texto en Windows. El silencio sin voz no crea mensajes ni inicia un timeout.
3. Pulsa **Micrófono activo · pausar** para detener la escucha o **Activar micrófono** para reanudarla. Mostrar el chat pausa la escucha; volver a la vista de voz la reanuda si no se pausó manualmente.
4. Si hablas mientras Alice reproduce su respuesta, la reproducción se interrumpe y la frase se procesa como el siguiente turno. Usa auriculares para reducir la realimentación de los altavoces, ya que no hay cancelación de eco acústico.
5. Si está activada la lectura en voz alta, Alice reproduce la respuesta mediante PCM recibido desde Phonon en Debian. **Detener voz** o **Escape** también interrumpen la reproducción sin borrar la respuesta textual.

La grabación se mantiene en memoria durante el envío y no se guarda en preferencias ni en el historial local. Windows necesita un dispositivo de entrada compatible con 16 kHz mono PCM16 y un dispositivo de salida. Los dispositivos disponibles se pueden seleccionar en Ajustes; si se elige Predeterminado, se usa el dispositivo predeterminado de Windows. El reconocimiento y la síntesis ocurren exclusivamente en el Gateway; Piper y Whisper locales no se utilizan. La transcripción queda en el transcript de Alice como el mensaje del usuario.

La captura/reproducción y el transporte HTTP se ejecutan en hilos de trabajo, no en el hilo de interfaz de Qt. El cliente exige los encabezados PCM acordados y rechaza formatos de audio inesperados.

El Gateway desplegado ya respondió correctamente a las pruebas de humo de STT/TTS en Debian. La aplicación Alice Desktop todavía no se ha ejecutado ni validado en Windows contra ese Gateway. Sigue la [guía de validación manual](../docs/alice-desktop-validation.md); el usuario ejecuta las pruebas en su PC y no se deben atribuir resultados de escritorio a las pruebas del servidor.
