# Alice — Contrato técnico v1 (histórico)

> **AVISO — DISEÑO HISTÓRICO:** Este contrato describe el Work Manager v1 anterior. Se ha decidido reemplazarlo desde cero; no debe usarse como especificación del nuevo sistema ni como guía para reparar la arquitectura antigua. La especificación vigente es [Reconstrucción del sistema de trabajo](work-system-rebuild.md). Alice normal permanece independiente y `WORK_ENABLED = False` durante el diseño y la construcción del reemplazo.

## Work Manager y Agent Runtime

**Estado:** contrato en implementación incremental; la separación inicial entre conversación y ejecución en segundo plano está incorporada en el código y pendiente de verificación local.  
**Alcance:** Alice Core, Alice Desktop y Telegram. Open WebUI queda fuera de este trabajo.

Este documento es el contrato de referencia para la futura implementación. Las secciones 1–5 describen principios generales y contexto existente de Alice. Las secciones 21–41 contienen las decisiones específicas del Work Manager v1 y prevalecen ante cualquier diferencia de interpretación.

## 1. Principios generales de Alice

Alice es una única identidad persistente. Alice Desktop y Telegram son interfaces para comunicarse con la misma Alice; no son agentes ni identidades independientes.

La memoria de largo plazo es compartida entre las interfaces autorizadas y se rige por las reglas de identidad, privacidad y aislamiento de Alice. Los historiales pueden conservar conversaciones separadas por razones de organización y transporte.

**Alcance concreto de Work Manager v1:** el trabajo conserva su identidad y estado aunque se consulte desde otra interfaz. Telegram podrá consultar un trabajo iniciado en Desktop sin crear otro trabajo y recibirá únicamente su resultado final. Esto no implica implementar ahora una recuperación universal de conversaciones, consultas pendientes entre todos los canales ni un sistema general de continuidad cross-channel.

El Work Manager reutiliza el agente, las herramientas, los permisos y las políticas de seguridad existentes. El modelo no puede concederse autoridad, cambiar permisos ni ejecutar capacidades que el runtime no haya autorizado.

## 2. Principio de diseño

La primera versión debe resolver un problema concreto: permitir que Alice complete tareas que exceden el presupuesto de una sola generación, dividiéndolas en generaciones independientes y conservando entre ellas el estado mínimo necesario.

Se prioriza la solución más sencilla que complete ese flujo con la infraestructura existente. No se incorporan componentes, estados, tablas ni mecanismos avanzados por anticipación. Se añaden únicamente cuando una limitación real lo justifique.

Este documento describe decisiones de diseño; no afirma que estén implementadas. No autoriza por sí solo cambios de código, migraciones, pruebas ni despliegues.

## 3. Memoria compartida y continuidad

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

El objetivo, las restricciones, el progreso confirmado, los resultados y el siguiente paso de un trabajo pertenecen al Work Manager y se persisten en `conversation_work`, vinculados a la solicitud original. No deben depender de que el transcript siga cargado en el contexto del modelo ni confundirse con recuerdos personales de largo plazo.

### Construcción del contexto

Al responder o reanudar un trabajo, Alice recupera el historial, los recuerdos y el estado de trabajo que sean pertinentes para esa tarea. No necesita insertar indiscriminadamente todo el historial o toda la memoria en cada generación. La selección de contexto no debe hacer que Alice pierda la continuidad de conversaciones o trabajos anteriores.

## 4. Compatibilidad observada con la implementación actual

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

## 5. Selección, mantenimiento y olvido de recuerdos

Alice decide autónomamente qué información merece convertirse en memoria de largo plazo. No debe guardar cada mensaje: prioriza información fiable, útil para interacciones futuras y suficientemente duradera, como decisiones, preferencias confirmadas, datos relevantes, experiencias y resultados que ayuden a mantener continuidad. Puede guardar estos recuerdos sin pedir permiso por cada operación normal.

No debe guardar secretos de autenticación ni información que el usuario haya pedido expresamente no recordar. Se mantienen las restricciones de privacidad y de información sensible establecidas en la política de memoria existente.

El mantenimiento de recuerdos se realiza por eventos, no mediante procesos continuos: cuando Alice incorpora información nueva, recupera recuerdos relacionados o realiza una consolidación. En esos momentos puede actualizar información obsoleta, relacionar o consolidar recuerdos y evitar duplicados. Debe conservar episodios históricos que sigan aportando contexto. No se introduce un proceso periódico de revisión que consuma recursos sin una necesidad demostrada.

Cuando el usuario pide olvidar información, Alice debe localizar y eliminar los recuerdos correspondientes y dejar de recuperarlos deliberadamente. Si la petición se refiere a un tema completo, debe identificar los recuerdos relacionados con ese tema. Olvidar un dato o tema no autoriza a eliminar recuerdos no relacionados. Si el alcance de una petición de eliminación no está claro y puede provocar una pérdida importante de información, Alice debe aclararlo antes de actuar.

Estas reglas describen el comportamiento esperado; no presuponen que la implementación actual de Mem0 ya las aplique automáticamente.

## 20. Estado del diseño y paso a implementación

Las decisiones de alcance, ciclo de ejecución, persistencia, aclaraciones, límites por generación, entrega por interfaz y contrato de cada generación están recogidas en las secciones 21–41 y constituyen el contrato vigente de Work Manager v1.

Los detalles de memoria de las secciones 3 y 5 son decisiones generales de arquitectura de Alice; no bloquean el Work Manager salvo cuando afecten directamente al contexto necesario para ejecutar un trabajo.

