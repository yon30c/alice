# Diagnóstico y optimización del contexto del agente

**Fecha de referencia:** 9 de diciembre de 2026  
**Área:** agente persistente e integración con Nextcloud Calendar/Tasks.

## Problema

Al pedir a Alice un resumen de los eventos de la semana, la respuesta terminaba incompleta. El diagnóstico identificó consultas redundantes, rangos temporales incorrectos, resultados de Nextcloud demasiado extensos y respuestas truncadas por el límite de contexto del modelo.

## Cambios implementados

### Contexto temporal semanal

`_current_local_time_context()` proporciona la fecha y hora local autoritativa y el intervalo semanal exacto: lunes a las 00:00 hasta el lunes siguiente a las 00:00, con intervalo semiabierto `[inicio, fin)`. Esto incluye todo el domingo y evita que el modelo tenga que inferir los límites de la semana.

### Resultados compactos de Nextcloud

Los serializadores `_event_data()` y `_task_data()` permiten omitir descripciones e identificadores opcionales.

Las herramientas `list_calendar_events` y `list_nextcloud_tasks` usan por defecto:

- `include_descriptions=False`
- `include_identifiers=False`

Alice puede solicitar descripciones o identificadores expresamente cuando necesita detalles o identificar un recurso para una operación. Los serializadores y operaciones que requieren los datos completos mantienen esa capacidad.

### Detección de respuestas truncadas

Se añadió `_last_model_finish_reason(messages)` para inspeccionar el motivo de finalización de la última respuesta del modelo.

Si el motivo es `length`, el turno se trata como incompleto y no se guarda ni presenta el fragmento como una respuesta exitosa. La comprobación se aplica tanto al flujo normal como al streaming.

### Trazas y caché por turno

La instrumentación registra métricas sin almacenar el contenido privado de los mensajes:

- Tokens de entrada y salida, solicitudes y llamadas a herramientas.
- Tokens de entrada por ronda y `finish_reason`.
- Duración de herramientas, cantidad de resultados y tamaño JSON serializado.
- Huella de argumentos, rango temporal y detección de consultas duplicadas.

Las consultas exactas de calendario y tareas pueden reutilizarse dentro del mismo turno; las mutaciones invalidan la caché.

## Experimentos y resultados

### Contexto de 8.192 tokens: respuesta truncada

Una ejecución compactada registró:

| Métrica | Resultado |
|---|---:|
| Tokens de entrada acumulados | 20.562 |
| Tokens de salida acumulados | 803 |
| Solicitudes al modelo | 3 |
| Llamadas a herramientas | 2 |
| Entrada máxima de una ronda | 8.102 |
| Eventos devueltos | 12 |
| Tamaño del resultado de calendario | 5.162 bytes |
| Última ronda | `length` |

En una prueba posterior, con una sola consulta semanal correcta, la última ronda alcanzó 8.119 tokens de entrada y terminó también con `length`. Esto confirmó que corregir las consultas y compactar el payload no bastaba para completar la respuesta dentro del contexto de 8K.

### Contexto de 16.384 tokens: respuesta completa

Se configuró Alice con `ALICE_AGENT_CONTEXT_TOKENS=16384` y Ollama con `OLLAMA_CONTEXT_LENGTH=16384`. Se conservaron los demás límites y reservas:

- `ALICE_AGENT_MAX_TOKENS=2048`
- `ALICE_AGENT_FIXED_PROMPT_RESERVE_TOKENS=4096`
- `ALICE_AGENT_CONTEXT_SAFETY_TOKENS=512`

La prueba produjo:

| Métrica | Resultado |
|---|---:|
| Tokens de entrada acumulados | 11.302 |
| Tokens de salida acumulados | 818 |
| Solicitudes al modelo | 2 |
| Llamadas a herramientas | 1 |
| Entrada máxima de una ronda | 6.251 |
| Eventos devueltos | 13 |
| Tamaño del resultado de calendario | 2.135 bytes |
| Última ronda | `stop` |
| Finalización del turno | `completed` |

Detalle por ronda:

| Ronda | Entrada | Salida | Finalización |
|---|---:|---:|---|
| 1 | 5.051 | 235 | `tool_call` |
| 2 | 6.251 | 583 | `stop` |

El resultado de calendario pasó de 5.644 bytes en la prueba truncada anterior a 2.135 bytes: una reducción aproximada del 62,2 %. La diferencia de entrada entre las rondas de la ejecución completa fue de 1.200 tokens. Esa diferencia incluye el contexto de la segunda solicitud; no puede atribuirse exclusivamente al resultado de Nextcloud con las métricas actuales.

Alice generó el resumen del lunes 7 al domingo 13 de diciembre, enumeró los 13 eventos y terminó la respuesta correctamente.

## Hardware y ejecución

La ejecución de 16K se verificó con:

- Modelo Ollama: `mimo-v2.6:latest`.
- GPU: NVIDIA GeForce RTX 3060 de 12 GB.
- Contexto de Ollama: 16.384 tokens.
- Procesamiento informado por `ollama ps`: 100 % GPU.
- Memoria GPU utilizada durante la comprobación: 6.894 MiB.
- Temperatura observada: 47 °C.

No se observó descarga del modelo a CPU en esta configuración.

## Observación sobre el conteo de estados

La respuesta de prueba afirmó que había 13 eventos, con 11 confirmados y 1 cancelado. Esas categorías suman 12, por lo que queda una inconsistencia de conteo o clasificación pendiente de revisar. No debe asumirse que todos los eventos pertenecen únicamente a esas dos categorías.

## Próximo trabajo: desglose del consumo de contexto

**Pendiente; todavía no implementado.**

Las métricas actuales muestran el consumo total por ronda, pero no cuánto corresponde a cada componente. La siguiente investigación debe medir, cuando sea posible:

1. Instrucciones del sistema y prompt dinámico.
2. Definiciones y esquemas de herramientas.
3. Historial previo de conversación.
4. Mensajes de llamadas a herramientas.
5. Resultados devueltos por las herramientas.
6. Mensajes y respuesta de la ronda actual.

El objetivo es identificar qué componente provoca el crecimiento del contexto y optimizarlo con evidencia. No se debe asumir que Nextcloud es el único responsable ni seguir aumentando el contexto o compactando datos a ciegas.

## Estado

- [x] Corregir los límites del intervalo semanal.
- [x] Reducir consultas redundantes en el escenario probado.
- [x] Compactar resultados de calendario y tareas.
- [x] Permitir recuperar descripciones e identificadores bajo demanda.
- [x] Detectar respuestas truncadas.
- [x] Completar una prueba de resumen semanal con contexto de 16K.
- [x] Verificar que el modelo permanezca al 100 % en GPU.
- [ ] Medir el consumo de contexto por componente.
- [ ] Revisar la inconsistencia en el conteo de estados de eventos.

**Conclusión:** el escenario de resumen semanal quedó completado en la configuración probada de 16K. La siguiente etapa es medir el consumo por componente antes de realizar nuevas optimizaciones.

Esta documentación registra los resultados observados; no implica que se hayan ejecutado pruebas adicionales ni que se haya validado cada escenario de uso.
