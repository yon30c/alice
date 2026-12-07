"""Appointment commands and formatting, with PC-local date parsing."""
import re
import unicodedata
from datetime import datetime, timedelta, time
from .clock import now, local_appointment, appointment_label

HELP = ('Agenda (horas de tu PC, formato de 24 horas):\n'
        'Agenda cita mañana a las 18:30: Revisar Bender\n'
        'Agenda cita 2026-12-10 a las 09:00 avisar 30 min antes: Dentista\n'
        'Mi agenda · Agenda de hoy · Agenda de mañana · Agenda del 2026-12-10\n'
        'Ver citas completadas · Ver citas canceladas\n'
        'Reprograma cita #3 mañana a las 19:00 avisar 10 min antes\n'
        'Completa cita #3 · Cancela cita #3 · Elimina cita #3\n'
        'El aviso inicial es 15 minutos antes. Usa avisar 0 min antes para avisar a la hora.\n'
        'Los avisos requieren Bender abierto y el PC activo y conectado al servidor. '
        'Al volver a abrirlo se recuperan avisos pendientes.')

DATE = r'(hoy|ma[nñ]ana|\d{4}-\d{2}-\d{2})'
WHEN = DATE + r'\s+a\s+las?\s+(\d{1,2}:\d{2})(?:\s+avisar\s+(\d+)\s+min(?:utos)?\s+antes)?'


def interval(date):
    start = datetime.combine(date, time()).astimezone()
    end = datetime.combine(date + timedelta(days=1), time()).astimezone()
    return int(start.timestamp()), int(end.timestamp())


def format_agenda(result):
    if not result['items']:
        return 'No hay citas en esta lista.'
    lines = ['Tus citas (hora de tu PC):']
    for row in result['items']:
        lines.append(f"#{row['id']} · {appointment_label(row['starts_at'])} · {row['title']} · {row['state']} · aviso {row['remind_minutes']} min antes")
    if result['total'] > len(result['items']):
        lines.append(f"Muestro {len(result['items'])} de {result['total']}; consulta un día concreto para acotar.")
    return '\n'.join(lines)


def natural_agenda_query(text):
    """Recognize read-only questions, including common dictation variants."""
    plain = ''.join(c for c in unicodedata.normalize('NFKD', text.casefold())
                    if not unicodedata.combining(c))
    plain = re.sub(r'\s+', ' ', plain).strip(' ¿?¡!.,')
    plain = re.sub(r',? por favor$', '', plain).strip()
    plain = re.sub(r'^(?:oye[, ]+)?(?:bender[, ]+)?', '', plain)
    plain = re.sub(r'^(?:me puedes decir|puedes decirme|podrias decirme|dime)\s+', '', plain)
    patterns = (
        r'que (?:tengo|hay) en (?:(?:mi|la) )?(?:agenda|calendario)(?: (?:para |de )?(hoy|manana))?',
        r'que tengo(?: (hoy|manana))? en (?:(?:mi|la) )?(?:agenda|calendario)',
        r'que tengo (?:agendado|programado)(?: (?:para )?(hoy|manana))?',
        r'(?:que citas tengo|tengo (?:citas|alguna cita)|hay (?:citas|alguna cita))(?: (?:para )?(hoy|manana))?',
        r'(?:que tengo|tengo algo|hay algo)(?: para)? (hoy|manana)',
        r'(?:muestrame|consulta|revisa|consultar|revisar) (?:mi|la) agenda(?: (?:para |de )?(hoy|manana))?',
        r'(?:mi agenda|mis citas)(?: (?:para |de )?(hoy|manana))?',
    )
    for pattern in patterns:
        match = re.fullmatch(pattern, plain)
        if match:
            day = match.group(1)
            return 'Agenda de ' + ('mañana' if day == 'manana' else 'hoy') if day else 'Mi agenda'
    return None


