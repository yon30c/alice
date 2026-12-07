# Bender · Voz y memoria 1.1

Compañero de escritorio para Windows 11, con interfaz oscura cian y violeta,
núcleo abstracto de partículas animadas, chat y voz local.
El modelo actual es **gemma4:e2b mediante Ollama**, en este ordenador o en tu
servidor Debian `10.0.0.81:11434`, según lo elegido en Ajustes.
No necesita clave de OpenAI ni saldo de API para conversar en modo local.

## Abrir y conversar

Haz doble clic en **Iniciar Bender.cmd**. El núcleo ocupa la pantalla principal.
**◉** o **F8** inicia la conversación por voz; **▤** abre el chat lateral,
conservando historial y borrador al ocultarlo. En el chat, Enter envía y
Mayús+Enter añade una línea. **☰** abre las herramientas: agenda, datos,
núcleos, audio, ajustes, nueva charla y dictado manual. Pasa el ratón sobre
un icono para ver su función. **■** detiene la respuesta hablada.

El saludo y todas las respuestas de Bender las redacta la IA. Los estados y
los errores de conexión son información de la interfaz. El modelo y el estado
de memoria se pueden consultar en el panel de chat.

Ollama debe estar ejecutándose y el modelo debe estar descargado en el destino
seleccionado. `gemma4:e2b` ya está disponible en el servidor.
En otro equipo instala Ollama desde https://ollama.com y descarga ese modelo.
La primera respuesta puede tardar mientras carga; el archivo del modelo no
se incluye dentro del ZIP de Bender.

El lanzador utiliza el Python incluido con Codex cuando está disponible.
En otro equipo instala Python 3.10 o posterior para Windows con Tkinter.
El núcleo animado se dibuja con Tkinter, sin imágenes descargadas ni GPU.
Cambia su movimiento al escuchar, pensar y hablar; la animación representa
el estado, no un análisis del volumen de audio. En Ajustes puedes elegir
**Núcleo de partículas** o **Imagen personalizada**; Pillow es opcional para
mejorar el escalado de imágenes PNG.

Abre **☰ → Cambiar núcleo** para comparar tres diseños originales:

- **Resonancia:** dos velos de partículas cian y violeta, núcleo blanco y órbitas inclinadas; inspirado en la referencia visual.
- **Canalla:** placas y anillos metálicos, mirada ámbar asimétrica y movimiento pausado, inspirado en la personalidad socarrona de Bender.
- **Umbral:** una cinta luminosa entrelazada que gira en tres dimensiones, en blanco, rosa y tonos fríos; diseño libre.

El comparador permite probar En espera, Pensando, Escuchando y Hablando.
**Usar [nombre]** aplica y guarda la elección al instante; voz, modelo y datos
se conservan. También puedes elegir el diseño en **Ajustes → Diseño del núcleo**.
El comparador pausa el dibujo del avatar principal mientras está abierto para
evitar trabajo duplicado. Los diseños no requieren GPU ni servicios externos.
Junto a Bender encontrarás `Bender-tres-nucleos.png`, una comparativa,
`Bender-tres-nucleos.html` y tres GIF con vistas previas animadas.

## Respuestas desde la IA

Las consultas de hora, fecha, recuerdos, notas, pendientes y agenda se resuelven
primero con datos reales y operaciones verificadas. Después, el resultado se
entrega a Gemma para que redacte la respuesta con la personalidad de Bender.
La IA no decide qué escribir o borrar por su cuenta. Los avisos de citas
aparecen como datos verificables de inmediato; su explicación y lectura por voz
también se redactan mediante la IA.

Si una acción se completó pero la IA no pudo responder, verás un aviso con el
resultado de la aplicación. Reenviar exactamente ese mismo mensaje en esa
sesión solicita otra vez la redacción, sin repetir la acción. Nueva charla
descarta esa redacción pendiente. Las respuestas requieren que la IA esté
disponible; no hay frases pregrabadas que simulen una respuesta de Bender.

## Hablar con Bender

En este ordenador ya están preparadas las bibliotecas y los modelos de voz.
Se usa Whisper Base en CPU para reconocer español y Piper con la voz
`es_MX-ald-medium` para leer respuestas. Es una voz sintética de prueba;
no es la voz del actor de Bender.

