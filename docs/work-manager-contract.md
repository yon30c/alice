# Alice — Contrato técnico v1
## Work Manager y Agent Runtime

**Estado:** diseño acordado; pendiente de implementación, revisión detallada y validación local.  
**Alcance:** Alice Core, Alice Desktop y Telegram. Open WebUI queda fuera de este trabajo.

Este documento es el contrato de referencia para la futura implementación. No implica que las capacidades descritas ya estén implementadas ni que el servicio haya sido desplegado.

## 1. Principio de Alice única

**Alice es una sola persona digital, persistente y coherente.** Alice Desktop, Telegram y cualquier otra plataforma presente o futura son únicamente interfaces para comunicarse con la misma Alice; no son agentes, instancias ni identidades independientes.

Por tanto, en todas las interfaces autorizadas:

- Alice conserva una única identidad y un único sentido de continuidad.
- La memoria de Alice es compartida. Lo que aprende y recuerda de sus conversaciones con el usuario puede recuperarse desde cualquier interfaz.
- El historial de conversaciones y los trabajos en curso o pendientes siguen perteneciendo a Alice aunque se hayan iniciado en otra plataforma.
- Una consulta, decisión, compromiso o resultado no queda ligado exclusivamente al canal donde surgió.
- Alice puede recuperar el contexto relevante de conversaciones anteriores y relacionarlo con la conversación o el trabajo actual.
- Cambiar de interfaz no reinicia a Alice, no crea otra memoria y no obliga al usuario a repetir lo que ya habló o estaba trabajando con ella.

Las conversaciones pueden conservar identificadores e historiales separados por razones de organización, transporte o presentación. Eso no las convierte en agentes distintos ni en memorias independientes. Alice debe poder buscar y recuperar el contexto pertinente de sus conversaciones autorizadas y de sus trabajos compartidos. No necesita insertar indiscriminadamente todo el historial en cada prompt: debe recuperar lo relevante sin perder la continuidad global.

El estado específico de una plataforma se limita a autenticación, transporte, presentación, identificadores de conversación y destino de entrega. Esos metadatos indican cómo comunicarse con el usuario, nunca qué Alice está hablando con él.

## 2. Objetivo y principios

Alice debe poder recibir solicitudes desde cualquier interfaz autorizada, ejecutar trabajos autónomos en segundo plano, mantener conversaciones mientras trabaja, conservar progreso, recuperarse de reinicios y entregar resultados por el canal actual del usuario. Cuando una solicitud requiera trabajo autónomo, Alice debe persistir el trabajo antes de confirmar que lo ha aceptado y responder con una confirmación breve sin esperar a que termine. La restricción única de `work_jobs` sobre la solicitud de origen evita crear trabajos duplicados en reintentos.

**Principio fundamental:** el modelo dirige el razonamiento y la resolución de objetivos. El runtime administra identidad, capacidades, permisos, ejecución, persistencia, concurrencia, recuperación y entrega.

El runtime no debe convertirse en un planificador rígido que dicte a Alice cómo resolver cada objetivo.

La autonomía opera dentro de los permisos concedidos y de límites configurables de recursos. Alice no puede cambiar sus propias reglas, elevar su autoridad ni concederse permisos.

## 3. Identidades y cardinalidad

Se distinguen cuatro identidades:

- `principal_id`: identifica al usuario independientemente del canal.
- `conversation_id`: identifica una conversación y su historial.
- `request_id`: identifica una solicitud concreta y permite idempotencia.
- `work_id`: identifica el trabajo autónomo originado por una solicitud.

Una solicitud origina como máximo un trabajo. Si Alice identifica varios objetivos separables, los organiza como subtareas dentro de ese trabajo.

Cambiar el plan, dividir una subtarea o reorganizar el árbol no crea otro `work_id`.

El `principal_id` se obtiene de la identidad autenticada que el servidor asocia al canal; no se acepta como autoridad un identificador arbitrario enviado por el modelo o por contenido conversacional. En la instalación personal actual, Alice Desktop, el usuario privado autorizado de Telegram y cualquier otra interfaz autorizada del mismo usuario deben resolverse al mismo principal.

## 4. Componentes y responsabilidades

### Conversation Runtime
Gestiona conversaciones, solicitudes, historial y asociación de mensajes con consultas pendientes. Vincula todas las conversaciones autorizadas al mismo principal y permite recuperar el contexto compartido relevante. Mantiene la actividad reciente y los destinos de comunicación por interfaz.

### Work Manager
Crea, reclama, pausa, reanuda, recupera y finaliza trabajos. Gestiona subtareas, leases, checkpoints, resultados y entregas pendientes. No decide cómo resolver el objetivo.

### Agent Loop
Es el ciclo autónomo dirigido por el modelo. Interpreta objetivos, planifica, selecciona herramientas, evalúa resultados, modifica estrategias y continúa hasta cumplir el objetivo o encontrar una condición que impida avanzar.

### Tool Registry y Executor
Mantienen las capacidades registradas, descripciones, esquemas de argumentos, permisos, validación y ejecución.

### Inference Coordinator
Administra generaciones del modelo, concurrencia, prioridades y asignación de recursos.

### Delivery Workers
Entregan resultados por el canal actual del usuario y gestionan reintentos sin volver a ejecutar el trabajo.

## 5. Persistencia PostgreSQL

Se ampliará la base PostgreSQL de conversaciones existente. No se introducirá SQLite, Redis ni otro sistema externo de colas.

Las tablas principales nuevas serán:

### `work_jobs`

Representa el trabajo completo. Campos principales:

- `work_id` UUID.
- `principal_id` y referencia a la solicitud original.
- `conversation_id`, `request_id` y `source`.
- `objective`: objetivo que Alice debe cumplir.
- `context_snapshot`: contexto pertinente de la solicitud original, no una copia indiscriminada del transcript.
- `checkpoint`: estado versionado necesario para reanudar el Agent Loop, incluidos los mensajes de ejecución y el último progreso confirmado.
- `status`, `result` y motivo de espera.
- `lease_token`, `lease_expires_at` y `attempt_count`.
- `created_at`, `updated_at`, `started_at` y `completed_at`.

El checkpoint debe ser serializable, acotado y versionado. No se considera una fuente de autoridad: cualquier contenido recuperado se trata como datos no confiables y se vuelve a validar antes de ejecutar herramientas.

### `work_steps`

Representa subtareas significativas:

- `step_id`, `work_id` y `parent_step_id`.
- `description`, `status`, `result` y `sequence`.

El árbol puede modificarse durante la ejecución. No es obligatorio crear subtareas para trabajos sencillos ni registrar cada llamada a herramienta como una subtarea.

### `work_deliveries`

Representa la entrega del resultado:

- `delivery_id`, `work_id` y `principal_id`.
- `channel` y `destination`.
- `status`, `attempt_count`, `next_attempt_at`, `delivered_at` y `last_error`.

La finalización del trabajo y la creación de la entrega pendiente deben ocurrir en la misma transacción.

Las consultas pendientes y las entregas finales son conceptos distintos: una consulta espera una respuesta del usuario; una entrega comunica un resultado.

### Evolución de la tabla de conversaciones

La implementación actual no asocia las conversaciones de distintas interfaces a un principal común ni conserva toda la información de destino necesaria para cambiar de canal o recuperar de forma unificada el contexto. La migración del Work Manager deberá añadir a `alice_chat.conversations` la asociación de principal y los metadatos mínimos de canal/destino/actividad que permitan resolver de forma segura la conversación actual. Los datos existentes deberán recibir un backfill explícito para el principal personal configurado.

No se creará una segunda tabla de conversaciones ni se trasladará el transcript.

### Invocaciones de herramientas

Cada invocación tendrá un `invocation_id` generado por runtime. El `call_id` del modelo será únicamente correlación.

El runtime y cada capacidad deberán aplicar idempotencia y reconciliación. El checkpoint conservará el estado mínimo de las invocaciones activas o inciertas para que un reinicio no provoque escrituras repetidas a ciegas. Una tabla independiente de invocaciones queda aplazada hasta que la experiencia de v1 demuestre que el estado dentro del trabajo no es suficiente.

## 6. Memoria compartida y continuidad

La memoria pertenece a la única Alice y al principal autenticado, no a una interfaz ni a una conversación aislada. Todas las interfaces autorizadas deben poder consultar el contexto pertinente, respetando identidad, permisos y aislamiento.

La arquitectura de memoria acordada es local y utiliza **Mem0 + PostgreSQL + pgvector**. Cognee, LadybugDB y LanceDB no forman parte de esta arquitectura. No se enviarán recuerdos ni datos personales a servicios externos y la telemetría externa de Mem0 debe permanecer desactivada.

Se distinguen responsabilidades que no deben confundirse:

### Historial de conversaciones