def handle_agenda(memory, text):
    text = text.strip().strip('¿?')
    if re.fullmatch(r'ayuda (?:agenda|citas|calendario)', text, re.I):
        return HELP, False

    def required():
        if memory is None:
            from .memory import MemoryError
            raise MemoryError('Activa la memoria de Debian para usar la agenda.')

    def timing(date, hour, minutes):
        try:
            return local_appointment(date, hour), int(minutes) if minutes else 15
        except (ValueError, OverflowError) as exc:
            raise ValueError('Fecha u hora no válida. Usa una fecha futura YYYY-MM-DD y HH:MM (24 horas). ' + str(exc)) from None

    create = re.fullmatch(r'(?:(?:agenda|crea|a[nñ]ade)\s+(?:una\s+)?cita|recu[eé]rdame)\s+' + WHEN + r'\s*:\s*(.+)', text, re.I | re.S)
    if create:
        required()
        date, hour, minutes, title = create.groups()
        try:
            starts, lead = timing(date, hour, minutes)
        except ValueError as exc:
            return str(exc) + '\nNo guardé la cita.', False
        row = memory.agenda_add(title.strip(), starts, lead)
        return 'Cita guardada en Debian.\n' + format_agenda({'items': [row], 'total': 1}) + '\nAvisaré mientras Bender esté abierto.', False
    text = natural_agenda_query(text) or text
    question = re.fullmatch(r'(?:qu[eé] citas tengo|tengo citas)(?:\s+(hoy|ma[nñ]ana))?', text, re.I)
    if question:
        text = 'Agenda de ' + question.group(1) if question.group(1) else 'Mi agenda'
    listing = re.fullmatch(r'(?:mi agenda|mis citas|ver citas|agenda(?: de hoy| de ma[nñ]ana| del \d{4}-\d{2}-\d{2})?|ver citas (?:completadas|canceladas))', text, re.I)
    if listing:
        required()
        lower = text.lower()
        start = end = None
        if lower.endswith('hoy') or lower.endswith(('mañana', 'manana')) or ' del ' in lower:
            try:
                date = now().date() + timedelta(days=1 if lower.endswith(('mañana', 'manana')) else 0)
                if ' del ' in lower:
                    date = datetime.strptime(lower.split(' del ')[1], '%Y-%m-%d').date()
                start, end = interval(date)
            except ValueError:
                return 'La fecha no es válida. Usa Agenda del YYYY-MM-DD.', False
        state = 'completada' if lower.endswith('completadas') else 'cancelada' if lower.endswith('canceladas') else 'pendiente'
        return format_agenda(memory.agenda_list(start, end, state)), False
    move = re.fullmatch(r'reprograma\s+(?:la\s+)?cita\s*#?(\d+)\s+' + WHEN, text, re.I)
    if move:
        required()
        number, date, hour, minutes = move.groups()
        try:
            starts, lead = timing(date, hour, minutes)
        except ValueError as exc:
            return str(exc) + '\nNo cambié la cita.', False
        row = memory.agenda_change(int(number), 'reprogramar', starts, lead)
        return 'Cita reprogramada.\n' + format_agenda({'items': [row], 'total': 1}), True
    change = re.fullmatch(r'(completa|cancela|elimina|borra)\s+(?:la\s+)?cita\s*#?(\d+)[.!]?', text, re.I)
    if change:
        required()
        verb, number = change.groups()
        operation = {'completa': 'completar', 'cancela': 'cancelar', 'elimina': 'eliminar', 'borra': 'eliminar'}[verb.lower()]
        row = memory.agenda_change(int(number), operation)
        label = {'completar': 'completada', 'cancelar': 'cancelada', 'eliminar': 'eliminada'}[operation]
        return f"Cita #{row['id']} {label}: {row['title']}", True
    if re.match(r'^(?:(?:agenda|crea|a[nñ]ade|reprograma|completa|cancela|elimina|borra)\s+(?:una\s+|la\s+)?cita\b|agenda\s+(?:de|del)\b|recu[eé]rdame\s+(?:hoy|ma[nñ]ana|\d{4}-\d{2}-\d{2})\b)', text, re.I):
        return 'No cambié nada.\n' + HELP, False
    return None