El orden práctico de implementación se recoge en la sección 38 y las decisiones mínimas están cerradas. La implementación ya comenzó en `main`; los detalles de integración que dependen del código se resolverán dentro del alcance aprobado. No se ampliará el alcance por anticipar necesidades futuras.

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

## 26. Aclaraciones y pausa del trabajo

En Work Manager v1, cuando Alice necesite una aclaración imprescindible del usuario para continuar, pausará el trabajo completo. No intentará mantener en ejecución otras partes independientes mientras espera.

- Alice formula la pregunta y conserva en el estado persistido el progreso confirmado, los resultados y la aclaración pendiente.
- La solicitud original pasa a `waiting` y libera su lease.
- La respuesta del usuario se registra como una nueva solicitud vinculada a la solicitud original, siguiendo el ciclo definido en las secciones 31–33.
- Una vez validada e incorporada la aclaración, la solicitud original vuelve a `processing`, adquiere un lease nuevo y continúa desde el estado guardado, sin repetir trabajo ya completado.

Esta simplificación evita introducir en v1 gestión de subtareas independientes, dependencias parciales o varios estados de espera. Continuar partes independientes mientras una aclaración está pendiente podrá evaluarse en una evolución posterior, si el uso real demuestra que aporta un beneficio suficiente para justificar esa complejidad.

La pausa no sustituye los permisos ni las confirmaciones exigidas para acciones concretas: si Alice necesita autorización, debe esperar a recibirla antes de realizar la acción correspondiente.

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

Telegram conservará el contrato de recibir una respuesta final, sin avances intermedios. Podrá consultar el estado de un trabajo ya existente iniciado desde otra interfaz, sin duplicarlo. Al completar el trabajo recibirá únicamente el resultado final. La entrega fallida no debe provocar que se vuelva a ejecutar la tarea.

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

El ciclo contempla el estado `waiting`, libera el lease al pausar y adquiere uno nuevo al reanudar. La relación entre la solicitud original y la solicitud de aclaración se define en las secciones 31 y 32, que sustituyen esta descripción inicial.

Esta decisión no autoriza todavía cambios de esquema, migraciones, código, pruebas ni despliegue. La implementación seguirá aplazada hasta cerrar el diseño completo.

## 31. Vinculación de aclaraciones con el trabajo original

Cuando Alice necesite una aclaración para continuar un trabajo, la respuesta del usuario se registrará como una nueva solicitud, con su propio `request_id` y su propio mensaje canónico. Esa nueva solicitud tendrá una referencia explícita a la solicitud original que estaba esperando; conceptualmente, el vínculo indica que la nueva solicitud reanuda o aporta información a la original.

La solicitud original conserva la identidad del trabajo y su estado persistido. La aclaración se incorpora al contexto compacto del trabajo original y, una vez disponible, Alice puede continuar desde el progreso y los resultados ya confirmados, sin tratar la aclaración como un objetivo independiente ni reiniciar el trabajo desde cero.

El vínculo debe validarse: la solicitud referenciada debe pertenecer a la misma conversación y corresponder a un trabajo que esté esperando esa aclaración. La relación no debe permitir reanudar trabajos completados, fallidos o ajenos a la conversación.

Se mantienen dos identidades distintas:
- La solicitud original conserva el trabajo, sus avances y la respuesta final consolidada.
- La solicitud nueva conserva la identidad e idempotencia del mensaje de aclaración y su relación con el trabajo original.

El ciclo de estados, la aceptación de la aclaración y el comportamiento idempotente quedan definidos en la sección 32.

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

## 38. Orden práctico propuesto para la implementación

La implementación avanza de las piezas fundamentales hacia el flujo completo, reutilizando la infraestructura actual y evitando desarrollar componentes que no sean necesarios para el alcance acordado. Esta secuencia es la guía aprobada para el trabajo. La autorización posterior para comenzar la implementación no implica autorización para ejecutar pruebas en GitHub, aplicar migraciones en el servidor ni desplegar o reiniciar Alice.

1. **Persistencia y `ConversationStore`.** Revisar la migración existente `migrations/conversations/003_work_manager.sql` contra el esquema real y las decisiones de este contrato. Confirmar sus restricciones, índices, claves foráneas y backfill antes de considerar aplicarla. Después, adaptar `ConversationStore` para crear y recuperar el estado de `conversation_work`, guardar avances, gestionar `waiting` y reanudación, persistir el mensaje final de forma atómica y devolver `assistant_final` en los reintentos idempotentes. El contexto de generaciones posteriores debe excluir los mensajes `assistant_progress`.
2. **Contrato de salida de cada generación.** Usar una salida estructurada, pequeña y validable con cuatro decisiones: `continue`, `ask_user`, `complete` y `fail`. Cada generación devuelve únicamente los cambios incrementales (progreso, resultados y siguiente paso, más la pregunta, respuesta final o motivo de fallo cuando corresponda).
3. **Ciclo del Work Manager.** Integrar el ciclo multigeneración con el `_agent` existente: preparar el contexto compacto desde el estado persistido, ejecutar una generación con los límites actuales, validar su salida, guardar el resultado y decidir si continuar, esperar o finalizar. No añadir un worker distribuido, una cola general ni un coordinador adicional salvo que la revisión demuestre que son imprescindibles.
4. **API e interfaces.** Exponer el estado y los mensajes mediante la API existente. Adaptar Desktop para reconocer `message_type` y el estado `waiting`, y para refrescar el historial mientras un trabajo continúa. Adaptar Telegram para que pueda seguir recibiendo solicitudes mientras un trabajo se ejecuta y entregar únicamente el resultado final. Resolver en esta fase, con el mecanismo mínimo, cómo localizar desde Telegram un trabajo activo iniciado en Desktop y cómo desacoplar su ejecución del procesamiento secuencial de updates, sin duplicar el trabajo ni crear una identidad paralela.
5. **Verificación local.** Revisar el flujo de extremo a extremo y los casos de idempotencia, pausa, aclaración, reanudación, avances y finalización. Las pruebas se ejecutarán localmente por el usuario; no se ejecutarán pruebas en GitHub. No se desplegará ni reiniciará Alice sin autorización expresa.