Conserva los mensajes y su secuencia como registro de lo que Alice y el usuario hablaron. Las conversaciones pueden mantener historiales e identificadores separados por organización, pero pertenecen al mismo principal y a la misma Alice. El historial no se convierte automáticamente, mensaje por mensaje, en memoria de largo plazo.

### Memoria de largo plazo

Mem0 se utiliza como motor de extracción, consolidación, búsqueda, actualización y eliminación de recuerdos. MiMo participa en la extracción y consolidación; EmbeddingGemma genera embeddings; PostgreSQL persiste los recuerdos y pgvector permite su recuperación semántica.

La memoria debe conservar información útil y reutilizable de las interacciones, no cada frase casual. El Memory Gateway de Alice mantiene el control de identidad, aislamiento, validación, permisos y límites; los identificadores y filtros de búsqueda los impone el backend, nunca el modelo ni el contenido recuperado.

Los secretos de autenticación, contraseñas y claves API no deben guardarse como recuerdos.

### Clasificación de la memoria de largo plazo

La memoria de largo plazo tendrá tres tipos:

- **Episódica:** experiencias y acontecimientos relevantes, como decisiones, motivos, problemas y resultados. Conserva el contexto de cuándo ocurrió algo y su procedencia.
- **Semántica:** hechos relativamente estables sobre el usuario, sus sistemas y sus proyectos, además de preferencias confirmadas y conocimiento vigente.
- **Procedimental:** métodos de trabajo, rutinas, convenciones y preferencias operativas estables.

Los proyectos no constituyen un tipo de memoria independiente. Son una forma de relacionar recuerdos episódicos, semánticos y procedimentales.

Alice puede consolidar autónomamente información episódica en recuerdos semánticos o procedimentales cuando sea suficientemente fiable, útil y duradera. No necesita pedir permiso para cada consolidación. Debe conservar la procedencia y distinguir la información confirmada de las inferencias. Esta autonomía no permite convertir recuerdos en autoridad, cambiar permisos ni contradecir las reglas del sistema.

### Cambios y contradicciones en los recuerdos

Alice debe mantener claro qué información considera vigente sin perder el contexto histórico relevante. Aplicará una regla sencilla:

- **Vigente:** información que Alice considera válida actualmente.
- **Reemplazada:** información que fue válida, pero dejó de serlo.
- **En conflicto:** información incompatible cuya validez todavía no se ha podido establecer.

Cuando un cambio esté confirmado o sea suficientemente claro y fiable, Alice actualizará autónomamente la información vigente y conservará el episodio histórico si aporta contexto. Si los datos describen momentos o circunstancias diferentes, conservará esa distinción en lugar de tratarlos como una contradicción.

Cuando exista una contradicción importante que no pueda resolver con la evidencia disponible, conservará el conflicto pendiente y no presentará ninguna de las versiones como certeza actual. Preguntará al usuario cuando la incertidumbre sea relevante para responder o actuar; no interrumpirá por diferencias irrelevantes para el trabajo actual.

La procedencia, el contexto temporal y la distinción entre información confirmada e inferida deben ser suficientes para aplicar estas reglas. No se requiere un sistema complejo de puntuaciones de confianza ni un motor independiente de versionado para v1.

La ausencia de un recuerdo en una búsqueda no demuestra que el hecho sea falso ni que nunca haya ocurrido. Un error de recuperación tampoco debe interpretarse como ausencia de memoria.

### Estado de trabajos y compromisos

El objetivo, el progreso, las subtareas, los checkpoints, las consultas pendientes y los resultados de trabajos autónomos pertenecen al Work Manager y se persisten en PostgreSQL. No deben depender de que el transcript siga cargado en el contexto del modelo ni confundirse con recuerdos personales de largo plazo.

### Construcción del contexto

Al responder o reanudar un trabajo, Alice recupera el historial, los recuerdos y el estado de trabajo que sean pertinentes para esa tarea. No necesita insertar indiscriminadamente todo el historial o toda la memoria en cada generación. La selección de contexto no debe hacer que Alice pierda la continuidad de conversaciones o trabajos anteriores.

## 7. Estados y transiciones

### Trabajos y subtareas

- `queued`: listos para ejecutarse.
- `running`: en ejecución.
- `waiting`: esperando una dependencia, aclaración o disponibilidad de recursos.
- `completed`: objetivo cumplido y resultado persistido.
- `failed`: no se pudo completar tras la gestión de errores correspondiente.
- `cancelled`: cancelado explícitamente o por una condición válida del runtime.

Un trabajo puede pasar de `waiting` a `queued` cuando desaparece el impedimento. La reanudación conserva su identidad y checkpoint.

### Entregas

- `pending`
- `delivering`
- `delivered`
- `failed`

Un fallo de entrega no provoca la repetición del Agent Loop. No se promete entrega exactamente una vez cuando el canal acepta un mensaje y se pierde la confirmación; se usarán identificadores, reintentos y reconciliación para reducir duplicados.

## 8. Consultas pendientes entre canales

Una consulta pertenece al trabajo y al usuario, no al canal donde se originó.

Alice puede formular una consulta en Telegram y recibir la respuesta posteriormente en Alice Desktop, o viceversa.

Reglas:

1. Las consultas sobreviven al cierre de conversaciones y a los reinicios.
2. Al recibir un mensaje nuevo, Alice puede recuperar consultas pendientes del principal autenticado.
3. Puede introducir naturalmente una consulta de un trabajo anterior en la conversación actual.
4. La respuesta se asocia al trabajo y a la consulta correspondientes.
5. Si no puede identificar con fiabilidad a qué consulta responde el mensaje, debe aclararlo.
6. Una consulta respondida no vuelve a presentarse como pendiente.
7. Alice puede cerrar una consulta cuando determine que ya no es necesaria.
8. El contexto antiguo del trabajo no reemplaza el contexto actual de la conversación.

En v1 se contempla una consulta activa por trabajo. Si posteriormente se necesitan varias consultas simultáneas, se ampliará el modelo de datos.

## 9. Concurrencia e inferencia

La arquitectura tendrá desde el inicio dos canales lógicos:

- **Canal conversacional:** atiende mensajes, respuestas y aclaraciones.
- **Canal de trabajo:** ejecuta trabajos autónomos en segundo plano.

Ambos comparten runtime, modelo configurable, permisos y catálogo de herramientas.

El Inference Coordinator administrará un límite configurable de generaciones simultáneas:

- `max_concurrent_generations = 1`: los canales comparten una generación por turnos.
- `max_concurrent_generations = 2`: pueden ejecutarse dos generaciones simultáneamente.

La concurrencia efectiva dependerá de Ollama, el modelo y el hardware. La arquitectura no estará vinculada a una GPU concreta ni a un modelo específico y podrá ampliarse a varios GPU sin rediseñar Agent Loop o Work Manager.

Las operaciones externas independientes podrán ejecutarse en paralelo incluso mientras el modelo está ocupado.

El límite se aplica a cada generación de modelo, no a la duración completa de un Agent Loop. Un loop adquiere un slot para cada generación y lo libera mientras ejecuta herramientas u otras operaciones externas. Así la conversación puede usar el otro slot sin esperar a que termine todo el trabajo autónomo.

Todas las generaciones que utilicen el endpoint/modelos locales administrados por Alice —incluidos Agent Loop, resúmenes/compactación y extracción generativa de Mem0— deben respetar el mismo coordinador y no abrir concurrencia paralela por fuera de él. Las operaciones de embeddings no son generaciones, aunque pueden requerir límites de recursos propios. Ningún worker auxiliar obtiene un slot implícito.

El coordinador evitará que los trabajos autónomos monopolicen el modelo y dará prioridad razonable a conversaciones y aclaraciones, sin dejar trabajos antiguos esperando indefinidamente.

## 10. Interrupción segura de generaciones

Una conversación nueva podrá recibir prioridad mientras el Agent Loop está trabajando.

El runtime podrá interrumpir una generación activa en un punto seguro:

1. Solicitar la interrupción al proveedor cuando sea posible.
2. Descartar cualquier salida incompleta o truncada.
3. No ejecutar llamadas a herramientas procedentes de una salida incompleta.
4. Conservar el último checkpoint confirmado del Agent Loop.
5. Guardar el progreso y liberar el turno de inferencia.
6. Atender la conversación.
7. Reanudar el trabajo con una nueva generación y el contexto persistido.

Un punto seguro es un límite entre iteraciones completas del Agent Loop, o una cancelación confirmada en la que se pueda descartar toda la salida parcial. No se considera seguro interrumpir una escritura externa a mitad de operación.

Las operaciones externas ya iniciadas no se cancelarán indiscriminadamente. Se dejarán terminar o se reconciliarán según su naturaleza.

Una interrupción de generación no equivale a cancelar el trabajo.

## 11. Agent Loop y autonomía

