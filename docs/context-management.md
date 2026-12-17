# Gestor de contexto de Alice

**Estado:** arquitectura aprobada para implementación progresiva. Todavía no desplegada ni validada en Debian.  
**Rama:** `main`

## Objetivo

Alice debe conservar continuidad en conversaciones largas sin enviar el historial completo al modelo y sin depender de una generación de resumen para poder responder. El transcript original es la fuente de verdad; el contexto activo es una selección temporal y reconstruible.

La responsabilidad de administrar el contexto pertenece a Alice Core, no al modelo.

## Principios no negociables

1. **El transcript es inmutable.** Los mensajes originales nunca se sustituyen, eliminan ni reescriben por una compactación.
2. **El contexto es una vista.** Se construye de nuevo para cada petición a partir de fuentes persistentes.
3. **Fallar el mantenimiento no bloquea el chat.** Si una compactación falla, Alice usa el último checkpoint válido y los turnos recientes que quepan. No exige que el usuario espere a que un resumidor termine.
4. **No resumir por rutina.** Primero se selecciona y poda información que no aporta valor; solo se invoca el modelo cuando hace falta una síntesis.
5. **Recuperación bajo demanda.** El historial antiguo se consulta mediante la búsqueda existente cuando la conversación lo requiere; no se carga completo por defecto.
6. **Separación de fuentes.** Transcript, checkpoint conversacional, Mem0 y estado de trabajos son cosas distintas.
7. **No inventar trazas.** Un mensaje del asistente que afirma haber usado una herramienta no demuestra por sí solo que la herramienta se ejecutó o tuvo éxito.

## Fuentes de información

| Fuente | Contenido | Autoridad |
|---|---|---|
| Transcript PostgreSQL | Mensajes originales, orden y estado de cada petición | Fuente canónica |
| Checkpoint conversacional | Síntesis de segmentos antiguos y cobertura por secuencia | Derivado; nunca sustituye el transcript |
| Mem0 | Preferencias y conocimiento duradero entre conversaciones | Memoria personal; no representa el estado de esta conversación |
| Estado de trabajo | Objetivos, resultados, progreso y checkpoints de trabajos | Fuente operativa del trabajo |
| Historial FTS | Mensajes antiguos recuperados por consulta | Evidencia literal con secuencia y fecha |

Las trazas estructuradas de herramientas solo podrán añadirse cuando Alice persista realmente eventos de ejecución. Hasta entonces, el gestor distinguirá los resultados confirmados por la aplicación de las afirmaciones textuales del modelo.

## Construcción del contexto activo

Para cada turno, Alice construye un presupuesto desde el límite real reservado al prompt del agente. El presupuesto debe contemplar instrucciones, esquemas de herramientas, mensaje actual y margen de seguridad; no se debe asignar todo el espacio disponible al transcript.

Orden de inclusión:

1. Instrucciones del agente y definiciones de herramientas (reserva fija de Alice Core).
2. Mensaje actual completo.
3. Ventana reciente de turnos completos, en orden cronológico.
4. Checkpoint conversacional válido, si cabe.
5. Estado de trabajo activo estrictamente necesario.
6. Extractos recuperados del historial, solo cuando una consulta los solicite y exista presupuesto.

El mensaje actual nunca se trunca silenciosamente. Si por sí solo supera el presupuesto admitido, Alice devuelve un error explícito y no inicia generaciones de mantenimiento repetidas.

Los turnos se incluyen completos: petición del usuario y respuesta final correspondiente. No se cortan parejas ni se confunden mensajes de progreso con respuestas finales. Los turnos incompletos se conservan en el transcript y se tratan según su estado, pero no se incorporan a un checkpoint como si hubieran terminado.

## Poda antes de compresión

La poda es una operación determinista y no utiliza GPU. Puede retirar de la vista activa contenido de bajo valor cuando exista una representación persistente y segura:

- resultados de herramientas antiguos que ya no sean necesarios;
- mensajes de progreso redundantes;
- duplicados demostrables;
- referencias de trabajo ya completado que no aporten al turno actual.

No se elimina nada del transcript canónico. No se podan mensajes del usuario ni respuestas finales solo porque sean antiguos. No se supone que existan eventos de herramientas si el sistema no los guarda.

## Checkpoints y compactación

Un checkpoint cubre un rango continuo del transcript hasta una secuencia exacta. Se genera usando el checkpoint anterior y un fragmento acotado de turnos completos no cubiertos.

Reglas:

- procesar el rango más antiguo pendiente primero;
- mantener una ventana reciente sin compactar;
- guardar la versión nueva de forma atómica;
- avanzar la cobertura únicamente cuando la generación fue validada y persistida;
- conservar todas las versiones previas y el transcript;
- compactar un checkpoint grande como operación separada, sin cambiar su cobertura;
- nunca pedir al modelo que vuelva a procesar todo el historial acumulado;
- ante salida truncada, reducir el fragmento o dividirlo; no repetir el mismo prompt;
- limitar intentos y detener definitivamente los errores permanentes;
- un trabajo fallido no bloquea el chat ni provoca reintentos automáticos infinitos.

