# Reconstrucción del sistema de trabajo de Alice

**Estado:** decisión aceptada; diseño por concretar antes de implementar.  
**Rama objetivo:** `main`  
**Alcance:** sustituir el Work Manager actual por un sistema nuevo. Alice normal debe seguir funcionando sin cambios.

> Este documento es la referencia vigente para la reconstrucción. Reemplaza el diseño anterior del Work Manager v1 como objetivo de desarrollo. El código y los documentos antiguos se conservan únicamente como referencia histórica o para identificar integraciones reutilizables; no son una arquitectura que debamos reparar o mantener.

## 1. Por qué lo reconstruimos

El Work Manager anterior acumuló demasiada lógica y responsabilidades. Entre los problemas observados estuvieron:

- Salidas estructuradas incompatibles con algunas respuestas y llamadas a herramientas del modelo, que provocaban errores de validación y reintentos.
- Reintentos de herramientas después de errores permanentes, sin detener el ciclo de forma fiable.
- Demasiado trabajo y contexto concentrados en una sola generación.
- Separación poco clara entre conversación normal, uso puntual de herramientas y trabajos extensos.
- Estado y control de ejecución demasiado ligados a la lógica del agente.

No vamos a parchear ese diseño ni a conservar sus motores legacy/fase como base. Empezamos de cero y tomamos únicamente las ideas útiles aprendidas de otros agentes.

## 2. Objetivo

Permitir que Alice resuelva trabajos grandes mediante varias ejecuciones pequeñas e independientes, sin consumir todo el contexto o presupuesto en una sola generación.

El sistema debe:

1. Dividir el trabajo cuando realmente sea necesario; las solicitudes sencillas siguen por Alice normal.
2. Ejecutar una unidad de trabajo acotada por generación.
3. Persistir resultados útiles y progreso confirmado antes de continuar.
4. Entregar a cada generación solo el contexto que necesita.
5. Evitar repetir pasos completados y detectar ciclos sin progreso.
6. Limitar generaciones, tokens, tiempo, intentos y llamadas a herramientas.
7. Distinguir errores recuperables de errores permanentes.
8. Poder pausar un trabajo y continuar desde el último resultado confirmado.
9. Verificar que el objetivo se cumplió antes de declarar el trabajo terminado.
10. Mantener la conversación normal de Alice independiente del sistema de trabajo.

Principio rector:

**El modelo resuelve el trabajo. El sistema recuerda, organiza, controla y protege su ejecución.**

## 3. Principios de diseño

- **Empezar pequeño:** no crear componentes, estados, abstracciones o tablas sin una necesidad concreta.
- **Una generación, una unidad acotada:** cada llamada al modelo debe tener un objetivo verificable y un presupuesto propio.
- **Persistir antes de avanzar:** el resultado de una unidad se guarda antes de iniciar la siguiente.
- **Contexto selectivo:** no reenviar el transcript completo, razonamientos anteriores ni resultados irrelevantes.
- **Estado explícito:** la base de datos, no el contexto volátil del modelo, es la fuente de verdad del progreso.
- **Control externo al modelo:** el modelo no decide sus propios límites, permisos ni política de reintentos.
- **Herramientas nativas:** aprovechar el agente y las herramientas existentes de Alice cuando sea adecuado; no imponer un formato JSON global que interfiera con las llamadas nativas.
- **Seguridad por defecto:** las herramientas conservan las políticas y permisos de Alice. Un trabajo no obtiene autoridad adicional por ejecutarse en segundo plano.
- **Sin concurrencia innecesaria:** inicialmente, una ejecución de trabajo a la vez es suficiente. No diseñar para varias GPU o workers distribuidos sin necesidad demostrada.
- **Sin cambio de motor por anticipado:** mantener Ollama. Primero corregir el diseño del agente y medir; cambiar el motor solo con evidencia.
- **Sin infraestructura nueva:** reutilizar PostgreSQL, PydanticAI, Ollama y los servicios existentes.

## 4. Responsabilidades del sistema nuevo

Estas son responsabilidades lógicas; no implican que debamos crear seis paquetes o clases independientes.

### Clasificación

Determina si la solicitud es conversación normal, una acción puntual con herramientas o un trabajo que necesita varias ejecuciones. Debe elegir el camino más sencillo suficiente. No añadir una generación de planificación para cada mensaje.

### Planificación

Cuando haga falta, convierte el objetivo en pasos pequeños, claros y verificables. El plan puede evolucionar al obtener resultados; no es necesario definir todo por adelantado.