En **Audio** puedes elegir **Natural**, **Robot grave** o **Canalla grave**.
El estilo inicial **Canalla grave** baja más el tono y añade aspereza suave,
con menos efecto metálico. Su personalidad usa humor seco, picardía y
fanfarronería de vago entrañable. El timbre se modifica con efectos locales;
la entonación expresiva sigue limitada por la voz base de Piper.
**Probar voz** guarda el ajuste y reproduce una frase breve.
La muestra `bender-voz-canalla-v1.wav`, junto a la carpeta Bender, permite
escuchar el resultado sin abrir el micrófono.

El ritmo inicial es **1.15**, un poco más rápido que el anterior. En **Audio**
puedes ajustar **Velocidad de voz** entre 0.90 y 1.35; 1.00 recupera el ritmo
anterior. Bender prepara las siguientes frases mientras reproduce la actual
para reducir las esperas entre ellas, manteniendo un búfer pequeño y el botón
Detener voz. La muestra `bender-voz-fluida-v1.wav` usa el ritmo 1.15.

1. Pulsa **◉** o **F8** y espera **Escuchando**.
2. Habla y deja una pausa de aproximadamente 1,35 segundos al terminar.
3. Bender transcribe, envía y procesa la frase automáticamente, sin tocar el chat.
4. Responde por voz y vuelve a escuchar al terminar su respuesta.
5. Di **deja de escuchar** o **pausa la voz**, o pulsa pausa, F8 o Escape, para terminar.

El micrófono se cierra mientras Bender habla o piensa. Para interrumpir una
respuesta en curso usa **■**, Escape o el botón de pausa; las órdenes habladas
se reciben durante los turnos de escucha. No hay palabra de activación
permanente y el micrófono no se abre al iniciar la aplicación. Tras 12 segundos
sin voz, espera brevemente y abre otro turno; cada turno admite hasta 30 segundos.
Un error de audio o de respuesta detiene la sesión para revisar el problema.

Ejemplos de órdenes habladas:

- «Qué tengo en mi agenda», «qué hora es», «mis notas», «mis pendientes».
- «Anota que quiero probar otro avatar».
- «Crea una nota para Bender que diga revisar el micrófono».
- «Agrega un pendiente que diga revisar el diseño».
- «Completa el pendiente número tres» o «borra la nota número cinco».
- «Agenda una cita para mañana a las seis y media de la tarde para revisar Bender».
- «Agenda una cita para el veinte de octubre a las nueve de la mañana para el dentista y avísame treinta minutos antes».
- «Reprograma la cita número tres para mañana a las siete de la tarde».
- «Recuerda que prefiero respuestas breves» u «olvida el recuerdo número tres».
- «Cambia el núcleo a Canalla», «habla más rápido», «usa la voz Canalla grave».
- «Abre el chat», «cierra el chat», «abre ajustes», «abre mis datos», «cierra el panel».
- «Entendido» confirma un recordatorio visible. «Ayuda de voz» explica estas órdenes.

Usa los números reales de cada entrada. Puedes decir horas de 24 horas o
indicar mañana, tarde o noche. Una fecha sin año que ya haya pasado se
interpreta como su próxima aparición. Las acciones se ejecutan con las
herramientas verificadas de Bender; todavía no controla programas ni archivos del PC.

**☰ → Dictar al chat** conserva el dictado manual: graba hasta 20 segundos,
deja el texto como borrador y espera que lo revises y pulses Enviar.
**☰ → Audio** permite cambiar el micrófono; Realtek sigue seleccionado.
La salida usa el dispositivo predeterminado de Windows.

El audio se procesa en memoria y no se guarda en disco ni se envía a OpenAI.
Si eliges GPT, sí se envían al modelo el texto reconocido y los resultados de
las herramientas. En conversación por voz, el envío es automático; en dictado
manual, ocurre al pulsar Enviar.

La primera transcripción o respuesta hablada puede tardar varios segundos
por la carga de los modelos. El chat sigue disponible si el audio falla.
Por ahora los mensajes largos se leen parcialmente; el texto completo sigue
visible en la conversación. Los bloques de código no se leen literalmente.