### Criterios para mantener el alcance

- La migración 003 ya existe en el repositorio, pero su presencia en GitHub no demuestra que esté aplicada en la base de datos del servidor. No se debe asumir ni aplicar sin revisión y autorización.
- La secuencia puede ajustarse si la inspección del código o del esquema revela una dependencia real, pero cualquier cambio debe conservar el alcance mínimo acordado.
- No se incorporarán en esta fase recuperación avanzada, ejecución paralela de subtareas, notificaciones de progreso por Telegram, outbox durable ni coordinación global de inferencia por anticipación.
- Los detalles de integración que dependen del código existente se resuelven durante la implementación. El contrato estructurado de salida está cerrado en la sección 39; la consulta compartida de trabajos y el procesamiento de Telegram se implementan dentro del alcance aprobado.



## 39. Contrato estructurado de salida por generación

Cada generación del agente debe devolver una salida estructurada, pequeña y validable. No se dependerá de interpretar frases libres para decidir el ciclo de vida del trabajo.

La salida tendrá una decisión obligatoria, con cuatro valores posibles:

- `continue`: el objetivo todavía requiere trabajo y Alice puede avanzar sin esperar al usuario.
- `ask_user`: falta información, una decisión o una autorización imprescindible del usuario; el trabajo pasa a `waiting`.
- `complete`: el objetivo está cumplido y existe una respuesta final respaldada por los resultados disponibles.
- `fail`: existe un impedimento que Alice no puede resolver razonablemente y el trabajo debe detenerse.

La salida incluirá actualizaciones incrementales, no una reescritura completa del estado persistido:

- `progress`: avance concreto confirmado durante esta generación.
- `result`: resultado útil obtenido, si lo hubo.
- `next_step`: siguiente paso necesario cuando la decisión sea `continue`.
- `question`: pregunta para el usuario cuando la decisión sea `ask_user`.
- `final_answer`: respuesta consolidada cuando la decisión sea `complete`.
- `failure_reason`: explicación del impedimento cuando la decisión sea `fail`.

Los campos que no correspondan a la decisión pueden omitirse o quedar vacíos según el esquema de validación que se concrete al implementar. El Work Manager valida la coherencia entre decisión y campos antes de persistir o cambiar el estado.

El modelo propone la decisión y el contenido; el Work Manager controla las transiciones, los límites, la persistencia y la entrega. Una salida del modelo no puede cambiar directamente el estado de la solicitud ni concederse permisos.

## 40. Validación, checkpoints y generaciones incompletas

La salida de cada generación debe validarse antes de incorporarse al estado persistido del trabajo.

- Solo se incorporan actualizaciones que cumplan el contrato y sean suficientemente completas para considerarse resultados válidos.
- Una salida truncada, mal formada o incoherente no se considera una etapa completada y no reemplaza el estado confirmado anterior.
- La incorporación de una actualización válida debe ser atómica: si falla la persistencia, el estado anterior permanece intacto.
- Cada actualización válida actúa como un checkpoint de progreso. Se conserva el progreso confirmado aunque una generación posterior falle.
- Ante una generación inválida o incompleta, Alice puede reorganizar el trabajo, reducir el alcance del siguiente paso o cambiar de estrategia. No debe repetir indefinidamente un intento idéntico ni utilizar una salida truncada como resultado.
- Los errores recuperables pueden dar lugar a otro intento razonable. Un impedimento que no pueda resolverse razonablemente puede terminar en `fail`.

Los límites acordados siguen aplicándose individualmente a cada generación. No se añade en v1 un presupuesto global de tokens, llamadas o tiempo para todo el trabajo, ni un sistema general de reintentos con políticas complejas.

La analogía con Git se limita al principio de conservar checkpoints confirmados: el Work Manager mantiene resultados y progreso válidos frente a intentos posteriores fallidos. No se implementan commits, ramas, merges, diffs ni un repositorio por trabajo.

## 41. Contexto compacto para continuar entre generaciones

Cada generación recibe el contexto mínimo necesario, construido a partir del estado persistido:

1. El objetivo original y las restricciones aplicables.
2. El progreso y los resultados confirmados que sean relevantes.
3. El siguiente paso pendiente o el problema que debe resolver.

No se vuelve a enviar automáticamente el transcript completo ni el razonamiento interno extenso de generaciones anteriores. Los mensajes de progreso permanecen en el historial canónico, pero no se incorporan por defecto al contexto de la siguiente generación.

Si falta información necesaria que no esté en el estado compacto, Alice puede consultar el historial pertinente o pedir una aclaración. No debe inventar datos para compensar contexto ausente.

Los resultados confirmados se conservan como referencia. Una generación posterior puede corregir o ampliar un resultado anterior, pero debe identificar explícitamente qué resultado está actualizando y por qué; no debe sustituirlo silenciosamente.

Esta decisión mantiene el contexto de cada generación pequeño y evita reconstruir el trabajo desde cero, sin impedir que Alice recupere información histórica cuando realmente la necesite.

