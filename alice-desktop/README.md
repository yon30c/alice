undefined

## Restauración del historial

Al abrirse, Alice Desktop consulta el transcript paginado en `GET /v1/chat/completions`, usando el UUID local de la conversación. La lectura comparte la ruta del recurso de chat existente y devuelve mensajes en orden de secuencia con su `request_id` y estado, lo que permite reintentar un turno interrumpido con la misma clave idempotente; no crea una API de conversaciones separada. Si el último turno quedó en estado `processing` o `failed`, el cliente lo recupera y bloquea nuevos envíos hasta reintentarlo o iniciar otra conversación. El texto del historial permanece en PostgreSQL y no se copia a las preferencias locales. El UUID se guarda antes del primer envío para permitir recuperar una conversación aunque la ventana se cierre mientras la solicitud está en curso.

La restauración requiere que `ALICE_CONVERSATIONS_DATABASE_URL` esté configurada y que la migración de conversaciones esté aplicada en el servidor. El cambio está implementado en el repositorio, pero no se ha validado contra Debian.
