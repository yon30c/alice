# Migración de Bender a alice-desktop

Estado: el cliente Gateway y sus flujos persistentes están implementados. El punto de entrada ahora usa PySide6, conservando en Python la lógica de Gateway, preferencias y audio; el código Tkinter anterior queda temporalmente como respaldo en `legacy_tk_app.py` durante la validación. La vista principal prioriza voz y recupera el núcleo animado; el chat se alterna desde el encabezado. En el chat, solo los mensajes del usuario llevan burbuja. La validación integral en Windows sigue pendiente. Consulta la [guía de validación manual](alice-desktop-validation.md).

## Objetivo

Convertir el prototipo Tkinter de `Bender/` en un cliente de escritorio ligero para Alice. El cliente se limita a interfaz, captura de micrófono, reproducción de audio recibido y transporte HTTP. La inteligencia, identidad, personalidad, memoria, transcript, resúmenes, recuperación y herramientas pertenecen al Gateway de Alice en Debian.

Toda la interacción visible con Alice será en español. El prompt interno de Alice permanece en inglés y vive exclusivamente en el servidor.

## Decisión de interfaz

PySide6 reemplaza Tkinter como toolkit visible. Se mantiene Python y se reutilizan el cliente Gateway, la lógica de persistencia, las preferencias y el transporte de audio. El cambio se limita a la capa de presentación; no agrega un runtime JavaScript ni cambia los servicios de Debian.

## Inventario del prototipo

### Conservar como base visual y de interacción

- `app.py`: ventana principal del prototipo, cola de eventos, red/trabajo fuera del hilo Tkinter, controles y ciclo de vida. Requirió una refactorización amplia.
- `bender/shell.py`: composición de la ventana, panel de chat, botones, atajos F8/Escape y distribución.
- `bender/theme.py`: paleta oscura y estilos ttk.
- `bender/visual.py`: los tres núcleos procedurales y su animación.
- `bender/core_picker.py`: comparador y selector de los tres núcleos.
- Parte de `bender/config.py`: preferencias puramente visuales, dispositivo de entrada y preferencias locales de interfaz. Se eliminarán las opciones de proveedor/modelo, memoria, agenda y aprendizaje.
- Captura de micrófono de `bender/audio.py`: se puede reutilizar como captura PCM/WAV en Windows, separándola de los motores STT/TTS.

### Retirar del cliente

- `bender/core.py`: proveedores Ollama/OpenAI y conversación efímera local. Se reemplaza por un cliente del Gateway.
- `bender/dialogue.py`: estado conversacional local; la continuidad pasa al Gateway.
- `bender/memory.py`, `server/memory_rpc.py`, `server/memory_store.py`, `deploy_memory.py`: memoria SQLite/SSH independiente. Alice usa Mem0 en Debian.
- `bender/learning.py`: aprendizaje y extracción de recuerdos locales. La memoria autónoma pertenece a Alice.
- `bender/agenda.py`, `bender/agenda_ui.py`, `server/agenda_store.py`: agenda independiente del prototipo.
- `bender/organizer.py`, `server/organizer_store.py`: notas y pendientes independientes.
- `bender/voice.py`: parser local de órdenes de voz y controles que dependen de las herramientas retiradas.
- Funcionalidades de Shell/comandos del PC y todo flujo que permita al cliente decidir o ejecutar acciones de Alice.

### Reemplazar para la arquitectura de voz acordada

- El cliente conserva captura de micrófono y reproducción de audio.
- Se retiran faster-whisper y Piper del PC, junto con `WhisperRecognizer`, `PiperSpeaker`, `RobotEffect`, `prepare_voice.py`, `Preparar voz.cmd`, `requirements-voice.txt`, modelos y copias vendorizadas.
- La voz se procesa en Debian: faster-whisper para STT y Phonon 0.8.1 con CUDA como motor TTS.
- El Gateway es el punto de entrada/salida de audio. El cliente implementa `POST /v1/audio/transcriptions`, `POST /v1/audio/speech` y streaming SSE persistente con cancelación por desconexión.
- En la vista de voz, la escucha se activa automáticamente y permanece abierta entre frases. La pausa de 1,2 segundos cierra cada segmento; el botón permite pausar/reactivar el micrófono y mostrar el chat detiene la captura. No hay palabra de activación.

## Contrato de chat que debe usar el cliente

Usar exclusivamente el endpoint OpenAI-compatible existente:

`POST /v1/chat/completions`

Cada turno persistente enviará:
- `model: "alice-local"`
- `conversation_id`: UUID persistente de la conversación.
- `conversation_action`: `create` al crearla y `continue` en los turnos posteriores.
- `request_id`: UUID nuevo por turno; se reutiliza sin cambios al reintentar ese mismo turno.
- `messages`: exactamente un mensaje nuevo con rol `user`.
- `stream: true` para recibir deltas SSE e interrumpir la generación cerrando la respuesta HTTP. Un reintento conserva el mismo `request_id`.

Autenticación Bearer con `ALICE_API_KEY`. La URL se guarda en las preferencias locales. La API key se introduce en Ajustes y permanece solo en memoria durante la sesión; el lanzador no solicita credenciales ni las persiste.

No enviar el historial completo, instrucciones de personalidad, recuerdos, resumen ni mensajes assistant desde el cliente. El Gateway es la autoridad de todo ese contexto.

## Hallazgos que condicionan la implementación

1. El Gateway actual implementa el contrato persistente de POST, idempotencia, resúmenes y búsqueda de transcript.
2. El servicio mantiene compatibilidad stateless si no recibe los tres identificadores, pero el nuevo cliente siempre usará el modo persistente.
3. La integración persistente requiere que `ALICE_CONVERSATIONS_DATABASE_URL`, la base `alice_conversations` y el rol `alice_chat_app` estén provisionados en Debian. El despliegue operativo ya tiene la variable configurada y la migración aplicada; la conexión desde Alice Desktop y la restauración real del transcript deben validarse desde Windows.
4. El Gateway devuelve la respuesta del turno y permite recuperar el transcript mediante GET paginado en la misma ruta `/v1/chat/completions`. También expone `GET /v1/conversations` para listar conversaciones no vacías con título derivado del primer mensaje, vista previa y fecha de actividad. Alice Desktop restaura el transcript y recupera turnos incompletos con el mismo `request_id`.
5. El contrato de audio está implementado. faster-whisper reconoce WAV PCM16 a 16 kHz y su prueba de humo en Debian pasó; el CLI de Phonon se probó independientemente y genera WAV mono PCM16 a 24 kHz. La validación del endpoint TTS integrado y de la aplicación de escritorio en Windows sigue pendiente.

## Secuencia de migración

1. Mantener `Bender/` intacto como referencia hasta completar la adaptación.
2. Crear el cliente `alice-desktop` con identidad, nombres, rutas y documentación propios.
3. Sustituir el proveedor/conversación local por el cliente HTTP persistente del Gateway.
4. Retirar del cliente los módulos y pantallas de agenda, notas, pendientes, memoria y aprendizaje.
5. Conservar y pulir la interfaz, núcleos, chat, ajustes visuales, captura de micrófono y controles de interrupción.
6. [x] Resolver la recuperación visual del transcript mediante lectura paginada en la ruta de chat existente; persistir el UUID local antes del primer POST.
7. [x] Definir el contrato de audio de Debian con faster-whisper y Phonon.
8. [x] Implementar los endpoints STT/TTS en el Gateway. La validación del endpoint TTS con Phonon y el perfil de latencia, VRAM, concurrencia y cancelación siguen pendientes en Debian.
9. [x] Integrar escucha continua en la vista de voz, detección local de pausa, STT remoto y reproducción remota en Alice Desktop.
10. Añadir reloj local de Windows y panel lateral plegable alimentado por el índice canónico del Gateway; no se guardan transcripciones ni índices de conversación en el PC.
11. Completar menú principal, tooltips y selección local de dispositivos de entrada/salida de Windows; el procesamiento STT/TTS continúa en Debian.
12. [x] Mover URL y API key a Ajustes dentro de Alice; añadir prueba de conexión autenticada y del almacenamiento persistente; hacer que el lanzador abra la interfaz sin prompts.
13. Validar con el usuario la aplicación en Windows contra el Gateway desplegado; las pruebas automatizadas y la validación de escritorio las ejecutará el usuario localmente.

## Límites de esta fase

No se modifican Debian, PostgreSQL, la base de datos, el servicio systemd ni los secretos. No se ejecutan pruebas. No se modifica Debian ni se instalan dependencias en el servidor. `Bender/` permanece intacto como referencia; el lanzador de Windows está implementado, pero todavía requiere ejecución y validación manual en Windows. No se ha creado un `.exe` autónomo.