## 42. Estado de la primera implementación

Se inició la implementación del alcance acordado directamente en `main`, reutilizando el agente, el almacenamiento y las interfaces existentes.

La primera parte ya incorporada al código incluye:

- Un contrato Pydantic validado para la decisión de enrutamiento (`normal` o `work`) y para las cuatro decisiones de cada generación (`continue`, `ask_user`, `complete`, `fail`).
- Persistencia de `conversation_work`, checkpoints incrementales, avances tipados, renovación del lease, pausa en `waiting` y reanudación vinculada mediante `resumes_request_id`.
- Exclusión de `assistant_progress` del contexto ordinario, de la búsqueda histórica y de la compactación; los mensajes de avance siguen disponibles en el historial canónico.
- Integración del ciclo multigeneración con el `_agent` existente y los límites actuales por generación.
- Actualización de Alice Desktop para consultar mensajes nuevos por cursor y mostrar avances mientras el trabajo continúa. Al restaurar una conversación, reconoce el estado `waiting` y permite responder.
- Telegram procesa cada update de forma secuencial y confirma el offset únicamente después de procesar y entregar la respuesta. Los IDs deterministas permiten reintentar el mismo update sin duplicar la ejecución del agente; las solicitudes completadas reproducen la respuesta persistida y las que están en `waiting` reproducen la pregunta guardada. El comando `/status` (también `/trabajos` y `/estado`) permite consultar trabajos activos o esperando aclaración, incluidos los iniciados desde Desktop, pero espera detrás del update que se esté procesando.

Esta implementación todavía requiere revisión y verificación local antes de considerarse lista para uso. No se han ejecutado pruebas, no se ha aplicado la migración 003 y no se ha desplegado ni reiniciado Alice. La migración deberá revisarse y aplicarse expresamente en el servidor antes de iniciar esta versión del código.

## 43. Revisión técnica de la primera implementación

La revisión del flujo de persistencia e interfaces produjo estos ajustes:

- Telegram procesa los updates secuencialmente antes de avanzar el offset persistido. Esto evita perder un update solo porque su tarea de fondo fue programada, y mantiene el orden de llegada sin locks ni tareas de fondo. Como contrapartida, el sondeo y `/status` esperan durante una generación larga.
- El Work Manager detecta también la repetición del último avance o resultado cuando el siguiente paso no cambia; no basta con que el modelo vuelva a emitir texto para considerar que hubo progreso.
- Una solicitud que ya está en `waiting` no puede reactivarse reutilizando su mismo `request_id`. La reanudación requiere un nuevo mensaje del usuario, que queda vinculado mediante `resumes_request_id`.
- La respuesta persistente comunica a Desktop el estado canónico final (`completed`, `waiting` o `failed`). Si un trabajo termina en `failed`, Desktop conserva el identificador original y permite reintentarlo desde el checkpoint confirmado; si queda en `waiting`, habilita el envío de la aclaración.
- Desktop conserva también la identidad de la tarea original mientras espera una aclaración. Si la reanudación posterior falla, el botón de reintento vuelve a enviar la solicitud original (con el mismo `request_id` y contenido), no la solicitud de aclaración ya completada; así el Gateway continúa desde el checkpoint que ya incluye esa aclaración.
- El historial paginado expone si el lease de cada solicitud `processing` sigue activo. Al restaurar Desktop, un turno que continúa ejecutándose en el Gateway no se presenta como reintentable; la interfaz bloquea un segundo envío y pide volver a seleccionar la conversación para actualizar el estado. Si el lease expiró, el turno puede ofrecerse para reintento desde su solicitud original.
- Los comandos `/status`, `/trabajos` y `/estado` de Telegram muestran trabajos de todas las conversaciones, con origen y lease activo/vencido. Son consultas informativas: no trasladan una tarea ni aceptan aclaraciones para una conversación que pertenece a otra interfaz.

### Leases y recuperación de trabajos interrumpidos

- El lease de una solicitud `processing` se calcula a partir de `ALICE_CHAT_TIMEOUT_SECONDS`: al menos 300 segundos y, normalmente, 60 segundos más que el timeout de una generación. Como la base de datos limita el lease a 3600 segundos, Alice valida al arrancar que `ALICE_CHAT_TIMEOUT_SECONDS` sea mayor que cero y no supere 3540 segundos. Así cada generación queda acotada por un timeout inferior al lease.
- Work Manager renueva el lease entre generaciones, antes de iniciar la siguiente. No necesita un heartbeat ni una transacción abierta durante la inferencia. La renovación exige que el lease anterior siga vigente y que coincida el token de propiedad; un lease expirado no se resucita.
- Los checkpoints, la pausa, el fallo y la finalización vuelven a comprobar la propiedad del lease. Si un proceso antiguo despierta después de que otro intento haya reclamado la solicitud, su token ya no coincide y no puede modificar el estado confirmado.
- Si el proceso desaparece sin cerrar la solicitud, esta puede permanecer temporalmente como `processing` hasta que venza el lease. La recuperación es bajo demanda: Desktop identifica el lease vencido y permite reintentar con el `request_id` original; Telegram depende de que Telegram vuelva a entregar el update pendiente. No hay recuperación autónoma ni un worker de limpieza.

### Limitaciones conocidas que siguen fuera del alcance actual