En otro ordenador, usa **Preparar voz.cmd** una vez con conexión a Internet.
Descarga bibliotecas en `vendor/` y modelos en `models/`, dentro de Bender.
La aplicación normal no descarga nada al activar el micrófono. Los modelos
y bibliotecas de voz no están incluidos en el ZIP de código fuente.

## Reloj, calendario y agenda

El reloj visible usa la fecha, hora y zona horaria configuradas en Windows;
se actualiza cada segundo. **Qué hora es** y **Qué día es hoy** obtienen los
datos del PC y Gemma redacta la respuesta. En cada consulta normal, Gemma
recibe una lectura nueva del reloj para interpretar hoy y mañana. La hora
citada en una respuesta corresponde al momento de la consulta.

Abre **☰ → Agenda / calendario**, o la agenda desde **Mis datos**.
Puedes cambiar de mes, seleccionar un día y consultar sus citas, incluidas
las completadas y canceladas. Para crear una cita, elige el día, escribe la
hora en formato de 24 horas, el motivo y los minutos de antelación; pulsa
**Guardar cita**. Las acciones de la lista afectan solo a la cita seleccionada.
También puedes usar el chat:

Puedes preguntar directamente **¿Qué tengo en mi agenda?**, **¿Qué tengo hoy?**,
**¿Tengo algo mañana?** o **Bender, dime qué tengo en mi agenda para mañana**.
Bender consulta las citas guardadas y Gemma responde con el resultado, sin
pedirte otra orden. Sin un día concreto consulta todas las citas pendientes;
con hoy o mañana limita la consulta a ese día. Estas preguntas no modifican citas.

| Orden | Resultado |
| --- | --- |
| `Agenda cita mañana a las 18:30: Revisar Bender` | Guarda una cita y avisa 15 minutos antes |
| `Agenda cita 2026-12-10 a las 09:00 avisar 30 min antes: Dentista` | Usa fecha y antelación explícitas |
| `Recuérdame mañana a las 18:30: Revisar Bender` | También crea una cita |
| `Mi agenda` | Lista las citas pendientes, incluidas las atrasadas |
| `Agenda de hoy` / `Agenda de mañana` | Consulta las citas pendientes de ese día |
| `Agenda del 2026-12-10` | Consulta un día concreto |
| `Reprograma cita #3 mañana a las 19:00 avisar 10 min antes` | Cambia la hora y prepara un aviso nuevo |
| `Completa cita #3` / `Cancela cita #3` | Retira esa cita de los avisos pendientes |
| `Ver citas completadas` / `Ver citas canceladas` | Consulta su historial |
| `Elimina cita #3` | Borra esa cita por su número |
| `Ayuda agenda` | Muestra estas órdenes |

Usa los números reales de las citas. Deben tener fecha futura; la antelación
admite de 0 a 10.080 minutos. La hora se guarda como un instante UTC en Debian
y se muestra según la zona del PC. Se rechazan horas inexistentes o ambiguas
en cambios de horario. Si cambias la zona de Windows, verás las citas convertidas
a esa zona; no se cambia el instante original.

La aplicación comprueba los avisos aproximadamente cada 15 segundos, sin usar
el modelo para decidir si toca avisar. Muestra una ventana y los datos de la
cita en el chat; la explicación de Gemma se lee si **Leer
respuestas** está activo. La lectura espera a que termine una conversación o
grabación en curso. **Entendido**, o cerrar la ventana de aviso, confirma su
recepción en Debian; la cita sigue pendiente hasta completarla o cancelarla.

**Bender debe permanecer abierto, aunque esté minimizado, y el PC debe estar
activo y conectado al servidor.** Cerrar Bender detiene las comprobaciones;
no se instala ningún servicio en segundo plano. Al abrirlo o recuperar la
conexión se muestran avisos vencidos que todavía no hayas confirmado.
Puedes desactivar los avisos desde la agenda. La agenda admite hasta 2.000
citas y muestra hasta 100 resultados por consulta; todavía no tiene repetición
de citas ni sincronización con calendarios externos.

