# Validación manual de Alice Desktop

Estado (9 de diciembre de 2026): el endpoint TTS integrado del Gateway devolvió PCM válido y Alice Desktop reprodujo una respuesta audible en Windows el 8 de diciembre. La incidencia se resolvió seleccionando el dispositivo de salida PortAudio correcto en las preferencias locales. Pruebas locales verificaron el envío automático de la transcripción, la detección de pausa y la cancelación por segundo clic; no validan el micrófono, la red ni el Gateway reales. La validación manual completa de voz, interrupción, recuperación, conversaciones y las cinco voces sigue pendiente.

## 1. Actualizar el cliente en Windows

Desde la carpeta local del repositorio, abre PowerShell y revisa primero el estado:

```powershell
git status --short --branch
```

Si hay cambios locales sin guardar, no continúes con el pull hasta revisarlos. Si el árbol está limpio:

```powershell
git switch main
git pull --ff-only origin main
```

## 2. Preparar e iniciar

Abre PowerShell dentro de `alice-desktop`:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\Preparar Alice.ps1"
```

El preparador usa Python 3.13 de 64 bits, instala PySide6 y prepara el entorno virtual local con `sounddevice`. No instala ni modifica componentes en Debian.

Después inicia con doble clic en `Iniciar Alice.cmd` o desde PowerShell:

```powershell
.\Iniciar Alice.cmd
```

## 3. Configurar el Gateway

En **Ajustes**:

1. En la misma red LAN, usa `http://10.0.0.81:8000`. Si el PC está conectado por Tailscale y no está en la LAN, usa la dirección Tailscale del servidor.
2. Introduce la API key Bearer configurada en el servidor. No la pegues en chats, capturas ni registros.
3. Pulsa **Probar conexión**. Debe confirmar acceso al Gateway, autenticación y almacenamiento de conversaciones.
4. Selecciona inicialmente los dispositivos predeterminados de Windows.
5. Pulsa **Guardar conexión y preferencias**.

La URL y las preferencias se guardan localmente. La API key permanece solo en memoria durante la sesión.

## 4. Validación de chat y persistencia

1. Al iniciar con Gateway configurado, confirma que aparece la vista de voz, el núcleo animado y el indicador **Micrófono activo · pausar**.
2. Pulsa **Mostrar chat**. Envía un mensaje escrito sencillo, por ejemplo: `Hola Alice. Confirma que recibes mis mensajes desde el escritorio.`
3. Comprueba que el mensaje del usuario aparece en una burbuja ancha a la derecha, que la respuesta de Alice no está dentro de una burbuja y que aparecen sus fragmentos progresivamente.
4. Pulsa **Ocultar chat** durante una respuesta o después de ella; confirma que vuelve la vista del núcleo y que puedes usar voz.
5. Cierra Alice normalmente y vuelve a abrirla. Confirma que recuerda si dejaste el chat visible u oculto y que el historial sigue restaurándose desde el Gateway al mostrarlo.
6. Crea una conversación nueva y verifica que aparece en el panel lateral después del primer turno.
7. Cambia entre dos conversaciones y comprueba que cada transcript corresponde a la conversación seleccionada.

## 5. Validación de voz

1. En Ajustes, confirma que está activada la lectura en voz alta.
2. Sin pulsar el botón, habla una frase de varios segundos. Tras una pausa natural de 1,2 segundos, Alice Desktop debe enviar el WAV a Alice, recibir la transcripción del servidor y enviarla automáticamente como turno persistente. No debe transcribir localmente ni esperar confirmación manual.
3. Comprueba que el mensaje reconocido aparece en el historial y que Alice responde por voz con Phonon y la voz seleccionada en Ajustes. Esta reproducción integrada quedó confirmada el 8 de diciembre de 2026 con Regina.
4. Habla varias frases seguidas, incluidas mientras Alice responde. Cada frase debe procesarse en orden; al empezar a hablar durante TTS, la reproducción debe detenerse. Usa auriculares para evitar que el audio de Alice active el micrófono.
5. Pulsa **Micrófono activo · pausar**. Confirma que el indicador cambia y que el silencio no genera mensajes; pulsa **Activar micrófono** y verifica que vuelve a escuchar.
6. Pulsa **Mostrar chat** y confirma que se detiene la captura continua. Vuelve a **Ocultar chat** y confirma que se reactiva automáticamente si no pausaste el micrófono.
7. Pulsa **Detener voz** o **Escape** durante la reproducción. El audio debe detenerse sin borrar la respuesta escrita.
8. Repite la prueba con un dispositivo de entrada no disponible; la interfaz debe mostrar el error y permitir reintentar desde el botón del micrófono.