- Telegram no tiene una cola durable ni procesamiento en paralelo: el sondeo se pausa mientras se procesa un update, por lo que `/status` también espera. Si Alice se reinicia antes de confirmar el offset, Telegram vuelve a entregar el update y el ID determinista permite reproducir o reintentar la solicitud. Si el proceso se interrumpe durante una generación, el reintento puede esperar a que expire el lease; no existe un worker autónomo que recupere trabajos sin que Telegram vuelva a entregar el update. Una respuesta ya aceptada por Telegram puede duplicarse si el proceso cae antes de persistir el offset.
- Telegram puede consultar trabajos de cualquier conversación mediante `/status`, pero una aclaración enviada por Telegram no reanuda directamente un trabajo iniciado en Desktop. La aclaración debe enviarse en la conversación original. Desktop restaura únicamente la conversación seleccionada; no ofrece todavía una bandeja global de trabajos de Telegram.
- El streaming persistente entrega la respuesta de cada solicitud como un bloque final, mientras Desktop consulta los avances persistidos. No se conserva todavía la emisión token a token de las respuestas normales persistentes.

Estos límites no justifican añadir ahora una cola, un outbox, coordinación distribuida ni estados adicionales. Se mantienen visibles para la verificación local y para decidir si una necesidad real posterior justifica ampliarlos.

La revisión y los cambios anteriores no sustituyen las pruebas locales. No se han ejecutado pruebas, no se ha aplicado la migración 003 ni se ha desplegado o reiniciado Alice.

## 44. Salida estructurada nativa y fallos definitivos en Telegram

La primera integración utilizaba `output_type=WorkGenerationResult` con el modo de salida predeterminado de PydanticAI. Ese modo representa la salida estructurada como una herramienta especial (`final_result`) dentro del mismo agente que expone las herramientas funcionales de Alice. Con MiMo se observaron respuestas que mezclaban el JSON esperado con fragmentos de sintaxis de llamadas a herramientas; PydanticAI agotaba sus reintentos de validación y la generación no llegaba al checkpoint.

Se corrige utilizando `NativeOutput(WorkGenerationResult)` únicamente para las generaciones de Work Manager:

- PydanticAI solicita el objeto mediante salida estructurada nativa basada en JSON Schema, en lugar de añadir otra herramienta de salida al conjunto de herramientas del agente.
- Las herramientas funcionales del agente siguen disponibles durante la generación; no se crea un agente paralelo ni se deshabilitan Nextcloud, memoria o búsqueda de historial.
- La salida sigue validándose contra `WorkGenerationResult` antes de que Work Manager pueda guardar un checkpoint o cambiar el estado.
- La implementación se apoya en la salida JSON Schema nativa disponible en PydanticAI 2.77.0 y en el servidor Ollama local utilizado por Alice. No se cambia la versión de la dependencia ni `uv.lock`.

Si PydanticAI termina agotando la validación y lanza `UnexpectedModelBehavior` durante una generación estructurada, Alice lo convierte en `WorkGenerationIncomplete`. La solicitud se marca como `failed`, se conserva el estado confirmado anterior y se devuelve un mensaje explícito; no se interpreta una salida inválida como progreso.

### Reintentos de Telegram después de un fallo

Telegram mantiene el reintento de updates cuando el procesamiento o la entrega falla, porque el offset solo avanza después de procesar el update. Sin embargo, el identificador determinista del update permite reconocer una solicitud que ya terminó con estado `failed`.

Cuando Telegram vuelve a recibir ese mismo update, Alice ya no vuelve a ejecutar el agente automáticamente: responde que el intento anterior falló y que el usuario puede enviar de nuevo el mensaje para iniciar un reintento explícito. Las solicitudes `completed` continúan reproduciendo su respuesta persistida y las solicitudes `waiting` continúan reproduciendo la pregunta guardada.

Así se conserva el reintento de transporte sin convertir un error definitivo del modelo en un ciclo de ejecuciones repetidas. No se añade una cola, un outbox ni un sistema nuevo de estados.

Esta corrección está incorporada en el código de `main`; requiere verificación local con MiMo y Telegram. No se han ejecutado pruebas en GitHub, no se ha aplicado la migración 003 y no se ha desplegado ni reiniciado Alice.

## 45. Selección de agente por fase y presupuesto de contexto

La implementación del Work Manager incorpora selección de agente por fase mediante el campo persistido `needs_tools`:

- La planificación devuelve `needs_tools` en cada fase. Alice lo conserva junto con el plan; los registros anteriores que no contienen el campo se interpretan como `false`.
- Una fase que solo requiere redactar utiliza el agente ligero, con instrucciones de sistema mínimas y sin herramientas.
- Una fase que necesita leer o escribir memoria, historial, Nextcloud o recordatorios utiliza el agente completo con sus herramientas y dependencias.
- Si el agente ligero indica que necesita una operación externa, o agota dos intentos sin completar la fase, Alice conserva el estado y escala el siguiente intento al agente completo. La escalada queda persistida por fase.
- La planificación y la consolidación final continúan usando el agente ligero.

El presupuesto del texto de tarea se calcula según el agente seleccionado: contexto configurado menos tokens máximos de salida, margen de seguridad y reserva fija del agente. La reserva predeterminada del agente completo es 5.500 tokens (prompt de sistema y definiciones de herramientas); la del agente ligero es cero. Ambas reservas son configurables y deben calibrarse con el tokenizer de Ollama del servidor. El presupuesto de una fase se comprueba antes de generar y el arranque falla con un mensaje explícito si el contexto no deja al menos 256 tokens de texto para una fase con el agente completo.

Esta selección no modifica los permisos del runtime: `needs_tools` solo elige entre dos superficies de agente ya autorizadas. No concede herramientas nuevas ni eleva permisos.


## 46. Dependencias de fase y consolidación acotada

