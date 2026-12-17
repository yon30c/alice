# Sistema de resúmenes de Alice — revisión y reconstrucción

**Estado:** primera corrección de protección y reintentos aplicada en `main`; validación en el servidor pendiente.  
**Rama:** `main`  
**Relación:** componente de contexto conversacional, separado del Work Manager, pero parte esencial de la eficiencia global de Alice.

## 1. Por qué es una prioridad

Los resúmenes deben permitir que Alice conserve continuidad en conversaciones largas sin volver a enviar el historial completo al modelo. Si el sistema de resúmenes se atasca, falla repetidamente o produce resultados incompletos, no solo desperdicia inferencia: también perjudica la calidad del contexto que recibe Alice.

En el trabajo previo se observaron fallos relacionados con:

- Presupuesto de entrada excedido al construir resúmenes.
- Generaciones detenidas por límite de salida o resúmenes incompletos.
- Trabajos antiguos fallidos o supersedidos que podían complicar la cola.
- Conflictos al intentar mantener un solo trabajo activo de resumen por conversación.
- Estimaciones de tokens basadas en bytes/caracteres que no siempre representan el consumo real de Ollama.
- Posible gasto repetido de GPU en trabajos que no avanzan.

Estos antecedentes describen problemas observados durante el desarrollo. La primera revisión de `main` confirmó dos defectos estructurales: el resumidor llamaba a Ollama sin pasar por `InferenceGate`, y los trabajos fallidos podían reintentarse sin un límite definitivo.

## 2. Qué aprendemos de otros agentes

No vamos a copiar un framework completo. Tomamos ideas concretas que resuelven problemas reales:

- **OpenClaw — compaction/pruning:** separar el historial canónico del contexto enviado al modelo; compactar de forma controlada y conservar el transcript original.
- **Hermes Agent — compresión preventiva y protección contra fallos:** actuar antes de agotar el contexto, limitar intentos y evitar repetir indefinidamente una operación fallida.
- **Letta — memoria por niveles y mantenimiento:** distinguir historial, memoria duradera y estado operativo; conservar información útil y eliminar redundancia sin perder decisiones vigentes.
- **OpenHands — estado y detección de bloqueo:** tratar cada operación como trabajo observable con límites, errores explícitos y detección de falta de progreso.
- **OpenJarvis — elegir el proceso más simple y medir:** no ejecutar un resumen completo si basta una compactación pequeña; medir tokens, latencia y coste en lugar de adivinar.

La idea común es que el modelo no debe cargar con la responsabilidad de administrar su propio contexto. Alice Core decide qué conservar, qué resumir, cuándo hacerlo y cómo recuperarse.

## 3. Separaciones que debemos preservar

1. **Transcript canónico:** mensajes originales e inmutables. Nunca se reemplaza por un resumen.
2. **Resumen conversacional:** síntesis acumulativa de hechos, decisiones, estado y pendientes de una conversación.
3. **Memoria personal Mem0:** recuerdos duraderos que pueden ser útiles en distintas conversaciones.
4. **Estado de trabajo:** progreso y resultados de una tarea extensa gestionada por el Work Manager.

No mezclar estas cuatro fuentes ni convertir el resumen conversacional en una copia de todo el historial.

## 4. Comportamiento que queremos

- Resumir antes de que el contexto activo llegue a un límite peligroso.
- Mantener una ventana reciente de turnos completos sin resumir.
- Procesar rangos acotados y ordenados del transcript.
- Continuar desde el último resumen válido más el siguiente fragmento no cubierto.
- No resumir mensajes incompletos ni adivinar parejas de turnos.
- Mantener la cobertura exacta por secuencia para no omitir ni duplicar mensajes.
- Preservar decisiones confirmadas, restricciones, preferencias relevantes, estado actual, problemas verificados, pendientes e identificadores técnicos necesarios.
- Distinguir hechos de propuestas, inferencias y cuestiones sin resolver.
- Compactar resúmenes demasiado grandes sin cambiar el rango de transcript que cubren.
- Conservar siempre el resumen válido anterior y el transcript si una generación falla.
- No lanzar repetidamente el mismo trabajo fallido sin que haya cambiado la condición que lo bloqueó.
- Si el resumen no puede completarse ahora, Alice debe seguir teniendo una ruta segura: usar el último resumen válido y el contexto reciente que quepa, o aplazar la operación sin perder mensajes.

## 5. Ciclo de un trabajo de resumen

Flujo lógico propuesto:

1. **Medir:** calcular el tamaño del contexto que Alice necesitará, incluyendo instrucciones fijas, herramientas, resumen existente, turnos recientes y nuevo mensaje.
2. **Decidir:** determinar si hace falta resumir, compactar un resumen existente o si todavía cabe el contexto.
3. **Seleccionar:** elegir el fragmento más antiguo de turnos completos que debe salir de la ventana reciente y que cabe en el presupuesto real disponible.
4. **Generar:** producir una síntesis acumulativa usando el resumen válido anterior y únicamente el nuevo rango seleccionado.
5. **Validar:** comprobar que la generación terminó, que la estructura y cobertura son válidas y que no se excedió el presupuesto.
6. **Persistir atómicamente:** crear la nueva versión y completar el trabajo de cola en una transacción protegida contra concurrencia.
7. **Continuar o detener:** encolar el siguiente fragmento solo si todavía hace falta y el trabajo anterior avanzó; de lo contrario, registrar el bloqueo y aplicar espera/backoff.