## Notas y pendientes

Se guardan en Debian, separados de los recuerdos y sin guardar el chat completo.
Estas órdenes ejecutan la acción directamente y Gemma redacta su respuesta:

| Escribe en el chat | Resultado |
| --- | --- |
| `Crea nota: Se me ocurrió probar otro avatar` | Guarda una nota |
| `Crea nota para Bender: Probar el micrófono` | La asocia al proyecto Bender |
| `Añade pendiente para Bender: Revisar el diseño` | Guarda una tarea abierta |
| `Mis notas` / `Mis pendientes` | Muestra la lista y sus números |
| `Ver notas sobre Bender` | Busca por contenido o nombre de proyecto |
| `Completa pendiente #4` | Marca esa tarea como completada |
| `Ver pendientes completados` | Consulta las tareas terminadas |
| `Reabre pendiente #4` | Devuelve esa tarea a la lista abierta |
| `Edita nota #3: Nuevo texto` | Corrige una nota; también admite pendiente |
| `Elimina nota #3` | Borra esa nota; también admite pendiente |
| `Ayuda notas` | Muestra las órdenes disponibles |

Usa los números reales de cada lista. Los números de recuerdos son independientes
de los de notas y pendientes. Solo se borra una entrada indicada por su tipo y número.
También puedes consultar y buscar en **Mis datos**, eligiendo Recuerdos, Notas,
Pendientes o Completados. Los cambios se realizan desde el chat.

Cada entrada admite 1.000 caracteres; el proyecto, 80. Se muestran hasta 100
resultados por consulta, con aviso si hay más. Repetir una creación idéntica no
duplica una nota o un pendiente abierto. La lista admite hasta 2.000 entradas.
Si el servidor no está disponible, Bender informa del fallo y no confirma el guardado.
Las notas y los pendientes todavía no tienen fechas de vencimiento ni avisos;
para un aviso con fecha, crea una cita en la agenda. El informe diario queda pendiente.

## Memoria persistente en Debian

### Contexto y aprendizaje automático

El historial reciente incluye consultas y acciones verificadas de agenda,
notas y memoria. Se mantiene durante la charla actual y se elimina con
**Nueva charla** o al cerrar. No se guarda la conversación completa en disco.

Puedes completar una cita por pasos, escribiendo o hablando:

1. «Tengo una cita el viernes».
2. «Dentista» cuando pregunte el motivo.
3. «A las cinco»; Bender pedirá aclarar mañana o tarde.
4. «De la tarde».
5. «Sí» después del resumen para guardarla.

«Cámbiala para las seis de la tarde» prepara una reprogramación de la única
cita seleccionada y solicita confirmar. Si hay varias citas, debes indicar
su número mediante la orden explícita habitual. Los borradores y referencias
caducan tras diez minutos de inactividad; «Cancela» descarta el borrador.
Después de «Tengo que revisar el diseño», «Recuérdamelo mañana» reutiliza ese
asunto y pregunta la hora. Las órdenes completas habituales siguen funcionando.

El aprendizaje está activado inicialmente y guarda declaraciones directas
compatibles: nombre, preferencias de respuestas o idioma, gustos simples,
nombre del proyecto, proyectos en los que trabajas y equipo que usas.
Ejemplos: «Me llamo Ana», «Prefiero respuestas breves», «Mi servidor usa Debian».
Es una primera versión basada en formas reconocibles: no aprende cualquier
frase ni deduce hábitos, rasgos o datos que no hayas expresado.
No utiliza respuestas del modelo como fuente de recuerdos ni reentrena Gemma.

Los recuerdos se etiquetan **aprendido automáticamente** en **Mis datos** y
aparece un aviso en el chat al guardarlos. Las preferencias reconocidas del
mismo tipo se actualizan sin duplicarse. Una corrección manual tiene prioridad
sobre aprendizajes posteriores de ese tipo. Puedes verlos, corregirlos y borrarlos
con las órdenes de memoria descritas abajo.