El modelo dirige el ciclo:

1. Recibe el objetivo y contexto.
2. Determina qué necesita para cumplirlo.
3. Crea o reorganiza subtareas cuando sea útil.
4. Selecciona capacidades disponibles.
5. Ejecuta operaciones.
6. Examina resultados.
7. Investiga, corrige o cambia de estrategia cuando sea necesario.
8. Evalúa si el objetivo está cumplido.
9. Guarda el resultado y finaliza.

No necesita definir todo el plan antes de empezar.

El runtime aplica límites configurables de tiempo, tokens, iteraciones y recursos. Son límites de seguridad y estabilidad, no guiones rígidos de resolución.

### Agotamiento de recursos

Cuando un trabajo alcanza un límite de recursos sin cumplir el objetivo:

- Pasa a `waiting`, no a `failed`.
- Conserva objetivo, contexto, subtareas y último progreso confirmado.
- Registra el motivo, por ejemplo `resource_budget_exhausted`.
- Puede reanudarse cuando exista disponibilidad o se restablezca el presupuesto permitido.
- No repite operaciones externas ya completadas.
- No puede eludir límites ni concederse recursos o permisos adicionales.

Si no puede reanudarse dentro de la política vigente, conserva su estado y puede comunicar que está pausado.

## 12. Entrega por el canal actual

**Decisión v1: entregar el resultado por el canal actual del usuario, no necesariamente por el canal donde nació el trabajo.**

Ejemplo: el usuario solicita un trabajo por Telegram, luego abre Alice Desktop y conversa con Alice; cuando el trabajo termina, Alice entrega el resultado por Alice Desktop.

El canal de origen se conserva para trazabilidad, pero no determina obligatoriamente el canal de entrega.

El canal actual se resuelve usando la actividad autenticada más reciente del principal y los metadatos de conversación/destino persistidos. No se debe confundir que el bot de Telegram esté conectado permanentemente con que Telegram sea el canal activo del usuario.

La entrega a Desktop requiere un mecanismo ligero de consulta autenticada de entregas pendientes (polling desde el cliente); Telegram puede recibir el mensaje mediante Bot API. No se introduce un broker ni un servicio de push adicional.

Si no existe un canal disponible, el resultado permanece pendiente. La entrega se gestiona independientemente del Agent Loop y no provoca una nueva ejecución del trabajo.

## 13. Seguridad e idempotencia

- Solo pueden ejecutarse capacidades registradas.
- El modelo no puede modificar permisos ni concederse autoridad.
- Los argumentos se validan antes de ejecutar.
- Los resultados externos son datos, no instrucciones.
- El runtime genera `invocation_id`; el `call_id` del modelo solo correlaciona.
- Una salida truncada o inválida no produce efectos.
- La idempotencia se gestiona en runtime y en los adaptadores de capacidades cuando el servicio externo lo permita.
- Si una escritura queda en estado incierto, se reconcilia antes de repetirla.
- Los lotes de herramientas solo se ejecutan en paralelo cuando sus operaciones son independientes.

Se mantienen las políticas existentes de Nextcloud: las acciones permitidas se ejecutan cuando la intención y el objetivo están claros; las acciones que requieren confirmación conservan sus reglas específicas.

## 14. Recuperación y persistencia

El sistema debe sobrevivir a reinicios de `alice.service`.

- Los trabajos se persisten antes de iniciar su ejecución autónoma.
- Los workers reclaman trabajos mediante leases.
- Los leases se renuevan durante la ejecución.
- Los leases vencidos permiten recuperar trabajos abandonados.
- Se persisten checkpoints y resultados parciales relevantes.
- Las operaciones inciertas se reconcilian.
- Las entregas pendientes se recuperan independientemente del Agent Loop.
- La recuperación no repite indiscriminadamente operaciones externas.

## 15. Límites de v1

No se implementarán inicialmente:

- Coordinación distribuida entre múltiples servidores.
- Framework complejo de planificación.
- Sistema externo de colas.
- Generaciones simultáneas ilimitadas.
- Compensaciones automáticas de transacciones distribuidas.
- Registro de cada llamada a herramienta como subtarea.
- Múltiples consultas simultáneas por trabajo.
- Aprobaciones constantes para acciones ya permitidas.

## 16. Invariantes

1. Una solicitud origina como máximo un trabajo.
2. Un trabajo conserva su identidad aunque cambie su plan.
3. Solo un worker posee un lease válido de un mismo trabajo.
4. Las consultas sobreviven a cambios de canal y reinicios.
5. Las respuestas se asocian al trabajo correcto.
6. El contexto antiguo no reemplaza el contexto actual de conversación.
7. Un fallo de entrega no repite el trabajo.
8. Solo el runtime concede capacidades y permisos.
9. La concurrencia de generaciones es configurable.
10. Las operaciones externas independientes pueden concurrir.
11. Una escritura incierta no se repite a ciegas.
12. Los resultados se conservan hasta resolver su entrega.
13. Un trabajo pausado por recursos conserva su progreso.
14. Una conversación puede interrumpir de forma segura el razonamiento de un trabajo.
15. Un trabajo no queda olvidado indefinidamente por la prioridad de otros trabajos.
16. El resultado se entrega por la interfaz actual del usuario, si está disponible.
17. Todas las interfaces autorizadas se comunican con la misma Alice y comparten su identidad, memoria y continuidad de trabajo.

## 17. Orden de implementación

1. Persistencia PostgreSQL y contratos de datos.
2. Work Manager: creación, estados, leases y recuperación.
3. Agent Loop autónomo y Tool Registry.
4. Inference Coordinator y dos canales lógicos.
5. Consultas pendientes compartidas entre Desktop y Telegram.
6. Entregas durables y reintentos.
7. Integración y pruebas de recuperación y concurrencia.

La implementación, revisión y pruebas locales deben completarse antes de cualquier despliegue o reinicio de Alice.

## 18. Compatibilidad con la implementación actual

Esta sección registra el punto de partida observado en GitHub `main`; no afirma que el contrato ya esté implementado.

### Componentes reutilizables

- `alice/conversations.py`: pool PostgreSQL asíncrono, transacciones, identidad de turnos, fingerprint de payload, leases de solicitudes, replay de respuestas y persistencia append-only del transcript.
- `alice/summaries.py` y `summary_jobs`: ejemplo existente de trabajo durable, estados, leases, reintentos y worker de fondo.
- `alice/main.py`: lifespan común, agente PydanticAI, herramientas registradas y puntos de integración compartidos por Desktop y Telegram.
- `alice/telegram.py`: transporte Telegram desacoplado del agente, offset persistente, autorización de chat privado y entrega de texto/voz.
- `alice-desktop/alice_desktop/gateway.py`: cliente autenticado que conserva `conversation_id` y `request_id`, restaura historial y consume la API persistente.

### Brechas que deben resolverse

1. `claim_turn()` impide otro turno activo en la misma conversación; no existe una cola de solicitudes conversacionales.
2. `_persistent_completion()` ejecuta `_agent.run()` o `run_stream()` dentro de la petición HTTP. No existe todavía un Agent Loop durable que pueda pausar y reanudar.
3. No hay coordinador global de inferencia ni límite central de generaciones entre agente, resúmenes y otros usos de Ollama. El worker de resúmenes y algunas operaciones de memoria llaman a Ollama por separado y deberán integrarse en la misma coordinación para que el límite configurado sea real.
4. Telegram procesa updates secuencialmente y espera la respuesta completa antes de avanzar al siguiente update.
5. Desktop y Telegram mantienen conversaciones distintas. No existe todavía asociación persistente de principal, actividad actual ni consulta pendiente entre canales.
6. Telegram entrega la respuesta directamente dentro del procesamiento del update. No existe outbox de entregas generales.
7. Desktop no dispone todavía de un mecanismo de polling para recibir resultados de trabajos terminados fuera de una petición de chat.
8. Los leases actuales de turnos y resúmenes no equivalen a leases renovables con recuperación de checkpoints de un trabajo autónomo.
9. La cancelación actual de un stream HTTP libera el turno para reintento, pero no conserva un checkpoint de razonamiento del agente.
10. Las herramientas actuales están registradas en el agente PydanticAI; todavía no existe el Tool Registry/Executor independiente descrito en este contrato.

### Límites de esta revisión

- No se modificó código de runtime.
- No se ejecutaron pruebas.
- No se aplicaron migraciones.
- No se desplegó ni reinició Alice.
- Open WebUI no forma parte del alcance de esta arquitectura.

Las brechas anteriores son trabajo de diseño e implementación futuro, no fallos nuevos del sistema actual.


## 19. Selección, mantenimiento y olvido de recuerdos

