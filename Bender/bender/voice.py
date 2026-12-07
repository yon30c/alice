"""Turn spoken Spanish into the existing explicit, verified application commands."""
import re
import unicodedata
from datetime import date, timedelta
from .clock import now, DAYS, MONTHS

NUMBERS = dict(zip('cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve veinte veintiuno veintidos veintitres veinticuatro veinticinco veintiseis veintisiete veintiocho veintinueve'.split(), range(30)))
NUMBERS.update({'un': 1, 'una': 1})
TENS = dict(zip('treinta cuarenta cincuenta sesenta setenta ochenta noventa'.split(), range(30, 100, 10)))


def plain(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.casefold()) if not unicodedata.combining(c)).strip(' ¿?¡!.,')


def number(text):
    text = plain(text).strip()
    if text.isdigit(): return int(text)
    if text in NUMBERS: return NUMBERS[text]
    if text in TENS: return TENS[text]
    parts = text.split(' y ')
    if len(parts) == 2 and parts[0] in TENS and parts[1] in NUMBERS and 0 < NUMBERS[parts[1]] < 10:
        return TENS[parts[0]] + NUMBERS[parts[1]]
    raise ValueError('Di el número de la entrada que quieres usar.')


def hour(text):
    value = plain(text)
    period = re.search(r' (?:de la|de|por la) (manana|tarde|noche|madrugada)$', value)
    if period: value = value[:period.start()]
    numeric = re.fullmatch(r'(\d{1,2})[:.](\d{2})', value)
    if numeric:
        h, m = map(int, numeric.groups())
    else:
        parts = re.split(r' y | con ', value, maxsplit=1)
        h = number(parts[0])
        m = 0 if len(parts) == 1 else 30 if parts[1] == 'media' else 15 if parts[1] == 'cuarto' else number(parts[1])
    if period:
        if not 1 <= h <= 12: raise ValueError('Con mañana o tarde usa una hora entre una y doce.')
        if h == 12:
            h = 0 if period.group(1) in ('noche', 'madrugada') else 12
        elif period.group(1) in ('tarde', 'noche'):
            h += 12
    if not 0 <= h <= 23 or not 0 <= m <= 59: raise ValueError('La hora no es válida. Puedes decir dieciocho y treinta o seis y media de la tarde.')
    return f'{h:02}:{m:02}'


SPOKEN_DATE = (r'(hoy|ma[nñ]ana|\d{4}-\d{2}-\d{2}|(?:el\s+)?(?:pr[oó]ximo\s+)?'
               r'(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)|'
               r'(?:el\s+)?[\wáéíóúñ]+(?:\s+y\s+\w+)?\s+de\s+\w+(?:\s+de\s+\d{4})?)')


def spoken_date(text):
    value = plain(text)
    if value in ('hoy', 'manana') or re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return 'mañana' if value == 'manana' else value
    today = now().date()
    value = re.sub(r'^el ', '', value)
    next_week = value.startswith('proximo ')
    value = re.sub(r'^proximo ', '', value)
    weekdays = [plain(day) for day in DAYS]
    if value in weekdays:
        delta = (weekdays.index(value)-today.weekday()) % 7
        if next_week and delta == 0: delta = 7
        return (today+timedelta(days=delta)).isoformat()
    match = re.fullmatch(r'(.+?) de (\w+)(?: de (\d{4}))?', value)
    if not match: raise ValueError('Di hoy, mañana, un día de la semana o una fecha como veinte de octubre de 2026.')
    day, month, year = match.groups()
    if month not in [plain(item) for item in MONTHS]: raise ValueError('No entendí el mes de la cita.')
    month_number = [plain(item) for item in MONTHS].index(month)+1
    target = date(int(year) if year else today.year, month_number, number(day))
    if not year and target < today: target = date(today.year+1, month_number, number(day))
    return target.isoformat()