En **Mis datos** puedes desmarcar el aprendizaje; también puedes decir
**Pausa el aprendizaje** o **Activa el aprendizaje**. El modo se conserva al
reiniciar. Pausarlo conserva recuerdos existentes y permite guardar otros
mediante «Recuerda que…». No guarda automáticamente preguntas, ejemplos,
texto entre comillas o datos de acceso reconocibles.

La memoria se guarda en `/home/greed/.local/share/bender-memory/data/memory.sqlite3`.
Bender utiliza la conexión SSH cifrada existente de `greed@10.0.0.81`.
No hay contraseñas nuevas, puertos adicionales ni servicio residente.
La carpeta y la base de datos son privadas para greed. No se copian claves
privadas al proyecto. La memoria no depende del modelo de conversación.

Puedes escribir o dictar estas órdenes:

- **Recuerda que mi proyecto se llama Faro**: guarda ese dato.
- **Ver recuerdos** o **¿Qué recuerdas?**: muestra los recuerdos guardados.
- **¿Qué recuerdas sobre Faro?**: busca coincidencias.
- **Actualiza recuerdo #3: Mi proyecto ahora se llama Duna**: corrige ese dato.
- **Olvida #3**: borra el recuerdo con ese número.
- **Olvida que mi proyecto se llama Faro**: borra si hay una sola coincidencia;
  si hay varias, pide indicar el número.

El botón **Mis datos** abre una lista consultable con los números de recuerdo.
Las órdenes se ejecutan directamente, sin que Gemma decida qué guardar o borrar.
La consulta o búsqueda no guarda nada. Una petición ambigua no borra nada;
el prototipo no incluye borrado masivo.

Al conversar, Bender recupera hasta cinco recuerdos relevantes por palabras,
con un límite adicional de tamaño. Algunas preferencias generales de respuesta
también se incluyen. No hay embeddings ni almacenamiento automático del chat.
Cada recuerdo admite hasta 1.000 caracteres, hay un límite de 2.000 recuerdos
y el panel muestra hasta 100 coincidencias. No uses la memoria como gestor de
credenciales: se rechazan contraseñas y claves reconocibles.

Corregir u olvidar un recuerdo renueva el contexto enviado al modelo para no
reutilizar el dato anterior. Los mensajes antiguos pueden seguir visibles en
el chat hasta pulsar Nueva charla. Los recuerdos persistentes sobreviven al
cierre de Bender, a Nueva charla y al reinicio de Debian.

Si la memoria no está disponible, el chat continúa cuando el modelo sí está
disponible y muestra un aviso. No se confirma un cambio de memoria si el servidor
no lo confirmó. No hay una copia alternativa silenciosa en Windows.

`deploy_memory.py` instala o actualiza los módulos de `server/` conservando
la base de datos. La memoria ya está instalada para este equipo. El usuario de
Windows que abra Bender necesita acceso a la clave SSH configurada y al host
conocido de Debian.

## Ajustes

- **Motor:** Local (Ollama) u OpenAI (GPT). No hay cambio automático a la nube.
- **Modelo:** cada motor conserva su propio nombre de modelo.
- **Dirección de Ollama:** `http://127.0.0.1:11434` para Windows o
  `http://10.0.0.81:11434` para Debian. No añadas `/api/chat` a la dirección.
- **Sarcasmo:** suave, moderado o alto.
- **Personaje:** sustituye la imagen por otro PNG.
- **Ventana:** opción de mantenerla sobre otras aplicaciones.

Cambiar de motor o modelo inicia una charla nueva para no transferir
el contexto anterior. Si hay mensajes, se pregunta antes de descartar ese contexto.
La personalidad se puede editar por separado en `personality.txt`.

Si eliges OpenAI, introduce una clave en Ajustes usando Pegar, Ctrl+V o clic
 derecho → Pegar. Solo permanece en memoria durante esa sesión. También se
admite la variable `OPENAI_API_KEY`. La API requiere facturación independiente
de ChatGPT. En modo local esa clave no se utiliza.

## Datos y límites

En modo Ollama, Bender envía el texto al destino seleccionado: el propio equipo
o el servidor `10.0.0.81:11434` mediante la red local. Ese transporte ignora
proxies del sistema y no acepta
redirecciones. No hay respaldo automático con OpenAI si Ollama falla.
No se descargan modelos automáticamente desde la conversación.