La salida debe preservar hechos, decisiones, restricciones, estado, pendientes, identificadores técnicos y su grado de certeza. Debe distinguir `confirmed`, `reported`, `hypothesis`, `unverified`, `failed` y `resolved` cuando corresponda. Las afirmaciones importantes deben conservar referencias a secuencias de origen cuando sea viable.

## Recuperación del historial

Alice ya dispone de búsqueda FTS en PostgreSQL. El gestor debe reutilizarla, no introducir otra base de datos ni un framework de memoria adicional.

Cuando el usuario haga referencia a algo antiguo, el agente puede consultar el historial. Los resultados recuperados deben incluir secuencia/fecha y presentarse como evidencia histórica, no como hechos actuales automáticamente. Si hay contradicciones, Alice debe señalar la discrepancia y preferir el estado más reciente confirmado, sin borrar la evidencia anterior.

## Fallos y degradación segura

- Checkpoint válido disponible: utilizarlo junto con la ventana reciente.
- Checkpoint ausente: utilizar solo la ventana reciente y permitir recuperación FTS.
- Compactación en curso: no bloquear la conversación.
- Timeout, Ollama ocupado o interrupción: registrar el fallo y aplicar espera limitada.
- Límite de entrada: reducir el rango de mensajes; no repetir el mismo prompt.
- Límite de salida: dividir el rango en fragmentos menores.
- Salida inválida: no persistir ni avanzar cobertura.
- Conflicto de versión: releer el checkpoint actual y reconstruir el trabajo.
- Presupuesto insuficiente incluso después de poda: responder con un error claro, sin lanzar un bucle de compactación.

Los logs pueden registrar contadores, secuencias, tokens, duración, tipo de error y resultado. No deben registrar prompts, mensajes, secretos ni contenido privado.

## Implementación por etapas

### Etapa 1 — contexto seguro sin dependencia del resumidor

- Reemplazar el comportamiento que responde HTTP 503 solo porque hay historial antiguo por una selección determinista de turnos recientes que quepan.
- Mantener el mensaje actual completo y las instrucciones/herramientas dentro del presupuesto.
- Usar el último checkpoint válido si cabe; si no cabe, no iniciar una compactación síncrona que bloquee la respuesta.
- Mantener el transcript completo y la búsqueda FTS.
- Dejar la compactación existente aislada del camino crítico de conversación.

### Etapa 2 — poda determinista

- Identificar qué mensajes/eventos pueden excluirse de la vista activa sin perder información canónica.
- No inventar ni inferir tool traces.
- Añadir poda solo para tipos de mensajes cuya semántica esté definida y almacenada.

### Etapa 3 — checkpoints incrementales robustos

- Sustituir el resumidor acumulativo actual por fragmentos pequeños y checkpoints con cobertura exacta.
- Adaptar el tamaño de fragmento después de errores de entrada/salida.
- Validar y persistir de forma atómica.
- Eliminar los caminos de compactación síncrona desde la petición interactiva.

### Etapa 4 — recuperación y memoria

- Mejorar la recuperación FTS con citas internas a secuencias/fechas.
- Integrar Mem0 solo para conocimiento duradero, no como espejo del transcript.
- Considerar consolidación diferida de aprendizajes útiles, sin exigirla para completar un turno.

### Etapa 5 — observabilidad y validación

- Medir tokens reales de Ollama, latencia, tamaño de contexto, cobertura, errores y número de generaciones.
- Validar conversación normal con checkpoints ausentes, antiguos, grandes, fallidos y durante compactación.
- El usuario ejecuta la validación en Debian; no afirmar éxito de runtime por cambios en GitHub.

## Fuera de alcance

- No instalar Letta, OpenClaw, Hermes, OpenHands u OpenJarvis dentro de Alice.
- No añadir otra base de datos, vector store ni framework de agentes.
- No cambiar Ollama ni aumentar el contexto como primera solución.
- No modificar Mem0 como parte de la primera etapa.
- No cambiar el comportamiento de Alice normal ni activar Work Manager.
- No borrar ni reescribir historiales existentes.

## Criterio principal de éxito

Una conversación debe seguir respondiendo aunque no exista un checkpoint, aunque el checkpoint sea demasiado grande o aunque Ollama falle al generar uno. El contexto enviado debe ser pequeño, suficiente y reconstruible; el transcript original debe permanecer intacto.
## Estado de implementación en `main`

- El ensamblador del prompt ya no ejecuta generación ni compactación de resúmenes. Selecciona turnos recientes completos dentro del presupuesto y puede omitir el checkpoint si no cabe.
- La consulta de turnos recientes limita por número de peticiones, no por número bruto de mensajes; así no corta una pareja usuario/respuesta al alcanzar el límite SQL.
- El historial antiguo permanece en PostgreSQL y sigue disponible para recuperación. No se ha añadido otra base de datos ni framework.
- La creación y compactación automática de checkpoints siguen pendientes. El resumidor actual todavía mantiene su flujo incremental heredado y no se considera validado bajo esta arquitectura.
- Los cambios en GitHub no equivalen a despliegue ni a validación de runtime.