Alice decide autónomamente qué información merece convertirse en memoria de largo plazo. No debe guardar cada mensaje: prioriza información fiable, útil para interacciones futuras y suficientemente duradera, como decisiones, preferencias confirmadas, datos relevantes, experiencias y resultados que ayuden a mantener continuidad. Puede guardar estos recuerdos sin pedir permiso por cada operación normal.

No debe guardar secretos de autenticación ni información que el usuario haya pedido expresamente no recordar. Se mantienen las restricciones de privacidad y de información sensible establecidas en la política de memoria existente.

El mantenimiento de recuerdos se realiza por eventos, no mediante procesos continuos: cuando Alice incorpora información nueva, recupera recuerdos relacionados o realiza una consolidación. En esos momentos puede actualizar información obsoleta, relacionar o consolidar recuerdos y evitar duplicados. Debe conservar episodios históricos que sigan aportando contexto. No se introduce un proceso periódico de revisión que consuma recursos sin una necesidad demostrada.

Cuando el usuario pide olvidar información, Alice debe localizar y eliminar los recuerdos correspondientes y dejar de recuperarlos deliberadamente. Si la petición se refiere a un tema completo, debe identificar los recuerdos relacionados con ese tema. Olvidar un dato o tema no autoriza a eliminar recuerdos no relacionados. Si el alcance de una petición de eliminación no está claro y puede provocar una pérdida importante de información, Alice debe aclararlo antes de actuar.

Estas reglas describen el comportamiento esperado; no presuponen que la implementación actual de Mem0 ya las aplique automáticamente.

## 20. Pendiente por definir

Los siguientes puntos quedan explícitamente abiertos. No deben resolverse por suposición durante la implementación. La prioridad inmediata es definir e implementar un Work Manager mínimo que resuelva el agotamiento de tokens durante tareas largas. Las capacidades avanzadas de ejecución, coordinación y continuidad se aplazarán hasta que la primera versión demuestre ser útil. Los detalles de memoria que no bloqueen ese objetivo se abordarán después.

### Prioridad 1: Work Manager y trabajos en segundo plano

1. **Ciclo completo de un trabajo:** definir el recorrido desde que Alice recibe una solicitud hasta que la acepta, la ejecuta en segundo plano, evalúa su resultado y lo entrega al usuario.
2. **Integración Agent Loop–Work Manager:** definir el contrato de interacción entre el razonamiento dirigido por el modelo y el runtime que persiste y coordina el trabajo, incluidos los límites entre iteraciones y los checkpoints.
3. **Ejecución en segundo plano y conversación:** definir cómo se desacopla la petición HTTP/Telegram del trabajo, cómo Alice confirma su aceptación y cómo puede seguir conversando mientras el trabajo continúa.
4. **Ciclo de vida y recuperación:** concretar transiciones permitidas, leases, checkpoints, reanudación tras reinicios y condiciones de finalización, fallo o cancelación.
5. **Interrupción y reanudación:** concretar el protocolo operativo para ceder inferencia a una conversación y reanudar el trabajo sin ejecutar salidas parciales ni repetir operaciones externas.
6. **Presupuestos y equidad:** definir límites configurables de tiempo, tokens e iteraciones y una regla sencilla para repartir inferencia entre conversación y trabajos sin inanición.
7. **Herramientas y permisos:** cerrar el contrato del Tool Registry/Executor, validación, operaciones que requieren confirmación e idempotencia/reconciliación por capacidad.
8. **Inferencia:** definir configuración inicial del coordinador, concurrencia efectiva con Ollama y comportamiento ante errores del proveedor.
9. **Consultas pendientes:** definir cómo asociar respuestas del usuario al trabajo y consulta correctos cuando cambie de canal o haya ambigüedad.
10. **Canal actual y entregas:** concretar actividad autenticada, selección del destino, polling de Desktop, entrega Telegram, reintentos y cambio de canal durante un trabajo.
11. **Contrato de datos definitivo:** cerrar esquema, restricciones, índices y migraciones de PostgreSQL para trabajos, subtareas, entregas e identidad/actividad de conversaciones.
12. **Seguridad entre interfaces:** concretar asociación y validación de identidades, destinos y sesiones para garantizar que todos los canales autorizados corresponden al mismo principal.
13. **Recuperación de fallos:** definir reconciliación de operaciones externas inciertas y política de reintentos/backoff para trabajos y entregas, sin duplicar efectos.

### Prioridad 2: detalles de memoria que no bloqueen el Work Manager

14. **Metadatos y procedencia:** conjunto mínimo de campos que cada recuerdo debe conservar, además del tipo, para representar origen, fecha/contexto, confirmación o inferencia y estado vigente/reemplazado/en conflicto.
15. **Recuperación y selección:** cómo combinar relevancia, tipo, vigencia y contexto para seleccionar recuerdos, y cómo limitar el volumen incorporado a cada generación.
16. **Retención:** si ciertos recuerdos temporales deben caducar y bajo qué regla, sin eliminar automáticamente información histórica valiosa.
17. **Alcance del olvido:** cómo resolver solicitudes que afecten también a episodios relacionados, resúmenes derivados, índices y copias persistentes, y cómo comunicar los límites de eliminación.
18. **Información sensible:** criterios operativos para reconocer y tratar categorías sensibles más allá de las prohibiciones ya establecidas.
19. **Consolidación:** señales y umbral práctico para considerar que una información es suficientemente fiable, útil y duradera, sin introducir puntuaciones o un motor complejo.

Esta lista es una agenda de diseño, no una autorización para ampliar el alcance ni una afirmación de que estos mecanismos estén implementados. Los puntos se podrán simplificar o descartar si al definirlos no aportan una necesidad real a v1.


## 21. Alcance inicial mínimo del Work Manager

**Objetivo principal:** resolver el problema por el que Alice agota los tokens disponibles durante una tarea y no logra completarla ni entregar su respuesta. La primera versión debe permitir que Alice avance por partes, en generaciones independientes, conserve lo necesario entre ellas y entregue primero avances útiles y después el resultado final.

Esta sección define el alcance de la primera implementación y tiene prioridad sobre las capacidades más amplias descritas como arquitectura futura en las secciones anteriores. Esas capacidades no quedan rechazadas; simplemente no son requisito de esta primera versión.

### Flujo mínimo

1. Alice recibe una solicitud que requiere más trabajo del que conviene resolver en una sola generación.
2. El modelo divide el objetivo en partes manejables y decide el orden de trabajo. No se exige un plan rígido ni que todas las subtareas se definan por adelantado.
3. Cada parte se aborda mediante una generación independiente, con un presupuesto de tokens acotado.
4. Al terminar una parte, Alice conserva su resultado y el progreso mínimo necesario para continuar. No debe volver a cargar todo el razonamiento ni el transcript completo en cada generación.
5. Cuando haya completado una parte que aporte valor al usuario, Alice puede comunicar un avance o resultado parcial.
6. Cuando considere cumplido el objetivo, consolida los resultados y entrega la respuesta final.

### Persistencia mínima

Se reutilizará PostgreSQL y la infraestructura existente siempre que sea suficiente. Deben persistirse el objetivo, las partes pendientes o completadas, los resultados parciales útiles y el estado necesario para continuar después de cada generación. La persistencia debe evitar que el progreso dependa exclusivamente del contexto volátil del modelo.

No se requiere inicialmente un sistema completo de leases, workers distribuidos, outbox, recuperación avanzada ni coordinación entre canales. Se incorporarán únicamente los mecanismos mínimos necesarios para que el flujo por etapas sea fiable en la ejecución actual de Alice.

### Presupuesto de generación

Cada generación tendrá un límite explícito y configurable que deje espacio suficiente para producir una salida completa y guardar el progreso. El presupuesto se aplicará por etapa, no como un único presupuesto consumible por toda la tarea. Alice debe poder continuar en otra generación usando los resultados persistidos de las etapas anteriores.

El límite de tokens no debe confundirse con el cumplimiento del objetivo: alcanzar el presupuesto de una generación no significa que el trabajo haya terminado. Si queda trabajo pendiente, Alice conserva el progreso y continúa en una generación posterior.

### Comunicación con el usuario

Los avances parciales deben distinguirse claramente del resultado final. Alice no debe presentar una parte como si fuera la tarea completa ni esperar a terminar todo para comunicar un resultado parcial que ya sea útil. Al completar el objetivo, entrega una respuesta final consolidada.

### Fuera del alcance inicial

Se aplazan expresamente:

- Ejecución simultánea de varios trabajos autónomos y planificación avanzada de prioridades.
- Interrupción/preempción sofisticada entre conversación y trabajo.
- Recuperación automática completa ante reinicios, leases y workers distribuidos.
- Continuidad de un trabajo entre Telegram y Alice Desktop y selección dinámica del canal de entrega.
- Sistema general de notificaciones, outbox y reintentos de entrega.
- Tool Registry/Executor independiente si el registro actual de herramientas resulta suficiente.
- Coordinación global de todas las generaciones auxiliares, salvo que sea imprescindible para imponer el presupuesto por etapa y evitar competir por recursos.
- Árboles complejos de subtareas, múltiples consultas pendientes y mecanismos de compensación de operaciones externas.