Una compactación del resumen existente es distinta de resumir nuevos mensajes: conserva el mismo `covers_through_sequence` y no avanza la cobertura del transcript.

## 6. Presupuesto y medición

La estimación heurística actual basada en bytes UTF-8 sirve como protección inicial, pero no debe tratarse como medición exacta del tokenizador de MiMo/Ollama.

Debemos medir en el host, sin enviar contenido sensible a servicios externos:

- `prompt_eval_count` y `eval_count` reales de Ollama.
- Tamaño estimado y tamaño real del prompt.
- Tokens de salida y razón de finalización.
- Duración de carga, evaluación de prompt y generación.
- Longitud del resumen antes y después de compactar.
- Rango de secuencias y cantidad de turnos procesados.
- Número de intentos y resultado final de cada trabajo.

Los límites de entrada y salida deben dejar un margen explícito para instrucciones, resumen previo y respuesta. No basta con que el transcript por sí solo quepa.

## 7. Errores y recuperación

Clasificar al menos:

- **Temporal de infraestructura:** timeout, servicio ocupado o interrupción; reintento limitado con espera.
- **Presupuesto de entrada:** reducir el rango o el tamaño de los extractos; no repetir el mismo prompt.
- **Límite de salida:** reducir el alcance del fragmento o ajustar el objetivo de salida dentro de límites seguros.
- **Salida inválida/incompleta:** no persistirla; permitir una recuperación acotada y registrar el motivo.
- **Conflicto de concurrencia/versión:** releer el estado vigente y reconstruir el trabajo, no sobrescribir una versión más reciente.
- **Error permanente de datos/configuración:** detener y dejar diagnóstico, no reintentar indefinidamente.

Los trabajos fallidos deben tener una política explícita de reintento y supersesión. Un trabajo nuevo que cubre un rango más reciente no debe quedar bloqueado por un trabajo antiguo obsoleto. La unicidad de un trabajo activo debe resolverse transaccionalmente, no mediante reintentos ciegos.

Si no se puede resumir, jamás borrar transcript, adelantar `covers_through_sequence` ni reemplazar el resumen válido por una salida parcial.

## 8. Relación con el Work Manager

El Work Manager y el resumidor comparten principios de ejecución, no necesariamente el mismo ciclo de trabajo ni las mismas tablas.

Ideas reutilizables:

- Unidad acotada por generación.
- Estado persistido antes de avanzar.
- Contexto selectivo.
- Presupuestos aplicados fuera del modelo.
- Reintentos limitados y clasificados.
- Detección de falta de progreso.
- Recuperación sin repetir trabajo completado.

El resumen de conversación no debe ejecutarse como una fase del Work Manager. Es un servicio de contexto de Alice Core que puede usar las mismas reglas de eficiencia y protección.

## 9. Plan de resolución

1. Revisar el flujo real de encolado, claim, lease, generación, validación, commit y reintento en `alice/summaries.py` y `alice/conversations.py`.
2. Comparar los errores históricos con logs actuales del servidor; determinar cuáles siguen activos.
3. Integrar el resumidor con `InferenceGate`: usa la prioridad `BACKGROUND`, cede ante solicitudes interactivas y deja una pausa entre lotes. La generación tiene un timeout acotado; una generación ya iniciada no es preemptible, por lo que el timeout sigue siendo una cota importante de latencia.
4. Limitar cada trabajo a tres intentos. Al agotarlos, queda como `failed` con `summary_retry_exhausted`, sin bloquear nuevos trabajos ni volver a consumir GPU. Los trabajos con leases expirados y presupuesto agotado se liberan del estado `running`.
5. Eliminar el segundo intento inmediato cuando el modelo termina por límite de salida: no repetir el mismo prompt y presupuesto en la misma ejecución.
6. Usar valores predeterminados más conservadores para contexto, entrada, salida y timeout; los valores explícitos del entorno siguen prevaleciendo dentro de los límites de seguridad.
7. Comparar los metadatos de Ollama y tiempos reales con los logs del servidor; calibrar el estimador sin asumir que bytes equivalen a tokens.
8. Validar conversaciones cortas, largas, turnos grandes, resumen acumulativo, compactación, concurrencia, fallo de Ollama y recuperación.
9. Mantener los mensajes originales y el último resumen válido durante todas las pruebas.

## 10. Criterios de éxito

- Los resúmenes se generan solo cuando aportan valor para mantener el contexto dentro del presupuesto.
- Los trabajos procesan fragmentos completos y avanzan la cobertura sin huecos ni duplicados.
- No se consume GPU indefinidamente en trabajos fallidos o repetidos.
- Un fallo nunca destruye el resumen válido ni el transcript.
- El contexto resultante conserva decisiones, estado y pendientes relevantes.
- La compactación mantiene exactamente la cobertura anterior.
- El resumidor comparte el único slot local de inferencia, respeta la prioridad interactiva y limita la duración y cantidad de intentos de cada trabajo.
- La validación en el servidor confirma que la conversación normal sigue respondiendo durante actividad de resumen.
- Los resultados se pueden diagnosticar con métricas sin registrar prompts, mensajes ni datos privados.

**Regla principal:** resumir no es producir texto corto por producirlo; es mantener el contexto correcto, verificable y suficientemente pequeño para que Alice pueda seguir trabajando.