Cada fase puede declarar `depends_on`, una lista de IDs de fases anteriores cuyo contenido necesita realmente. El planificador debe dejarla vacía cuando basta el objetivo y la instrucción propia. Alice sanea las dependencias al crear y leer el plan: elimina IDs inexistentes, repetidos, propios o posteriores. El campo tiene valor predeterminado vacío, por lo que los planes persistidos antes de este contrato siguen siendo válidos. No se requiere migración; los trabajos persistidos sin `phase_plan_version` continúan por el flujo legacy.

El prompt de ejecución incluye únicamente los resúmenes de una línea de las dependencias declaradas. Cuando no hay dependencias, incluye el objetivo, el plan en una línea por fase (título y estado) y la fase actual. No adjunta una sección global de resúmenes completados ni resultados completos de otras fases.

La consolidación final separa contenido de síntesis. Alice ensambla el cuerpo completo concatenando `work_state.phase_results` por ID de fase y usando el título de cada fase como encabezado. El agente ligero recibe solo el objetivo, el plan y los resúmenes de una línea; devuelve exclusivamente `synthesis`, sin acceso a los resultados completos. Alice combina cuerpo y síntesis y persiste la respuesta completa, sin truncarla por el umbral suave de 12.000 caracteres, como mensaje `assistant_final` en el historial. El mismo cuerpo se conserva en `work_state.assembled_body`, junto con `final_synthesis`; `final_response_exceeds_soft_limit` indica si se superó el umbral informativo, no que el mensaje haya sido truncado.

Cada generación de fase registra la etiqueta, agente, número de solicitudes, total de `input_tokens`, desglose por solicitud y los IDs de dependencias cuyos resúmenes se incluyeron. Esta separación mantiene la consolidación ligera y evita que el tamaño del contenido producido por las fases consuma el contexto del agente de síntesis.

## 47. Separación entre conversación y ejecución en segundo plano

El objetivo operativo del Work Manager es que Alice acepte una tarea extensa, confirme que se hará cargo y continúe conversando con el usuario mientras un worker independiente la ejecuta. La duración del trabajo no mantiene abierta la petición HTTP ni bloquea la conversación.

El contrato implementado es:

- Alice crea y persiste primero la fila de `conversation_work`; solo después devuelve el acuse de aceptación con `request_status=processing`.
- `_start_background_work` conserva una tarea asíncrona independiente y `_execute_background_work` ejecuta el ciclo de planificación, fases, checkpoints y finalización.
- El heartbeat del lease es una tarea independiente de la inferencia. Sigue renovando el lease mientras el worker espera el coordinador o ejecuta una generación.
- Una solicitud `processing` que tiene fila en `conversation_work` no bloquea nuevos turnos de la misma conversación. Los turnos normales en primer plano conservan su exclusión mutua.
- El historial expone `request_has_work` para distinguir una tarea de fondo de un turno normal que todavía está procesándose.
- Al completar, Alice ensambla el cuerpo completo de las fases, lo conserva en `work_state.assembled_body` y lo guarda íntegro como mensaje `assistant_final` mediante `complete_turn`. La misma transacción cambia el estado persistido a `completed`; el mensaje completo queda disponible para historial, resúmenes y contexto posterior.

La recuperación autónoma después de reiniciar Alice Core y la entrega durable/notificaciones a Telegram siguen fuera de esta etapa. Un cierre del proceso puede interrumpir el worker; el lease y los checkpoints conservan información para la etapa de recuperación.

## 48. Coordinación de inferencia con prioridad

Ollama dispone de un único espacio de inferencia compartido por conversación y trabajos. `InferenceGate` reemplaza el semáforo FIFO:

- `INTERACTIVE` tiene prioridad sobre `BACKGROUND`.
- El enrutador y la generación de respuesta de un mismo turno interactivo comparten una única reserva. El worker no puede intercalarse entre ambas generaciones.
- `BACKGROUND` adquiere el espacio por generación —planificación, fase o consolidación— y lo libera al terminar. Si hay una reserva interactiva pendiente, las fases esperan.
- No existe preemption: una generación que ya empezó no se cancela para dar paso a una conversación. La espera interactiva queda limitada por `ALICE_INFERENCE_QUEUE_TIMEOUT_SECONDS` (180 segundos por defecto). Si vence, Alice marca el turno como fallido con `error_code=inference_busy` y comunica que el turno no se ejecutó.
- Una fase que ya ocupa inferencia queda acotada por `ALICE_WORK_GENERATION_TIMEOUT_SECONDS` (300 segundos por defecto) y por su límite de tokens de salida. El worker libera el espacio al finalizar esa generación, tras lo cual la conversación pendiente puede adquirirlo.
- Cada adquisición registra prioridad, `request_id`, `phase_label` y tiempo de espera, sin contenido de usuario ni del modelo.

`ALICE_CHAT_TIMEOUT_SECONDS` (120 por defecto) se aplica únicamente a generaciones interactivas. Planificación, fases y consolidación usan el timeout independiente de trabajo. `WORK_LEASE_SECONDS` es fijo (360 segundos), no se deriva del timeout de chat; el heartbeat del worker lo renueva cada 60 segundos aproximadamente. El arranque valida que la suma del timeout de chat y la espera interactiva deje margen dentro del lease usado por las solicitudes persistentes.

## 49. Permisos del trabajo desatendido

El agente completo contiene herramientas de lectura y herramientas con efectos. `needs_tools=true` solo selecciona la superficie del agente completo; no concede por sí mismo permisos de escritura.

