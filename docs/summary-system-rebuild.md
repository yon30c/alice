# Sistema de resúmenes de Alice — documento histórico

**Estado:** documento histórico. El sistema incremental descrito aquí fue retirado y sustituido por alice-context-engine con checkpoints semánticos; no usarlo como especificación del runtime actual.

**Estado:** sustituido por el gestor de contexto. Se conserva como registro del diseño anterior y de sus fallos; no debe utilizarse como especificación de la implementación nueva.

La arquitectura vigente está en [Gestor de contexto de Alice](context-management.md).

El resumidor acumulativo anterior, sus límites, su cola y sus operaciones de compactación son referencia histórica. No se seguirá ampliando ese diseño. La nueva implementación separa selección de contexto, poda determinista, checkpoints incrementales y recuperación bajo demanda. El transcript PostgreSQL permanece como fuente canónica y ninguna operación de mantenimiento puede bloquear una respuesta conversacional.