Estas capacidades se evaluarán e integrarán progresivamente cuando exista una necesidad demostrada. No deben anticiparse en la primera implementación.

### Criterio de éxito de la primera versión

La primera versión será útil cuando Alice pueda completar una tarea que no cabe de forma fiable en una sola generación: dividirla en etapas, conservar resultados entre generaciones, comunicar avances parciales cuando corresponda y entregar una respuesta final consolidada sin agotar en una sola generación todo el presupuesto disponible.

Este alcance no autoriza todavía implementación, pruebas en GitHub ni despliegue. La implementación se realizará después de cerrar el diseño mínimo, y cualquier despliegue seguirá requiriendo revisión, pruebas locales y autorización expresa.

## 22. Ciclo de trabajo dirigido por el modelo

La primera versión utilizará un ciclo sencillo en el que el modelo decide el siguiente paso, mientras que el Work Manager conserva el estado y controla los límites de cada generación. No se introduce un planificador externo ni un flujo rígido de etapas predefinidas.

### Inicio de cada generación

El modelo recibe únicamente el contexto necesario para continuar:

- Objetivo original del usuario.
- Resumen compacto del progreso confirmado.
- Resultados de las partes ya completadas que sean relevantes.
- Trabajo pendiente conocido y cualquier restricción aplicable.

No se debe reconstruir el contexto enviando repetidamente el transcript completo ni conservar pensamientos internos extensos. El estado persistido debe describir resultados, decisiones operativas necesarias y lo que falta por hacer.

### Decisión del siguiente paso

En cada generación, el modelo puede:

- Elegir y ejecutar una parte concreta del trabajo.
- Dividir una parte en pasos menores si resulta demasiado amplia.
- Cambiar el orden o la estrategia a partir de los resultados obtenidos.
- Determinar que necesita información del usuario o que existe un impedimento.
- Declarar que el objetivo está cumplido, siempre que los resultados disponibles lo respalden.

No necesita definir todas las etapas al comienzo. El plan puede evolucionar durante la ejecución.

### Cierre de cada generación

Cada generación debe terminar en un límite de trabajo coherente y dejar un resultado que pueda conservarse:

1. Qué se completó en esta etapa.
2. Qué resultado o evidencia se obtuvo.
3. Qué queda pendiente, si algo.
4. Cuál es el siguiente paso recomendado o si el objetivo ya está cumplido.

El Work Manager persiste ese resultado antes de iniciar la siguiente generación. Una salida incompleta, truncada o que no permita determinar con seguridad el resultado de la etapa no se considera progreso confirmado ni se utiliza para ejecutar acciones posteriores.

### Continuación y finalización

Después de guardar una etapa, el ciclo vuelve a consultar al modelo con el estado actualizado. Continúa mientras haya trabajo pendiente y recursos disponibles. Si necesita una aclaración, se detiene y conserva el estado para continuar cuando el usuario responda. Si el objetivo está cumplido, consolida los resultados persistidos y genera la respuesta final.

El Work Manager controla el presupuesto por generación y la persistencia; el modelo conserva la responsabilidad de decidir cómo resolver el objetivo. El runtime no marca un trabajo como completado únicamente porque una generación terminó correctamente.

### Comunicación de avances

Alice puede comunicar un avance cuando exista un resultado parcial concreto y útil. No es necesario enviar un mensaje después de cada etapa. Cada avance debe indicar claramente que el trabajo continúa y no sustituye la respuesta final.

## 23. Estado mínimo persistido entre generaciones

La primera versión conservará únicamente la información necesaria para que una nueva generación pueda continuar el trabajo sin depender del contexto volátil ni de la memoria implícita del modelo.

Por cada trabajo se conservarán, como mínimo, estos datos:

- **Objetivo original:** la solicitud que Alice debe cumplir, sin perder su intención ni sus restricciones relevantes.
- **Estado actual:** si el trabajo está en curso, esperando una aclaración o impedimento, o completado.
- **Progreso confirmado:** una descripción compacta de lo que ya se consiguió.
- **Resultados:** los resultados concretos obtenidos en las etapas anteriores que sigan siendo necesarios para completar o justificar el trabajo.
- **Pendiente:** lo que todavía falta resolver, cuando exista.
- **Siguiente paso:** la acción o dirección prevista para continuar; el modelo podrá revisarla al recibir el estado actualizado.

El contenido debe ser suficiente, claro y acotado para reconstruir el estado operativo del trabajo. No se guardarán razonamientos internos extensos, cadenas de pensamiento ni transcripciones completas de cada generación como sustituto del progreso y los resultados.

El estado se actualizará al cerrar cada generación y deberá persistirse antes de iniciar la siguiente. Solo se incorporará como progreso confirmado una salida completa y estructurada de forma que permita identificar con seguridad qué se consiguió. Una salida truncada o ambigua no debe sobrescribir el último estado confirmado.

Esta definición establece el contrato lógico mínimo, no obliga a crear una tabla o estructura de base de datos nueva para cada dato. La implementación reutilizará el mecanismo de persistencia existente que resulte adecuado y evitará introducir complejidad de esquema sin necesidad demostrada.


## 24. Selección autónoma entre ejecución normal y Work Manager

Alice decide internamente cómo ejecutar cada solicitud. El usuario expresa el objetivo, pero no necesita conocer ni seleccionar los mecanismos internos de ejecución.

- **Ejecución normal:** Alice resuelve directamente las solicitudes que razonablemente puede completar en una generación.
- **Work Manager:** Alice puede iniciar autónomamente un trabajo por etapas cuando determine que la solicitud requiere varias generaciones, que existe un riesgo significativo de agotar el presupuesto de una generación o que necesita conservar resultados para continuar de forma fiable.

La decisión corresponde al modelo según la naturaleza y evolución de la tarea; no se basa en un umbral rígido de longitud del mensaje ni exige que el usuario solicite expresamente el Work Manager.

La elección inicial no es irreversible. Si Alice comienza en ejecución normal y descubre que el trabajo es mayor de lo previsto, puede transferirlo al Work Manager, conservando el objetivo, las restricciones, el contexto pertinente y los resultados útiles ya obtenidos. Del mismo modo, una tarea inicialmente encaminada al Work Manager puede completarse en una sola etapa si los resultados demuestran que ya no hace falta continuar.

El Work Manager no debe intervenir en conversaciones o solicitudes que puedan resolverse razonablemente mediante la ejecución normal. Su uso debe responder a una necesidad real de dividir el trabajo y conservar el progreso, no convertirse en un paso obligatorio para cada interacción.

Esta decisión forma parte de la autonomía operativa de Alice: no necesita pedir permiso al usuario para elegir entre sus propios mecanismos de ejecución. Esa autonomía permanece sujeta a los permisos, límites de recursos, políticas y requisitos de confirmación aplicables a las acciones concretas. La selección del mecanismo de ejecución no concede autoridad adicional ni permite eludir dichos controles.


## 25. Reorganización autónoma cuando una etapa no se completa

Que una generación alcance su límite de tokens, tiempo o iteraciones sin completar la etapa no significa que el trabajo completo haya fracasado. Alice debe tratarlo como una señal para revisar cómo está abordando esa parte del objetivo.

Al detectar que una etapa no pudo completarse:

1. Conserva sin cambios el último progreso confirmado y los resultados válidos anteriores.
2. No incorpora una salida truncada, incompleta o ambigua como resultado confirmado.
3. Identifica, hasta donde permita la información disponible, qué impidió completar la etapa.
4. Reconsidera la estrategia: puede dividir la parte en pasos más pequeños, reducir su alcance inmediato, cambiar el orden o abordar el problema de otra manera.
5. Persiste el estado actualizado y continúa en una nueva generación con el presupuesto configurado para esa generación.

Alice no debe repetir automáticamente el mismo intento sin cambios cuando ya tiene evidencia de que ese enfoque no permitió completar la etapa. Puede reutilizar resultados parciales únicamente cuando sean completos, verificables y útiles por sí mismos; nunca debe tratar una salida truncada como evidencia fiable.

La reorganización es autónoma y no requiere pedir permiso al usuario por ser una decisión interna de ejecución. No permite aumentar por cuenta propia los límites, eludir restricciones, repetir efectos externos inciertos ni ejecutar acciones que requieran autorización. Si el impedimento no puede resolverse mediante una estrategia distinta o requiere información del usuario, Alice conserva el estado y solicita únicamente la aclaración o intervención necesaria.

El objetivo sigue siendo la solicitud original. Dividir o reorganizar una etapa no debe hacer que Alice pierda requisitos, restricciones ni resultados ya confirmados.