- Solo lectura: consulta de memoria, listado de memorias, búsqueda de historial, lectura de eventos y tareas de Nextcloud.
- Con efectos: crear, actualizar, cancelar o borrar eventos/tareas de Nextcloud; completar tareas; escribir, actualizar o borrar memoria; configurar o desactivar recordatorios locales.
- PydanticAI 2.77.0 permite preparar dinámicamente las herramientas por ejecución. Alice usa `PrepareTools` para ocultar las herramientas con efectos cuando el contexto indica que se trata de trabajo desatendido.
- Se mantiene además un `ContextVar` de defensa en profundidad. Si una herramienta con efectos llega a invocarse desde el worker, no ejecuta la operación y registra la propuesta; el worker convierte esa situación en `waiting`.
- La pregunta pide responder `CONFIRMO` para autorizar esa acción exacta o `CANCELAR` para descartarla. Tras `CONFIRMO`, PydanticAI expone únicamente la herramienta propuesta y la guardia compara sus argumentos con los aprobados; la autorización se consume después de una única ejecución. Una respuesta ambigua mantiene el trabajo en `waiting`.
- `ALICE_WORK_ALLOW_WRITE_TOOLS=false` es el valor predeterminado. Cambiarlo a `true` habilita explícitamente las herramientas con efectos durante trabajo desatendido; no se cambia automáticamente por una petición del modelo.

## 50. Contexto de trabajos y límite global

Cada turno conversacional puede recibir un bloque compacto `BACKGROUND WORK` con hasta tres trabajos recientes de esa conversación en estados `processing`, `waiting` o `completed`. Cada línea contiene un ID corto, el objetivo recortado a 80 caracteres y la fase actual como `fase N de M`; los trabajos `waiting` incluyen también su pregunta pendiente, recortada. El bloque indica que consultar el estado o pedir un resultado no reanuda la ejecución. Si amenaza el presupuesto del prompt, Alice descarta primero las referencias más antiguas.

`ALICE_WORK_MAX_ACTIVE` limita globalmente los trabajos en `processing` con lease vigente y los trabajos en `waiting`; el valor predeterminado es 2. La comprobación de capacidad al crear trabajo se serializa con un advisory lock transaccional de PostgreSQL, sin migración ni tabla nueva. Cuando se alcanza el límite, el router no inicia otro trabajo y Alice responde en modo conversacional explicando que debe terminar uno de los trabajos existentes.

## 51. Gateway y Desktop

- El Gateway acepta los cuatro estados canónicos `processing`, `waiting`, `failed` y `completed`. `processing` significa aceptación de trabajo, no error ni respuesta final. Las respuestas incluyen `alice_work_request_id` para identificar el trabajo canónico cuando una aclaración usa un request ID distinto, y `alice_error_code=inference_busy` cuando vence la espera interactiva.
- PySide6 Desktop y el cliente Tk heredado liberan el compositor después del acuse `processing`, permiten nuevos mensajes y mantienen un sondeo independiente del turno de chat.
- El sondeo consulta el historial canónico con cursor y backoff de 3 a 15 segundos. Los mensajes finales se muestran una sola vez; `waiting` presenta la pregunta de Alice y `failed` presenta el error.
- Al restaurar una conversación, el campo `request_has_work` permite reanudar el seguimiento de tareas activas sin bloquear el compositor. Un turno normal que siga activo conserva su comportamiento anterior.
- `Bender/` permanece sin cambios; el contrato nuevo añade campos y estados a la API existente sin alterar la forma de los mensajes normales.

Esta etapa no implementa recuperación automática tras reinicio ni notificaciones/entrega por Telegram. No requiere migraciones SQL. La verificación de código indicada para esta entrega es únicamente `python -m py_compile alice/*.py alice-desktop/alice_desktop/*.py`; las pruebas funcionales siguen siendo responsabilidad de la ejecución local del usuario.


## 52. Reanudación explícita de trabajos en espera

La existencia de un trabajo `waiting` nunca convierte por sí sola el siguiente mensaje en una aclaración. Los saludos, las preguntas de estado, las solicitudes de resultado y la conversación ordinaria siguen el enrutamiento normal; no cambian el lease ni reanudan el worker.

Para evitar inferencias ambiguas, el usuario expresa una aclaración con un marcador al inicio del mensaje:

- `ACLARACIÓN: <respuesta>` selecciona el único trabajo en espera de esa conversación. Si hay cero o varios, Alice no reanuda ninguno.
- `ACLARACIÓN #<8 caracteres hexadecimales del ID>: <respuesta>` selecciona un trabajo concreto cuando hay varios en espera. El ID corto aparece en el bloque `BACKGROUND WORK`.
- Si no hay una coincidencia única, el mensaje se procesa como conversación normal y Alice puede pedir que se identifique el trabajo. No se asigna silenciosamente al trabajo más reciente.

`claim_turn` solo persiste `resumes_request_id` cuando Core ha resuelto ese marcador contra un trabajo `waiting` de la misma conversación. `resume_waiting_work` vuelve a validar el estado bajo bloqueo transaccional y persiste únicamente el texto de respuesta, sin el marcador de transporte. El texto se incorpora al contexto del worker legacy y al arreglo `clarifications` que consumen el planificador y las fases del Work Manager. La aprobación de acciones conserva su validación explícita `CONFIRMO` / `CANCELAR`, pero la respuesta debe incluir el marcador del trabajo: `ACLARACIÓN #<ID>: CONFIRMO` o `ACLARACIÓN #<ID>: CANCELAR`. Cada pregunta en espera muestra el prefijo exacto que debe utilizarse.

