# Gestión del contexto conversacional

## Objetivo

Mantener conversaciones largas sin enviar todo el historial al modelo en cada turno. PostgreSQL conserva el transcript completo y original; Alice usa checkpoints semánticos validados y una selección acotada de mensajes recientes para construir el prompt.

El contexto conversacional no es Mem0:
- PostgreSQL conserva los mensajes y permite búsquedas históricas.
- alice-context-engine construye y valida checkpoints derivados del transcript.
- Mem0 conserva recuerdos personales duraderos.
- EmbeddingGemma se usa para los embeddings de Mem0, no para resumir conversaciones.
- Phonon y faster-whisper permanecen en el flujo de voz y no participan en la persistencia del contexto.

## Fuentes y responsabilidades

| Fuente | Contenido | Autoridad |
|---|---|---|
| Transcript PostgreSQL | Mensajes originales, secuencia, request ID y estado | Fuente canónica |
| Checkpoint conversacional | Síntesis validada de un rango continuo del transcript | Derivado; nunca sustituye el transcript |
| Mem0 | Recuerdos personales duraderos | Memoria personal independiente |
| Búsqueda FTS | Recuperación puntual de mensajes antiguos | Consulta del transcript original |

No existe una tabla de resúmenes incrementales ni un estado de trabajos en segundo plano. El sistema antiguo se retira mediante la migración 006.

## Generación de checkpoints

El worker consulta conversaciones cuyo transcript tiene al menos 40 mensajes no cubiertos por el checkpoint actual. Por ciclo procesa hasta 20 conversaciones, y cada checkpoint cubre como máximo 100 mensajes de una secuencia continua. El worker solo inicia checkpoints cuando ninguna conversación ha tenido actividad durante 300 segundos. Así evita cambiar de modelo entre turnos mientras el usuario sigue conversando. Si una conversación nueva llega cuando Gemma ya está generando, el turno interactivo espera a que termine esa generación acotada. Los valores se pueden ajustar con:

- ALICE_CONTEXT_CHECKPOINT_MIN_MESSAGES (predeterminado 40).
- ALICE_CONTEXT_CHECKPOINT_MAX_MESSAGES (predeterminado 100).
- ALICE_CONTEXT_CHECKPOINT_POLL_SECONDS (predeterminado 30).
- ALICE_CONTEXT_CHECKPOINT_IDLE_SECONDS (predeterminado 300).
- ALICE_CONTEXT_CHECKPOINT_TIMEOUT_SECONDS (predeterminado 60).
- ALICE_CONTEXT_CHECKPOINT_FAILURE_BACKOFF_SECONDS (predeterminado 300).
- ALICE_CONTEXT_CHECKPOINT_MAX_TOKENS (predeterminado 2048).
- ALICE_CONTEXT_CHECKPOINT_MAX_PROMPT_CHARS (predeterminado 120000).

Antes de generar, el worker lee los estados de las solicitudes y se detiene antes de la primera que no tenga estado terminal (completed o failed). No resume ni interpreta como terminada una solicitud activa. Incluye los mensajes persistidos de los turnos terminales, valida la continuidad del rango y utiliza el checkpoint anterior como contexto para el siguiente.

Gemma 4 E2B es el modelo dedicado a esta tarea. El worker:
1. Espera a que no haya una generación interactiva y obtiene la prioridad BACKGROUND del InferenceGate.
2. Comprueba que el slot compartido del pipeline de voz esté libre y aplaza el checkpoint si STT/TTS ya está activo; libera inmediatamente el semáforo para no bloquear nuevas solicitudes de voz.
3. Descarga MiMo de Ollama si está cargado.
4. Genera el checkpoint con Gemma.
5. Descarga Gemma al terminar, incluso si la generación falla.
6. Valida y persiste el checkpoint mediante compare-and-swap sobre el checkpoint anterior.

La descarga/carga es temporal y exclusiva de esta tarea. Una conversación normal nunca cambia a Gemma: MiMo sigue siendo el modelo conversacional. La memoria EmbeddingGemma y Phonon conservan sus funciones separadas.

La integración usa adaptadores psycopg propios porque Alice utiliza AsyncConnectionPool de psycopg y el paquete del motor ofrece un adaptador PostgreSQL basado en asyncpg. No se crea una segunda conexión ni se duplica el transcript.

## Construcción del prompt

Para cada turno persistente, Alice entrega al motor el transcript original desde el primer mensaje hasta el mensaje actual y el último checkpoint válido. El motor:
- comprueba que el checkpoint pertenece a la conversación y cubre un prefijo continuo;
- excluye del contexto los mensajes ya representados por el checkpoint cuando este es válido;
- conserva turnos completos y el mensaje actual;
- ajusta el contexto al presupuesto disponible;
- puede descartar un checkpoint demasiado grande y volver a seleccionar mensajes desde el transcript original.

La comprobación final de tokens se realiza después de ensamblar el prompt real. Si el mensaje actual no cabe, Alice devuelve un error de contexto en vez de fingir que ha conservado la información.

La búsqueda histórica sigue usando PostgreSQL full-text search sobre los mensajes originales. No se añade otro motor de búsqueda ni una base de datos vectorial para el transcript.

## Persistencia y concurrencia

El esquema alice_context contiene checkpoints y una fila head por conversación. Cada checkpoint guarda su rango de secuencias, contenido validado y referencia al checkpoint anterior. La escritura bloquea el head y comprueba que el checkpoint previo esperado siga siendo el actual. Dos workers concurrentes no pueden sobrescribir silenciosamente una cobertura más reciente.

Los checkpoints son derivados y reconstruibles. Un fallo de generación no provoca reintentos inmediatos: el worker espera el intervalo de backoff configurado antes de volver a intentarlo. Los mensajes originales no se actualizan ni eliminan al crear o validar un checkpoint.

## Migraciones

- 001–004 describen la evolución histórica del esquema de conversaciones, resúmenes y Work Manager.
- 005 añade alice_context.checkpoints y alice_context.checkpoint_heads.
- 006 elimina conversation_summaries, summary_jobs, conversation_work, telegram_work_outbox y la relación de aclaraciones, preservando conversaciones, solicitudes, mensajes, búsqueda FTS y offsets de Telegram.

Las migraciones 001–005 no se reescriben porque ya pueden estar registradas en instalaciones existentes. La migración 006 se aplica en orden después de la creación del esquema de checkpoints.

## Estado de validación

La integración está implementada en la rama feature/context-engine-replace-summaries. No se ha afirmado que compile, que las migraciones se hayan aplicado en Debian ni que la generación Gemma se haya validado en la RTX 3060. Esas comprobaciones requieren los logs del host después de desplegar la rama.