### Ejecución

Ejecuta un solo paso acotado por generación. Puede usar el agente y las herramientas autorizadas de Alice. Si el paso resulta demasiado grande, lo reduce o lo divide.

### Herramientas

Gestiona las llamadas, resultados, permisos y errores respetando el contrato actual de herramientas de Alice. Un error permanente —por ejemplo, falta de autorización— debe detener nuevos intentos equivalentes, no provocar un bucle.

### Estado y persistencia

Conserva el objetivo, restricciones, pasos, resultados útiles, decisiones operativas, errores y siguiente acción. No almacena razonamientos internos extensos como sustituto de resultados verificables.

### Supervisión

Aplica límites independientes del modelo: presupuesto de tokens por generación y por trabajo, tiempo, intentos, llamadas a herramientas y detección de falta de progreso. Decide si continuar, reintentar, esperar, pedir intervención o detenerse.

### Verificación y respuesta final

Comprueba si la evidencia almacenada satisface el objetivo. Después reúne los resultados y genera la respuesta final. No declarar éxito solo porque el modelo haya agotado su presupuesto o haya indicado que terminó.

## 5. Ciclo de vida del trabajo

Estados iniciales propuestos:

- `received`: solicitud aceptada como trabajo.
- `planning`: se está preparando o ajustando el siguiente conjunto de pasos.
- `ready`: existe una unidad pendiente que puede ejecutarse.
- `running`: una generación está ejecutando esa unidad.
- `waiting_for_user`: falta una aclaración o decisión del usuario.
- `waiting_for_approval`: una acción requiere autorización.
- `paused`: ejecución detenida intencionalmente o por una condición temporal.
- `verifying`: se comprueba si el objetivo está cumplido.
- `completed`: objetivo verificado y resultado final guardado.
- `failed`: no se puede continuar de forma segura o útil.
- `cancelled`: el usuario canceló el trabajo.

Flujo habitual:

`received → planning → ready → running → ready → … → verifying → completed`

Desde la ejecución también se puede pasar a espera, pausa o fallo. Al resolver la condición, el trabajo vuelve a `ready` o a `planning`, según corresponda.

No añadir estados adicionales hasta que una transición real lo requiera. El nombre y la granularidad definitivos se cerrarán al diseñar el contrato de persistencia.

## 6. Contrato de cada unidad de trabajo

Cada paso debe contener, como mínimo:

- Identificador estable dentro del trabajo.
- Objetivo/instrucción concreta.
- Dependencias necesarias, si existen.
- Estado: pendiente, en ejecución, completado o bloqueado.
- Número de intentos y límites aplicables.
- Resultado útil persistido.
- Resumen breve para el contexto de la siguiente generación.
- Referencias a resultados de herramientas o evidencias relevantes.
- Error clasificado, si ocurrió.
- Marcas de tiempo necesarias para controlar la ejecución.

No guardar el razonamiento privado del modelo. Guardar conclusiones, datos, decisiones y evidencia que permitan continuar sin reconstruir la generación anterior.

## 7. Contexto de cada generación

Una generación recibe solo lo necesario:

- Objetivo original y restricciones vigentes.
- Instrucción del paso actual.
- Resúmenes/resultados de las dependencias relevantes.
- Resumen compacto del progreso confirmado.
- Herramientas disponibles y sus límites/permisos.
- Presupuesto e instrucciones de salida para esa unidad.

No recibe por defecto el transcript completo, todos los resultados anteriores ni el contenido íntegro de generaciones pasadas. El sistema recupera detalles adicionales solo cuando el paso actual los necesita.

Al terminar, la generación entrega un resultado operativo que permita al sistema decidir: paso completado, más trabajo pendiente, subdivisión necesaria, aclaración, aprobación, espera o error.

## 8. Presupuestos, errores y protección contra ciclos

Los límites deben ser configurables y aplicarse fuera del modelo:

- Tokens de entrada/salida por generación.
- Presupuesto acumulado del trabajo.
- Tiempo máximo por generación y por trabajo.
- Intentos máximos por paso.
- Límite de llamadas a herramientas por paso/generación.
- Detección de resultados o acciones repetidos sin progreso.

Clasificar los fallos, como mínimo, en:

- Error temporal de infraestructura: puede permitir un reintento limitado.
- Error de herramienta: evaluar si es recuperable.
- Error permanente de autorización o validación: detener el intento equivalente y explicar el bloqueo.
- Salida incompleta o inválida del modelo: permitir una recuperación acotada, reduciendo el alcance si corresponde.
- Falta de progreso o repetición: detener el ciclo en vez de seguir consumiendo recursos.

Un límite alcanzado no significa que el objetivo esté cumplido. Se guarda el progreso y el trabajo queda pausado o fallido según la causa.

## 9. Persistencia y tecnologías

- **PostgreSQL:** estado durable del trabajo y resultados/checkpoints.
- **Ollama:** inferencia local existente.
- **PydanticAI:** agente y ejecución de herramientas existentes, reutilizados donde encajen.
- **Mem0:** memoria personal de largo plazo; no sustituye el estado operativo de un trabajo.
- **Alice Core:** conserva la autoridad sobre identidad, conversaciones, herramientas y permisos.

No introducir Cognee, Neo4j, otro framework de agentes, otro almacén vectorial ni un motor de inferencia nuevo como parte de esta reconstrucción.

Antes de decidir nuevas tablas o migraciones, revisar si el esquema y las primitivas PostgreSQL existentes permiten un contrato limpio. No preservar una estructura antigua solo porque ya existe.

## 10. Límites de alcance e integración

- Alice normal debe permanecer intacta y seguir siendo la ruta predeterminada.
- `WORK_ENABLED = False` se mantiene mientras se diseña y construye el reemplazo.
- El sistema nuevo se integra mediante un límite/adaptador claro; no debe contaminar el flujo normal de conversación.
- No activar el sistema nuevo hasta que esté revisado y el usuario autorice su validación.
- No implementar concurrencia de varios trabajos, workers distribuidos, recuperación sofisticada, outbox universal o continuidad entre canales como requisitos iniciales. Evaluarlos solo si el uso real los exige.
- Desktop puede mostrar progreso si resulta útil. Telegram debe recibir el resultado final, sin mensajes de progreso.
- La respuesta de aceptación debe ser natural y contextual, generada por Alice; evitar mensajes fijos como «Estoy trabajando…».

## 11. Orden de trabajo

1. **Cerrar el contrato del ciclo de vida:** estados, transiciones y qué significa completar una unidad.
2. **Cerrar el contrato de datos:** qué se persiste por trabajo y por paso, y cómo se recupera el siguiente paso.
3. **Diseñar el contexto y el presupuesto:** qué recibe cada generación y cómo se aplican los límites.
4. **Diseñar el manejo de herramientas y errores:** permisos, errores permanentes, reintentos y detección de ciclos.
5. **Implementar el núcleo nuevo:** mínimo, aislado y sin activar la ruta de producción.
6. **Integrarlo con Alice Core:** conservar intacta la ruta normal y reutilizar las capacidades existentes.
7. **Revisar y validar por etapas:** el usuario ejecuta las comprobaciones en Debian; no afirmar que algo está validado solo por haber cambiado el repositorio.
8. **Activar únicamente con autorización expresa.**

## 12. Criterio de éxito

El nuevo sistema será aceptable cuando pueda completar un trabajo que no cabe de forma fiable en una sola generación, avanzando en unidades pequeñas, persistiendo cada resultado útil, usando contexto selectivo, respetando permisos y límites, evitando repeticiones inútiles y entregando una respuesta final basada en resultados verificables.

La conversación normal debe seguir respondiendo como antes, sin depender del nuevo sistema de trabajo.


## 13. Aprendizajes de otros agentes que adoptamos

No copiar sus arquitecturas completas. Adoptamos mecanismos concretos:

- **Hermes Agent:** compresión preventiva del contexto, límites de iteraciones y reintentos, cooldown ante fallos y protección contra ciclos.
- **OpenClaw:** separar transcript persistente del contexto activo; pruning/compaction controlados y checkpoints.
- **OpenJarvis:** seleccionar el proceso más sencillo suficiente y medir latencia, tokens y coste.
- **Letta:** separar historial, memoria de largo plazo y estado operativo; consolidar información útil sin confundir sus funciones.
- **OpenHands:** controlador externo al modelo, estado observable, límites de ejecución y detección de bloqueo/falta de progreso.

Estos aprendizajes también aplican al sistema de resúmenes. Su diseño y los problemas que debemos resolver están documentados en [Sistema de resúmenes de Alice](summary-system-rebuild.md). El resumidor no será una fase del Work Manager: será un servicio propio de contexto que compartirá principios de eficiencia, persistencia y control.