## 6. Normalización de voz

La síntesis del Gateway aplica `alice/tts_text.py` únicamente a la copia que se envía a Phonon. El texto original de Alice no se modifica en el transcript ni en la interfaz.

La normalización contempla formato Markdown, enlaces, emojis, números, fechas día/mes/año, horas, monedas (incluidos RD$ y USD), porcentajes, unidades, abreviaturas y siglas configurables. Después divide el texto en fragmentos breves para sintetizarlos en orden.

Validación manual:

1. Solicita una respuesta que incluya una fecha como `05/12/2026`, una hora como `3:30 pm`, un importe `RD$1,500.50` y una medida `8 GB`.
2. Comprueba que la voz pronuncia esos elementos de forma natural.
3. Comprueba que el texto visible conserva exactamente el formato original, sin convertirlo a palabras.
4. Solicita una respuesta larga y verifica que la reproducción mantiene el orden de las frases.

## 7. Interrupción y recuperación

1. Envía una pregunta que genere una respuesta relativamente larga.
2. Pulsa **Interrumpir** o **Escape** durante la generación.
3. Comprueba que se detiene el flujo y aparece la opción **Reintentar**.
4. Pulsa **Reintentar**. El cliente debe reutilizar el mismo `request_id` del turno pendiente, sin duplicar el mensaje del usuario.
5. Durante una reproducción Phonon, vuelve a probar **Detener voz** y **Escape**. La respuesta textual debe permanecer en el transcript.

## 8. Si algo falla

Anota el paso exacto, el mensaje visible de Alice y si el problema ocurrió en chat, captura, STT o TTS. No compartas la API key ni archivos de audio privados.

### Alice muestra «Alice está hablando…» pero no se oye

1. Abre **Ajustes** y revisa el dispositivo de salida seleccionado.
2. Comprueba que el dispositivo elegido corresponde a la salida física que estás usando y que Windows no está enviando el audio a otro destino.
3. Si es necesario, selecciona explícitamente otro dispositivo de salida disponible, guarda las preferencias y reinicia Alice Desktop.
4. Los índices de `sounddevice`/PortAudio dependen del equipo y de sus controladores. En el PC usado para la validación del 8 de diciembre, `1` correspondía a Realtek MME y funcionó; `3` correspondía a Realtek DirectSound y no produjo sonido en Alice. No copies esos índices en otro equipo sin comprobar su enumeración.
5. Si una prueba aislada de salida de audio funciona pero Alice sigue en silencio, conserva el valor seleccionado y registra el problema antes de cambiar el Gateway o Phonon.

En Debian, consulta los registros recientes:

```bash
sudo journalctl -u alice.service --since "5 minutes ago" --no-pager
```

Para problemas de CUDA/VRAM:

```bash
nvidia-smi
```

No cambies los modelos, los permisos de systemd ni la configuración de GPU como parte de esta validación. Primero revisaremos el error concreto.

## Criterios de aceptación

- [ ] La aplicación inicia y permanece interactiva.
- [ ] La conexión autenticada con el Gateway es correcta.
- [ ] El chat transmite respuestas y restaura el historial.
- [ ] La vista de voz muestra el núcleo animado y permite ocultar/mostrar el chat recordando la preferencia.
- [ ] Solo los mensajes del usuario tienen burbuja; las respuestas de Alice se muestran sin caja y con ancho suficiente.
- [ ] El panel lateral cambia entre conversaciones sin mezclar historiales.
- [ ] En la vista de voz, la captura se activa automáticamente; una pausa de 1,2 s envía el audio a Alice para transcribirlo y crea automáticamente un turno de chat en español.
- [ ] Mostrar el chat pausa la escucha; volver a la vista de voz la reanuda si no se pausó manualmente.
- [ ] Hablar durante TTS interrumpe la reproducción y encola el siguiente turno sin solapar solicitudes persistentes.
- [ ] En la vista de chat, un segundo clic cancela la captura manual sin enviar un turno.
- [x] Una respuesta de Alice se reproduce con Phonon desde Debian en Windows (Regina; validado el 8 de diciembre de 2026).
- [ ] La voz normaliza fechas, horas, importes, unidades, números y siglas sin modificar el texto visible.
- [ ] Las respuestas largas se sintetizan en fragmentos ordenados.
- [ ] Interrumpir chat y audio funciona sin perder el turno o la respuesta ya confirmada.
- [ ] Reintentar conserva el mismo `request_id`.