def interpret(text):
    """Return ('control'|'command', payload); preserve dictated content verbatim."""
    text = re.sub(r'^\s*(?:oye[, ]+)?bender[, ]*', '', text.strip(), flags=re.I).strip()
    text = re.sub(r'[.!?]+$', '', text).strip()
    normalized = plain(text)
    controls = {
        'abre el chat': 'chat_on', 'muestra el chat': 'chat_on', 'cierra el chat': 'chat_off', 'oculta el chat': 'chat_off',
        'abre ajustes': 'settings', 'abre los ajustes': 'settings', 'abre audio': 'audio',
        'abre la agenda': 'agenda', 'abre el calendario': 'agenda', 'abre mis datos': 'data',
        'muestra los nucleos': 'cores', 'abre los nucleos': 'cores', 'cierra el panel': 'close_panel',
        'cierra ajustes': 'close_panel', 'cierra la agenda': 'close_panel', 'cierra el calendario': 'close_panel',
        'habla mas rapido': 'faster', 'habla mas lento': 'slower', 'habla mas despacio': 'slower',
        'nueva charla': 'new_chat', 'empieza una nueva charla': 'new_chat',
        'deja de escuchar': 'pause', 'pausa la conversacion': 'pause', 'pausa la voz': 'pause',
        'desactiva el microfono': 'pause', 'silencio': 'pause', 'cierra bender': 'quit',
        'que puedo hacer por voz': 'help', 'ayuda de voz': 'help',
        'entendido': 'ack_reminders', 'ya vi el recordatorio': 'ack_reminders', 'cierra el recordatorio': 'ack_reminders',
    }
    if normalized in controls: return 'control', controls[normalized]
    aliases = {'lee mis notas': 'Mis notas', 'lee mis pendientes': 'Mis pendientes',
               'lee mis recuerdos': 'Ver recuerdos', 'mis recuerdos': 'Ver recuerdos'}
    if normalized in aliases: return 'command', aliases[normalized]
    style = re.fullmatch(r'(?:cambia (?:el )?nucleo a|usa (?:el )?nucleo|pon (?:el )?nucleo) (resonancia|canalla|umbral)', normalized)
    if style: return 'control', 'core:' + style.group(1)
    voice = re.fullmatch(r'(?:usa (?:la )?voz|cambia (?:la )?voz a) (natural|robot grave|canalla grave)', normalized)
    if voice: return 'control', 'voice:' + voice.group(1).title().replace(' Grave', ' grave')
    create = re.fullmatch(r'(?:crea|guarda|agrega|a[nñ]ade)\s+(?:una?\s+)?(nota|pendiente)(?:\s+para\s+(.+?))?\s+(?:que diga|con el texto|sobre|de|:)[, ]*\s*(.+)', text, re.I)
    if create:
        kind, project, content = create.groups()
        return 'command', f"Crea {kind.lower()}" + (f' para {project}' if project else '') + ': ' + content
    note = re.fullmatch(r'anota(?:\s+que)?\s+(.+)', text, re.I)
    if note: return 'command', 'Crea nota: ' + note.group(1)
    change = re.fullmatch(r'(completa|termina|reabre|cancela|borra|elimina|olvida)\s+(?:(?:el|la)\s+)?(pendiente|nota|cita|recuerdo)\s+(?:n[uú]mero\s+)?(.+)', text, re.I)
    if change:
        verb, kind, identifier = change.groups()
        identifier = number(identifier.lstrip('#'))
        if kind.lower() == 'recuerdo' and verb.lower() in ('olvida', 'borra', 'elimina'):
            return 'command', f'Olvida #{identifier}'
        if verb.lower() == 'termina': verb = 'completa'
        return 'command', f'{verb} {kind} #{identifier}'
    edit = re.fullmatch(r'(edita|actualiza|corrige)\s+(?:(?:el|la)\s+)?(nota|pendiente|recuerdo)\s+(?:n[uú]mero\s+)?(.+?)\s+(?:con el texto|que diga|por|:)[, ]*\s*(.+)', text, re.I)
    if edit:
        verb, kind, identifier, content = edit.groups()
        return 'command', f'{verb} {kind} #{number(identifier.lstrip("#"))}: {content}'
    appointment = re.fullmatch(r'(?:agenda|crea|a[nñ]ade)\s+(?:una\s+)?cita\s+(?:para\s+)?' + SPOKEN_DATE + r'\s+a\s+las?\s+(.+?)\s+(?:para|que diga|sobre)\s+(.+)', text, re.I)
    if appointment:
        date, clock, title = appointment.groups()
        lead = re.search(r'\s+(?:y )?(?:av[ií]same|avisar)\s+(.+?)\s+minutos?\s+antes$', clock, re.I)
        reminder = ''
        if lead:
            reminder = f' avisar {number(lead.group(1))} min antes'
            clock = clock[:lead.start()]
        else:
            lead = re.search(r'\s+(?:y )?(?:av[ií]same|avisar)\s+(.+?)\s+minutos?\s+antes$', title, re.I)
            if lead:
                reminder = f' avisar {number(lead.group(1))} min antes'
                title = title[:lead.start()]
        return 'command', f'Agenda cita {spoken_date(date)} a las {hour(clock)}{reminder}: {title}'
    move = re.fullmatch(r'reprograma\s+(?:la\s+)?cita\s+(?:n[uú]mero\s+)?(.+?)\s+(?:para\s+)?' + SPOKEN_DATE + r'\s+a\s+las?\s+(.+)', text, re.I)
    if move:
        identifier, date, clock = move.groups()
        return 'command', f'Reprograma cita #{number(identifier.lstrip("#"))} {spoken_date(date)} a las {hour(clock)}'
    return 'command', text


HELP = ('La conversación por voz está activa solo después de pulsar el micrófono o F8. '
        'Escucha una frase, espera la pausa, realiza la consulta o acción y responde; luego vuelve a escuchar. '
        'Puedes decir: qué tengo en mi agenda; anota que debo probar otro avatar; '
        'crea una nota para Bender que diga revisar la voz; agrega un pendiente que diga revisar el diseño; '
        'completa el pendiente número tres; agenda una cita para mañana a las seis y media de la tarde para revisar Bender; '
        'reprograma la cita número tres para mañana a las siete de la tarde; recuerda que prefiero respuestas breves; '
        'olvida el recuerdo número tres; cambia el núcleo a Canalla; habla más rápido; abre ajustes; cierra el panel. '
        'Deja de escuchar o Pausa la voz termina la sesión. Escape o F8 también la detienen. '
        'Solo están disponibles las herramientas que ya tiene Bender; no controla aplicaciones ni archivos del PC.')