En modo OpenAI, los mensajes y el contexto reciente se envían a OpenAI.
Se solicita `store: false`, lo que no garantiza retención cero del proveedor.
La clave no se guarda en archivos. Los registros solo muestran tiempos de
respuesta, sin mensajes ni credenciales.

El historial de conversación permanece en RAM durante la sesión; Nueva charla lo descarta.
Solo se guardan modelo, motor, dirección de Ollama, humor, personaje, micrófono
y preferencias de voz y ventana. Al cambiar de destino se inicia una charla nueva.
La memoria, las notas y los pendientes se guardan aparte en Debian. Todavía no
hay ejecución de acciones en el ordenador ni integración con Nextcloud o LeadRD.

En modo local se usan 4.096 tokens de contexto y hasta 512 tokens de respuesta;
se limita el historial enviado a 8 mensajes anteriores y aproximadamente
6.000 caracteres de entrada, sin contar las instrucciones. Ollama puede truncar
el contexto según su tokenización. La calidad depende del modelo seleccionado.

## Estructura

- `app.py`: interfaz, personaje y peticiones en segundo plano.
- `bender/core.py`: conversación y proveedores independientes para Ollama y GPT.
- `bender/shell.py`: pantalla del núcleo y chat lateral ocultable.
- `bender/voice.py`: interpretación de órdenes habladas y números en español.
- `bender/visual.py`: núcleo de partículas animadas generado en Canvas.
- `bender/core_picker.py`: comparador y selección de los tres núcleos originales.
- `bender/theme.py`: colores y controles de la interfaz futurista.
- `bender/config.py`: preferencias sin secretos.
- `bender/memory.py`: órdenes explícitas y conexión SSH de memoria.
- `bender/organizer.py`: órdenes de notas y pendientes, sin intervención del modelo.
- `bender/clock.py`: reloj del PC, fechas y conversión de horas locales.
- `bender/agenda.py`: órdenes de citas y consultas de agenda.
- `bender/agenda_ui.py`: calendario mensual y avisos en la aplicación.
- `server/agenda_store.py`: citas UTC y confirmación persistente de avisos.
- `server/organizer_store.py`: notas y pendientes en una tabla SQLite separada.
- `server/memory_store.py`: persistencia y búsqueda en SQLite.
- `server/memory_rpc.py`: operaciones de memoria sobre SSH.
- `deploy_memory.py`: instalación de memoria en la carpeta de greed.
- `bender/audio.py`: captura de micrófono, reconocimiento Whisper y voz Piper.
- `prepare_voice.py`: preparación explícita y registro de modelos descargados.
- `requirements-voice.txt`: versiones de las bibliotecas de voz.
- `personality.txt`: personalidad configurable.
- `assets/bender.png`: diseño elegido del personaje.
- `tests/`: comprobaciones sin consumo ni llamadas a servicios reales.

Se usa el Ollama ya instalado en Debian, sin modificar LeadRD ni Nextcloud.
La interfaz, el reconocimiento y la síntesis de voz siguen en Windows.
Las siguientes etapas serán herramientas concretas y preparación de informes.

## Validación

Desde esta carpeta: `python -m unittest discover -s tests -v`.
Las pruebas sustituyen los transportes y no envían claves ni mensajes reales.
Las pruebas de audio no activan el micrófono ni reproducen sonido.

Referencias:
- https://ollama.com/library/qwen2.5:1.5b
- https://docs.ollama.com/api/chat
- https://developers.openai.com/api/docs/quickstart
- https://github.com/SYSTRAN/faster-whisper
- https://github.com/OHF-Voice/piper1-gpl
- https://huggingface.co/rhasspy/piper-voices/tree/main/es/es_MX/ald/medium

La carpeta `models/piper/MODEL_CARD` conserva la información de la voz
y `models/manifest.json` registra revisiones y huellas de los modelos.
Piper se distribuye bajo GPL-3.0; las bibliotecas descargadas conservan
sus licencias en `vendor/`. Consulta las licencias antes de redistribuirlas.
