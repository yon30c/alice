# Validación manual de Alice Desktop

Estado: la prueba de humo del endpoint STT pasó en Debian el 7 de diciembre de 2026 y el CLI Phonon fue validado independientemente. El endpoint TTS integrado del Gateway y la aplicación Tkinter en Windows todavía requieren validación por el usuario. No se ejecutan pruebas automatizadas durante los cambios del repositorio.

## 1. Actualizar el cliente en Windows

Desde la carpeta local del repositorio, abre PowerShell y revisa primero el estado:

```powershell
git status --short --branch
```

Si hay cambios locales sin guardar, no continúes con el pull hasta revisarlos. Si el árbol está limpio:

```powershell
git switch main
git pull --ff-only origin main
```

## 2. Preparar e iniciar

Abre PowerShell dentro de `alice-desktop`:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\Preparar Alice.ps1"
```

El preparador usa Python 3.13 de 64 bits, comprueba Tkinter y prepara el entorno virtual local con `sounddevice`. No instala ni modifica componentes en Debian.

Después inicia con doble clic en `Iniciar Alice.cmd` o desde PowerShell:

```powershell
.\Iniciar Alice.cmd
```

## 3. Configurar el Gateway

En **Ajustes**:

1. En la misma red LAN, usa `http://10.0.0.81:8000`. Si el PC está conectado por Tailscale y no está en la LAN, usa la dirección Tailscale del servidor.
2. Introduce la API key Bearer configurada en el servidor. No la pegues en chats, capturas ni registros.
3. Pulsa **Probar conexión**. Debe confirmar acceso al Gateway, autenticación y almacenamiento de conversaciones.
4. Selecciona inicialmente los dispositivos predeterminados de Windows.
5. Pulsa **Guardar conexión y preferencias**.

La URL y las preferencias se guardan localmente. La API key permanece solo en memoria durante la sesión.

## 4. Validación de chat y persistencia

1. Envía un mensaje escrito sencillo, por ejemplo: `Hola Alice. Confirma que recibes mis mensajes desde el escritorio.`
2. Comprueba que aparecen los fragmentos de respuesta progresivamente y que la ventana sigue respondiendo.
3. Cierra Alice normalmente y vuelve a abrirla.
4. Comprueba que restaura el historial de esa conversación desde el Gateway.
5. Crea una conversación nueva y verifica que aparece en el panel lateral después del primer turno.
6. Cambia entre dos conversaciones y comprueba que cada transcript corresponde a la conversación seleccionada.

## 5. Validación de voz

1. En Ajustes, confirma que está activada la lectura en voz alta.
2. Mantén pulsado **Mantener para hablar** durante una frase de varios segundos.
3. Suelta el botón. Alice debe mostrar **Reconociendo voz en Debian…** y después colocar la transcripción en el cuadro de escritura.
4. Revisa y corrige el texto si es necesario. La transcripción no debe enviarse automáticamente.
5. Pulsa **Enviar**. Alice debe responder por el chat y reproducir la respuesta con Phonon usando la voz seleccionada en Ajustes.
6. Pulsa **Detener voz** durante la reproducción. El audio debe detenerse sin borrar la respuesta escrita.
7. Repite una captura breve y comprueba que el micrófono vuelve a estar disponible.

## 6. Normalización de voz

La síntesis del Gateway aplica `alice/tts_text.py` únicamente a la copia que se envía a Phonon. El texto original de Alice no se modifica en el transcript ni en la interfaz.

La normalización contempla formato Markdown, enlaces, emojis, números, fechas día/mes/año, horas, monedas (incluidos RD$ y USD), porcentajes, unidades, abreviaturas y siglas configurables. Después divide el texto en fragmentos breves para sintetizarlos en orden.

Validación manual:

1. Solicita una respuesta que incluya una fecha como `05/12/2026`, una hora como `3:30 pm`, un importe `RD$1,500.50` y una medida `8 GB`.
2. Comprueba que la voz pronuncia esos elementos de forma natural.
3. Comprueba que el texto visible conserva exactamente el formato original, sin convertirlo a palabras.
4. Solicita una respuesta larga y verifica que la reproducción mantiene el orden de las frases.

## 7. Interrupción y recuperación

1. Envía una pregunta que genere una respuesta relativamente larga.
2. Pulsa **Interrumpir** o **Escape** durante la generación.
3. Comprueba que se detiene el flujo y aparece la opción **Reintentar**.
4. Pulsa **Reintentar**. El cliente debe reutilizar el mismo `request_id` del turno pendiente, sin duplicar el mensaje del usuario.
5. Durante una reproducción Phonon, vuelve a probar **Detener voz** y **Escape**. La respuesta textual debe permanecer en el transcript.

## 8. Si algo falla

Anota el paso exacto, el mensaje visible de Alice y si el problema ocurrió en chat, captura, STT o TTS. No compartas la API key ni archivos de audio privados.

En Debian, consulta los registros recientes:

```bash
sudo journalctl -u alice.service --since "5 minutes ago" --no-pager
```

Para problemas de CUDA/VRAM:

```bash
nvidia-smi
```

No cambies los modelos, los permisos de systemd ni la configuración de GPU como parte de esta validación. Primero revisaremos el error concreto.

## Criterios de aceptación

- [ ] La aplicación inicia y permanece interactiva.
- [ ] La conexión autenticada con el Gateway es correcta.
- [ ] El chat transmite respuestas y restaura el historial.
- [ ] El panel lateral cambia entre conversaciones sin mezclar historiales.
- [ ] Push-to-talk captura audio y recibe transcripción en español.
- [ ] La transcripción requiere confirmación manual antes de enviarse.
- [ ] La respuesta se reproduce con Phonon desde Debian.
- [ ] La voz normaliza fechas, horas, importes, unidades, números y siglas sin modificar el texto visible.
- [ ] Las respuestas largas se sintetizan en fragmentos ordenados.
- [ ] Interrumpir chat y audio funciona sin perder el turno o la respuesta ya confirmada.
- [ ] Reintentar conserva el mismo `request_id`.