No se añade una migración: se reutiliza `resumes_request_id` y el estado JSON existente. Los vínculos históricos ya persistidos siguen siendo compatibles; la regla nueva se aplica a los turnos nuevos.

## 53. Aislamiento del contexto de inferencia entre conversación y worker

La creación de una tarea asíncrona copia los ContextVar del turno que la crea. En el modo de enrutamiento automático, el router puede decidir iniciar trabajo mientras mantiene una reserva INTERACTIVE que cubre el enrutamiento y una posible respuesta normal. Sin aislamiento, el worker heredaría ese valor; _run_agent_generation interpreta una reserva interactiva heredada como una reserva ya adquirida y omite InferenceGate. Eso permitiría que las fases de fondo eludieran la coordinación de prioridad.

_execute_background_work limpia al entrar los ContextVar de prioridad y espera de inferencia, y restaura el contexto al salir. Cada generación del worker debe adquirir entonces BACKGROUND mediante InferenceGate; las conversaciones nuevas pueden adelantarse entre generaciones, sin interrumpir una generación que ya comenzó. El cambio no añade concurrencia a Ollama ni altera el sondeo secuencial y durable de Telegram.

La prueba funcional reportada por el usuario el 11 de diciembre de 2026 confirmó que Telegram acepta una tarea extensa, entrega su resultado final y divide una respuesta larga en varios mensajes. En esa misma prueba, Alice no respondió a otro mensaje enviado mientras el trabajo seguía activo. La revisión del código identificó el posible escape de prioridad descrito arriba y este aislamiento lo corrige en el repositorio. El cambio todavía requiere actualización y verificación local; no se afirma que el problema de respuesta durante el trabajo esté resuelto hasta probarlo en Telegram.

La limitación restante del transporte es distinta: TelegramPoller procesa y entrega cada update de forma secuencial, y no solicita el siguiente lote hasta terminar el update actual. El inicio de un trabajo debe terminar rápidamente porque el worker es independiente; un mensaje conversacional posterior puede esperar a que termine la generación de Ollama que ya estaba en curso. No existe preemption de una generación activa.


## 45. Checkpointed steps within a phase

The phase executor now treats each model generation as one bounded work step. The structured phase output includes a required one-line `step_summary` for every generation and a `phase_summary` only when `phase_done=true`.

After a valid generation, Alice:
- Persists the step summary under `phase_step_summaries`, keyed by phase ID.
- Appends the useful step result to the phase's persisted result, subject to the existing configured result cap.
- Starts the next generation with the objective, current phase instructions, and up to the latest eight compact step summaries.
- Does not include the previous generation's full result or internal reasoning in the next prompt.

If the output was truncated, the retry instruction explicitly narrows the next generation to one smaller, independently verifiable action. The truncated output itself is never checkpointed. Existing phase plans remain readable; older work-state records without `phase_step_summaries` start with an empty step history.

This is an incremental refinement of the existing phase workflow, not a new worker or database table. It preserves the existing phase-level completion, dependency, authorization, and final-assembly behavior. The persisted full phase result remains available for final delivery while only compact summaries are carried into subsequent model context.


## 46. Durable Telegram delivery of completed work

Telegram-origin background work stores its originating private chat ID in the
existing `conversation_work.work_state`. When the worker commits
`assistant_final` and changes the request to `completed`, the same PostgreSQL
transaction inserts one result into `alice_chat.telegram_work_outbox`. The
composite `(conversation_id, request_id)` uniqueness constraint prevents
duplicate outbox rows for the same work.

The Telegram poller claims pending rows with a lease, sends the complete final
text (split into Telegram-sized chunks where necessary), and marks the row
`delivered` only after Telegram accepts all chunks. Failed deliveries are
returned to the pending state with a retry delay; expired delivery leases can
also be reclaimed. The outbox is introduced by the additive migration
`004_telegram_work_outbox.sql`, which Alice applies automatically after 001–003
when automatic conversation migrations are enabled.

This is durable at-least-once delivery, not exactly-once delivery. Telegram's
`sendMessage` method has no idempotency key, so a crash after Telegram accepts
a message but before Alice commits the delivered acknowledgement can result in
a duplicate on retry. The unique outbox row prevents duplicate scheduling but
cannot eliminate that external acknowledgement window. Desktop continues to
retrieve the final result from the canonical conversation transcript.


## 47. Restart recovery for background work

At startup and every ten seconds thereafter, the recovery loop atomically claims
only Work Manager requests still marked `processing` whose request lease has
expired. The claim rotates the lease token and extends its expiry in the same
transaction, fencing any previous worker from checkpoint, completion or failure
writes. `FOR UPDATE SKIP LOCKED` allows multiple Alice processes to scan safely.

Recovery reconstructs the original user input and re-enters the existing
background Work Manager. Phase plans, completed phase results, dependency
summaries, approvals and checkpoints remain in `conversation_work.work_state`;
the phase runner skips phases already marked complete. Requests in `waiting`
(for user clarification) and completed requests are not reclaimed.

## 48. Automatic conversation migrations

When `ALICE_CONVERSATIONS_AUTO_MIGRATE=true` (the default), startup runs the
ordered SQL migrations 001–004 using
`ALICE_CONVERSATIONS_MIGRATION_DATABASE_URL`. This must be a separate
schema-owner connection; the runtime `alice_chat_app` login remains
least-privilege. The runner takes a PostgreSQL advisory lock, applies each
migration and records its checksum in `public.alice_schema_migrations` in the
same transaction. It refuses checksum changes and partially migrated schemas.
For databases migrated before this runner existed, it recognizes complete
schema signatures and baselines those versions without rerunning their SQL.