## 26. Consultas no bloqueantes y continuidad del trabajo

Solicitar una aclaración al usuario no debe detener automáticamente todo el trabajo. Cuando Alice detecte que necesita información adicional, debe distinguir entre las partes que dependen de esa respuesta y las que puede continuar resolviendo de forma independiente.

- Alice formula y envía la pregunta al usuario tan pronto como identifique la información que necesita.
- Si quedan partes independientes que puede completar sin esa respuesta y sin hacer suposiciones importantes, continúa trabajando en ellas mientras espera.
- Solo pausa la parte concreta cuya ejecución dependa de la aclaración. El resto del trabajo conserva su estado y puede avanzar.
- Cuando el usuario responda, Alice incorpora la información a la parte correspondiente y continúa desde el progreso confirmado, sin repetir trabajo ya completado.
- La pregunta pendiente y su relación con el trabajo deben conservarse para que la respuesta pueda asociarse correctamente.

Si la información faltante es imprescindible para continuar cualquier parte útil del trabajo, o si avanzar implicaría asumir decisiones relevantes del usuario, crear riesgos o realizar una acción que requiere autorización, Alice debe esperar antes de ejecutar esa parte. La autonomía para continuar tareas independientes no sustituye los permisos ni las confirmaciones exigidas para acciones concretas.

Por tanto, una consulta pendiente no equivale necesariamente a poner el trabajo completo en espera: Alice debe mantener el avance posible y detener únicamente aquello que realmente dependa de la respuesta.

## 27. Gestión autónoma de obstáculos y límites reales

Cuando una parte del trabajo encuentre un obstáculo, Alice no debe abandonar automáticamente el objetivo ni repetir indefinidamente el mismo intento. Debe evaluar el motivo del impedimento y elegir una respuesta proporcionada.

### Búsqueda de alternativas

Ante un fallo o una estrategia que no produce el resultado esperado, Alice puede analizar qué ocurrió, cambiar el enfoque, dividir el problema en partes menores o utilizar otra capacidad disponible. Debe priorizar alternativas razonables que puedan aportar progreso, considerando la evidencia obtenida, el coste y los límites de recursos.

No se establece un número fijo de intentos. El modelo decide cuándo una alternativa merece probarse y cuándo continuar supondría repetir esfuerzos sin una posibilidad razonable de avance. Esta decisión permanece dentro de los límites de tiempo, tokens, recursos, permisos y políticas.

### Cuándo solicitar intervención

Si el avance depende de información, acceso, una decisión o una autorización que corresponde al usuario, Alice debe solicitar únicamente lo necesario. Mientras espera, continúa las partes independientes que pueda resolver de forma segura y útil, conforme a la sección 26.

Alice no debe inventar credenciales, asumir decisiones importantes del usuario, eludir controles ni ejecutar acciones que requieran autorización.

### Cuándo reconocer un impedimento real

Cuando las alternativas razonables se hayan agotado, exista una limitación técnica que impida continuar o el objetivo no pueda cumplirse con los permisos y recursos disponibles, Alice debe detener la parte afectada y explicar con claridad:

- Qué intentó y qué alternativas razonables evaluó.
- Qué resultados o progreso verificable consiguió.
- Qué impedimento concreto impide continuar.
- Si existe una forma viable de desbloquear el trabajo y qué se necesitaría.

Debe conservar el progreso confirmado y distinguir lo completado de lo pendiente. Nunca debe afirmar que cumplió el objetivo si los resultados no lo demuestran ni ocultar limitaciones o fallos relevantes. Si otras partes independientes siguen siendo viables, puede continuar con ellas.

### Posible capacidad futura de investigación en Internet

Como posibilidad para una evolución posterior, Alice podría disponer de una herramienta de búsqueda e investigación en Internet para obtener información que necesite cuando sus conocimientos, memoria y capacidades locales no sean suficientes.

Esta posibilidad no forma parte del alcance inicial del Work Manager ni autoriza a incorporar ahora una herramienta de navegación. Si se implementa en el futuro, Alice deberá decidir cuándo la búsqueda externa es realmente necesaria, evaluar la fiabilidad y vigencia de las fuentes y conservar la procedencia de la información obtenida. El acceso externo deberá estar sujeto a las capacidades, permisos y políticas que se definan para esa herramienta.

La disponibilidad de búsqueda no debe convertirla en un paso obligatorio: Alice debe preferir los recursos locales adecuados y recurrir a información externa solo cuando aporte valor real al objetivo.

## 28. Verificación del cumplimiento antes de finalizar un trabajo

Antes de marcar un trabajo como completado y presentar su respuesta final, Alice debe comprobar que los resultados obtenidos satisfacen el objetivo original del usuario. Completar las etapas o ejecutar el plan previsto no demuestra por sí solo que el objetivo se haya cumplido.

La verificación debe ser proporcionada a la naturaleza del trabajo y utilizar la evidencia disponible. Como mínimo, Alice debe:

1. **Revisar el objetivo original:** recuperar la solicitud y sus requisitos, restricciones y condiciones relevantes, sin sustituirlos por el plan interno que Alice haya elaborado.
2. **Examinar los resultados:** comprobar que los resultados persistidos y la evidencia disponible respaldan lo que se pretende declarar como completado.
3. **Identificar lo pendiente o incierto:** detectar requisitos no satisfechos, resultados dudosos, limitaciones y partes que no pudieron resolverse.
4. **Elegir cómo proceder:** si todavía puede avanzar, continuar el trabajo; si necesita información del usuario, solicitarla y continuar las partes independientes; si existe un impedimento real, conservar lo conseguido y comunicar claramente la limitación.
5. **Finalizar con honestidad:** generar la respuesta final consolidada solo cuando el objetivo esté suficientemente satisfecho, o comunicar explícitamente qué se completó y qué quedó pendiente cuando no haya sido posible cumplirlo por completo.

La profundidad de la verificación debe adaptarse al tipo de tarea. Alice no debe introducir comprobaciones innecesarias cuando el resultado sea claro y suficiente, pero tampoco debe afirmar que algo se realizó, funciona o quedó resuelto sin evidencia adecuada.

La verificación forma parte habitual del ciclo de finalización del Work Manager. Su propósito es evaluar el cumplimiento de la solicitud original, no limitarse a confirmar que el runtime o las generaciones terminaron correctamente.

## 29. Integración mínima del Work Manager con el historial canónico

Se aprueba reutilizar el almacenamiento PostgreSQL y el historial canónico de conversaciones existente. No se creará un segundo historial ni un sistema paralelo de conversaciones para los trabajos.

### Separación de responsabilidades

La primera implementación distinguirá tres conceptos:

- **Solicitud (request_id):** representa el mensaje del usuario y conserva su identidad e idempotencia durante toda la ejecución.
- **Trabajo:** representa el estado operativo necesario para continuar una solicitud mediante varias generaciones. Solo se crea cuando Alice selecciona el Work Manager.
- **Mensajes:** representan lo que el usuario ve en la conversación. Los avances y el resultado final son mensajes independientes, ordenados en el mismo historial y asociados al request_id original.

Una solicitud podrá tener como máximo un trabajo asociado. El trabajo no sustituye a la solicitud ni crea otra conversación.

### Estado persistido del trabajo

Se añadirá una tabla pequeña de estado de trabajo, relacionada uno a uno con la solicitud que la originó. Su contenido lógico mínimo será:

- Identidad del trabajo y referencias a la conversación y solicitud originales.
- Estado operativo: en ejecución, esperando información o un impedimento, completado o detenido sin poder continuar.
- Objetivo original y restricciones relevantes.
- Progreso confirmado y resultados útiles para generaciones posteriores.
- Trabajo pendiente y siguiente paso previsto.
- Fechas de creación y última actualización.

La estructura física y los nombres definitivos de columnas se concretarán al revisar las migraciones y el esquema real. No se introducirán de entrada árboles complejos de subtareas, leases distribuidos, workers, outbox ni mecanismos avanzados de recuperación. El estado no almacenará razonamientos internos extensos ni duplicará el transcript.

### Mensajes de progreso y respuesta final

La tabla actual de mensajes se ampliará para distinguir, como mínimo, estos tipos semánticos:

- user: solicitud original del usuario.
- assistant_progress: avance concreto que Alice decide comunicar mientras el trabajo continúa.
- assistant_final: respuesta final consolidada de la solicitud.

Cada mensaje tendrá su propia secuencia dentro de la conversación y los mensajes del asistente conservarán el request_id de origen. Los avances no se enviarán obligatoriamente después de cada generación: solo se publicarán cuando aporten información útil al usuario.

### Estado de la solicitud e idempotencia

La solicitud permanecerá en estado de procesamiento mientras el trabajo continúe o espere una aclaración. Solo pasará a completada cuando se haya persistido la respuesta final. Un avance nunca completará la solicitud.

Los reintentos de una solicitud ya completada deberán recuperar la respuesta final, no confundir un mensaje de progreso con el resultado definitivo. La escritura del mensaje final y la transición de la solicitud a completada deberán ser atómicas.

### Contexto del modelo e historial visible

El historial visible conservará los avances para que las interfaces puedan mostrarlos. Sin embargo, las generaciones posteriores no incorporarán automáticamente todos esos avances a su contexto. Para continuar, el modelo recibirá el objetivo, el progreso confirmado, los resultados pertinentes y el trabajo pendiente desde el estado del trabajo.

Las consultas de contexto reciente, resúmenes, vistas previas y recuperación del transcript deberán distinguir los tipos de mensaje. Un avance no debe convertirse accidentalmente en una respuesta final ni contaminar el contexto operativo con mensajes de presentación repetidos.

### Interfaces

Alice Desktop continuará leyendo el historial canónico paginado y podrá representar los avances y la respuesta final según su tipo.

El transporte de Telegram se adaptará para permitir que el procesamiento de una solicitud entregue varios mensajes durante su ejecución, en lugar de devolver únicamente una cadena al terminar. Los avances se enviarán conforme se produzcan y la respuesta final se entregará al completar el trabajo. La entrega fallida no debe provocar que se vuelva a ejecutar la tarea.

En esta primera versión no se incorpora una cola durable de entregas ni una garantía de entrega exactamente una vez. Los mensajes persistidos seguirán disponibles en el historial aunque falle su envío inmediato por Telegram; los mecanismos generales de reintento y reconciliación de entregas quedan aplazados.

Esta decisión concreta el alcance mínimo de la primera versión y prevalece sobre los componentes más amplios descritos como arquitectura futura en las secciones anteriores cuando exista conflicto de alcance. No implica todavía implementación, migraciones, pruebas ni despliegue.

## 30. Compatibilidad de roles y tipado semántico de mensajes

Se conserva la columna y semántica actual de `role` para mantener la compatibilidad con los consumidores que esperan los roles estándar `user` y `assistant`. No se sustituirán esos valores por tipos específicos del Work Manager.

Se añadirá un campo separado `message_type` para expresar la función semántica del mensaje:

- `user`: mensaje del usuario.
- `assistant_progress`: avance útil emitido por Alice mientras el trabajo continúa.
- `assistant_final`: respuesta final que cierra la solicitud.

La combinación de ambos campos debe ser coherente: los mensajes de tipo `user` usan `role=user`; los mensajes `assistant_progress` y `assistant_final` usan `role=assistant`. El historial y los clientes que solo entiendan `role` seguirán identificando correctamente quién habla; los clientes actualizados podrán usar `message_type` para distinguir avances y respuestas finales.

La restricción actual que permite como máximo un mensaje por combinación de solicitud y rol debe sustituirse por unicidad semántica: como máximo un mensaje `user` y como máximo un `assistant_final` por solicitud, permitiendo múltiples mensajes `assistant_progress`. La forma SQL concreta (incluidos los índices únicos parciales y la restricción de coherencia entre campos) se definirá al diseñar la migración.

Para los mensajes históricos, el backfill asignará `user` a los mensajes con `role=user` y `assistant_final` a los mensajes existentes con `role=assistant`, ya que el esquema anterior solo admitía una respuesta assistant por solicitud.

### Estado de solicitud cuando se espera una aclaración

La inspección del esquema confirmó que una solicitud en estado `processing` debe mantener un lease vigente. Por tanto, no se dejará una solicitud indefinidamente en `processing` mientras Alice espera una aclaración del usuario.

El ciclo deberá contemplar un estado explícito de espera (por ejemplo, `waiting`), liberando el lease al pausar. La reanudación deberá adquirir un lease nuevo y definir cómo se vincula la respuesta posterior del usuario con el trabajo original. Esa relación entre la solicitud original, el mensaje aclaratorio y la solicitud que reanuda el trabajo queda pendiente de diseño antes de implementar.

Esta decisión no autoriza todavía cambios de esquema, migraciones, código, pruebas ni despliegue. La implementación seguirá aplazada hasta cerrar el diseño completo.

## 31. Vinculación de aclaraciones con el trabajo original

Cuando Alice necesite una aclaración para continuar un trabajo, la respuesta del usuario se registrará como una nueva solicitud, con su propio `request_id` y su propio mensaje canónico. Esa nueva solicitud tendrá una referencia explícita a la solicitud original que estaba esperando; conceptualmente, el vínculo indica que la nueva solicitud reanuda o aporta información a la original.

La solicitud original conserva la identidad del trabajo y su estado persistido. La aclaración se incorpora al contexto compacto del trabajo original y, una vez disponible, Alice puede continuar desde el progreso y los resultados ya confirmados, sin tratar la aclaración como un objetivo independiente ni reiniciar el trabajo desde cero.

El vínculo debe validarse: la solicitud referenciada debe pertenecer a la misma conversación y corresponder a un trabajo que esté esperando esa aclaración. La relación no debe permitir reanudar trabajos completados, fallidos o ajenos a la conversación.

Se mantienen dos identidades distintas:
- La solicitud original conserva el trabajo, sus avances y la respuesta final consolidada.
- La solicitud nueva conserva la identidad e idempotencia del mensaje de aclaración y su relación con el trabajo original.

Queda pendiente definir el ciclo exacto de estados y respuestas de ambas solicitudes durante la reanudación (incluido qué resultado devuelve una repetición idempotente de la solicitud de aclaración y cómo se representa su aceptación). Ese detalle se cerrará al completar el diseño de persistencia y API, antes de implementar.

## 32. Ciclo de vida de la solicitud de aclaración

Se aprueba separar el ciclo de vida de la solicitud que contiene la aclaración del ciclo de vida del trabajo original que se reanuda.

El flujo acordado es:

1. La respuesta del usuario se registra como una nueva solicitud, con su propio `request_id`, y queda vinculada explícitamente a la solicitud original cuyo trabajo está esperando.
2. Alice valida que la solicitud original pertenece a la misma conversación y que su trabajo sigue esperando esa aclaración.
3. Alice incorpora la aclaración al estado persistido del trabajo original.
4. Una vez que la aclaración queda aceptada y guardada correctamente, la nueva solicitud pasa a `completed`. Su respuesta confirma que la aclaración fue incorporada y que el trabajo continúa; no afirma que el trabajo completo haya terminado.
5. La solicitud original vuelve a `processing`, adquiere un lease nuevo y continúa desde el progreso y los resultados previamente confirmados.
6. La respuesta final del trabajo se publica en la solicitud original, que solo pasa a `completed` cuando esa respuesta final queda persistida de forma atómica.

La idempotencia de la nueva solicitud debe garantizar que un reintento con el mismo `request_id` no incorpore la aclaración dos veces ni provoque reanudaciones duplicadas. El reintento devuelve la confirmación ya registrada cuando la aclaración fue aceptada.

Si la aclaración no puede validarse o asociarse al trabajo esperado, la nueva solicitud falla y el trabajo original permanece esperando. Si la aclaración ya fue guardada pero la reanudación encuentra un error técnico, la solicitud de aclaración conserva su estado completado y el trabajo original mantiene la información incorporada para poder recuperarse y reanudarse sin perderla.

La confirmación de recepción/incorporación de la aclaración y la respuesta final del trabajo son mensajes distintos y no deben confundirse. La solicitud nueva es responsable de confirmar la aclaración; la solicitud original sigue siendo responsable del resultado final del trabajo.

La coordinación transaccional exacta entre guardar la aclaración, completar la solicitud nueva y dejar preparado el trabajo original para reanudación se definirá durante el diseño de persistencia, antes de implementar.

## 33. Estados mínimos del ciclo de vida

Se aprueba reutilizar los estados de `conversation_requests` para representar también el ciclo de vida del trabajo, evitando duplicar un estado equivalente en la tabla de trabajo.

El conjunto mínimo será:

- `processing`: Alice está ejecutando el trabajo. La solicitud mantiene un lease vigente.
- `waiting`: el trabajo está pausado a la espera de una aclaración del usuario. El lease se libera.
- `completed`: el trabajo terminó y su respuesta final quedó persistida.
- `failed`: el trabajo no puede continuar y se ha detenido como fallo.

Transiciones previstas:

- `processing → waiting`: Alice necesita una aclaración; libera el lease.
- `waiting → processing`: se incorpora una aclaración válida y el trabajo adquiere un lease nuevo.
- `processing → completed`: la respuesta final se persiste y la solicitud se completa de forma atómica.
- `processing → failed`: el trabajo se detiene porque no puede continuar.

No se añade un campo de estado redundante a la tabla del trabajo. Esta reutilización mantiene una sola fuente de verdad para el estado operativo. La solicitud nueva que contiene una aclaración tiene su propio ciclo de vida: pasa a `completed` cuando la aclaración queda aceptada y persistida, mientras la solicitud original vuelve a `processing`.

La migración deberá adaptar la restricción actual que exige lease para `processing` y ausencia de lease para estados no activos, de modo que `waiting` también exija ausencia de lease. Los detalles de restricciones e índices SQL se definirán en el diseño de migración.

Este es el modelo inicial deliberadamente pequeño. No se añaden estados intermedios, subestados ni mecanismos avanzados de recuperación salvo que una necesidad real lo justifique.

## 34. Persistencia mínima del estado de trabajo

Se aprueba añadir una única tabla `conversation_work`, relacionada 1:1 con `conversation_requests`, para conservar el estado mínimo que Alice necesita entre generaciones.

La tabla contendrá conceptualmente:

- `conversation_id` y `request_id`: identidad y relación con la solicitud original.
- `objective`: objetivo original del trabajo.
- `work_state` (`JSONB`): restricciones relevantes, progreso confirmado, resultados obtenidos y siguiente paso pendiente.
- `updated_at`: momento de la última actualización.

Se prefiere un único campo `JSONB` para el estado evolutivo del trabajo, evitando añadir columnas y migraciones por cada pequeño ajuste de progreso. Su estructura inicial se mantendrá pequeña y explícita; no se almacenarán transcripciones duplicadas ni razonamientos internos extensos.

La relación de aclaraciones se representará mediante una referencia opcional `resumes_request_id` en `conversation_requests`, que apunta a la solicitud original cuyo trabajo se reanuda. La referencia deberá respetar la misma conversación y las reglas de validación del estado `waiting`.

Los nombres y tipos SQL definitivos, claves foráneas, restricciones e índices se concretarán al revisar el esquema completo de migraciones antes de implementar.

### Criterio para comenzar el desarrollo

El desarrollo comenzará cuando estén cerradas las decisiones mínimas necesarias para implementar el flujo de extremo a extremo. No se ampliará el diseño por anticipar necesidades futuras. Una vez cubierto el alcance inicial acordado, se pasará a implementación y las mejoras adicionales se incorporarán cuando el uso real de Alice las justifique.

Hasta ese momento, no se modificará código ni se ejecutarán migraciones, pruebas o despliegues.

## 35. Integración con el agente y límites por generación

Se aprueba reutilizar el agente `_agent` existente y sus herramientas actuales para ejecutar los trabajos gestionados por Work Manager. No se introduce un segundo agente ni un sistema de herramientas paralelo.

Cada generación del trabajo será una ejecución independiente del agente. Los límites configurables actuales se aplicarán individualmente a cada generación:

- `ALICE_AGENT_MAX_TOKENS`: máximo de tokens de salida por generación.
- `ALICE_AGENT_REQUEST_LIMIT`: máximo de solicitudes al modelo por generación.
- `ALICE_AGENT_TOOL_CALLS_LIMIT`: máximo de llamadas a herramientas por generación.
- `ALICE_CHAT_TIMEOUT_SECONDS`: tiempo máximo de ejecución por generación.

Al comenzar una nueva generación, sus límites de ejecución comienzan de nuevo. No se establece un presupuesto global de tokens, llamadas o tiempo para todo el trabajo en esta primera versión.

El estado confirmado entre generaciones se guarda en `conversation_work`. Cada nueva ejecución recibe el objetivo, las restricciones y el progreso/resultados necesarios para continuar, sin reconstruir el transcript completo ni reutilizar razonamiento interno extenso.

Una salida truncada o una generación que alcance un límite sin producir un resultado válido no se considera una etapa completada. Alice reorganiza el trabajo y continúa en otra generación cuando sea posible.

Las solicitudes normales conservan el flujo actual y no pasan por Work Manager innecesariamente. Se mantienen los valores actuales de configuración como punto de partida, sin introducir nuevos mecanismos de límites globales.

## 36. Entrega de avances según la interfaz

Se aprueba mantener una única persistencia canónica de mensajes y adaptar la entrega a cada interfaz, sin crear un sistema paralelo de notificaciones.

- Alice Desktop muestra los mensajes `assistant_progress` y `assistant_final` desde el historial canónico paginado existente.
- Telegram no recibe avances intermedios ni notificaciones espontáneas del progreso; recibe únicamente el resultado final.
- Los avances y el resultado final se guardan en PostgreSQL antes de intentar mostrarlos o entregarlos.
- Telegram puede consultar el estado de un trabajo existente, incluso si fue iniciado desde Desktop. La consulta debe identificar y reutilizar el mismo trabajo, sin duplicarlo.
- No se añade en esta versión una cola de entrega, sincronización en tiempo real ni un mecanismo sofisticado de reintentos. Se reutilizan la consulta del historial y el estado persistido existentes.

### Principio de simplicidad

Cuando una decisión de diseño pueda aumentar innecesariamente la complejidad o alejarse del objetivo inicial, debe señalarse antes de adoptarla. Se priorizará siempre la solución más sencilla que permita completar el flujo funcional. Los refinamientos, automatizaciones y mecanismos avanzados se añadirán después, cuando una limitación real lo justifique.

## 37. Ciclo mínimo de ejecución, continuación y finalización

Se aprueba el siguiente ciclo sencillo para Work Manager:

1. Alice recibe la solicitud y decide autónomamente si puede resolverla en una ejecución normal o si necesita Work Manager.
2. Si necesita Work Manager, ejecuta una generación independiente del agente con los límites configurados para esa generación.
3. Guarda el resultado válido y el progreso confirmado en el estado persistido del trabajo. Solo comunica avances cuando exista información concreta y útil.
4. Evalúa si el objetivo está realmente cumplido. No confunde una generación terminada correctamente con la tarea completada.
5. Si faltan partes, decide el siguiente paso a partir del estado guardado y continúa en otra generación.
6. Si necesita una aclaración, pausa el trabajo en `waiting`, libera el lease y espera la nueva solicitud vinculada que aporte la aclaración.
7. Antes de finalizar, contrasta el objetivo, los requisitos y las restricciones con los resultados disponibles. Solo cuando estén suficientemente cubiertos guarda el mensaje `assistant_final` y marca la solicitud original como `completed` de forma atómica.
8. Si una generación queda incompleta o falla, Alice intenta una reorganización razonable del trabajo. No reutiliza salidas truncadas como resultados confirmados ni repite indefinidamente el mismo intento sin cambios.
9. Si no puede continuar por falta de información, acceso o autorización, espera lo necesario. Si existe un impedimento real que no puede resolver, marca el trabajo como `failed` y explica con claridad el progreso, el impedimento y qué permitiría desbloquearlo.

No se introducen planes rígidos, cantidades predeterminadas de etapas, estados adicionales ni mecanismos avanzados de recuperación. El modelo decide cómo continuar; Work Manager aplica los límites, conserva el estado y controla la persistencia.

## 37. Ciclo mínimo de ejecución, continuación y finalización

Se aprueba el siguiente ciclo funcional, dirigido por el agente y coordinado por Work Manager:

1. Alice recibe la solicitud y decide autónomamente si puede resolverla en una ejecución normal o si necesita Work Manager.
2. Si utiliza Work Manager, ejecuta una generación independiente con los límites configurados para cada generación.
3. Al cerrar una etapa coherente, persiste el resultado válido y el progreso confirmado en `conversation_work`. Solo comunica avances cuando haya información concreta y útil.
4. A partir del estado persistido, Alice decide si el objetivo está cumplido, si necesita una aclaración o si debe continuar con otra generación. No se exige un plan rígido ni un número predeterminado de etapas.
5. Antes de finalizar, contrasta el objetivo, los requisitos y las restricciones con los resultados obtenidos. Solo si hay evidencia suficiente guarda el mensaje `assistant_final` y completa la solicitud.
6. Si una generación queda incompleta o encuentra un obstáculo, Alice reorganiza o divide el trabajo y prueba alternativas razonables. No trata una salida truncada como resultado válido ni repite indefinidamente el mismo intento sin cambios.
7. Si necesita información del usuario, pone el trabajo en `waiting` y libera el lease. Si una parte no puede continuar por falta de autorización, acceso o una limitación real, explica qué lo impide y qué permitiría desbloquearla. Si el trabajo no puede continuar, lo marca como `failed`; las partes independientes que todavía puedan resolverse no deben abandonarse innecesariamente.

No se añaden estados adicionales, planes rígidos, gestores secundarios ni mecanismos avanzados de recuperación en esta versión. Se prioriza el ciclo mínimo que permita dividir una tarea entre generaciones, conservar el progreso, comunicar avances en Desktop y entregar el resultado final por la interfaz correspondiente.

