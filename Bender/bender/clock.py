"""The operating system is the clock; the language model never guesses time."""
import re
from datetime import datetime, timedelta

DAYS = ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')
MONTHS = ('enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre')


def now():
    return datetime.now().astimezone()


def date_label(value):
    return f"{DAYS[value.weekday()]} {value.day} de {MONTHS[value.month - 1]} de {value.year}"


def time_context(value=None):
    value = value or now()
    return (f"\nFecha y hora actuales verificadas por la aplicación: {date_label(value)}, "
            f"{value:%H:%M:%S}, zona del PC {value.tzname()} (UTC{value:%z}). "
            f"Hoy={value:%Y-%m-%d}; mañana={(value + timedelta(days=1)):%Y-%m-%d}. "
            "Esta lectura reemplaza cualquier fecha u hora antigua del historial. "
            "Las citas solo se crean mediante las herramientas de la aplicación, nunca por afirmarlo en una respuesta.")


def handle_time(text, value=None):
    value = value or now()
    text = text.strip().strip('¿?¡!. ').casefold()
    if re.fullmatch(r"(?:qu[eé] hora es(?: ahora)?|dime la hora|hora actual)", text):
        return f"Son las {value:%H:%M:%S}, hora de tu PC (UTC{value:%z})."
    if re.fullmatch(r"(?:qu[eé] (?:d[ií]a|fecha) es(?: hoy)?|qu[eé] fecha (?:es hoy|tenemos)|fecha actual|qu[eé] d[ií]a estamos)", text):
        return f"Hoy es {date_label(value)}."
    return None


def local_appointment(date_text, time_text, value=None):
    """Reject ambiguous/nonexistent DST times rather than choose silently."""
    value = value or now()
    if date_text.casefold() in ('hoy', 'mañana', 'manana'):
        date = value.date() + timedelta(days=0 if date_text.casefold() == 'hoy' else 1)
    else:
        date = datetime.strptime(date_text, '%Y-%m-%d').date()
    hour, minute = map(int, time_text.split(':'))
    naive = datetime(date.year, date.month, date.day, hour, minute)
    first = naive.replace(fold=0).astimezone()
    second = naive.replace(fold=1).astimezone()
    if first.replace(tzinfo=None) != naive or first.timestamp() != second.timestamp():
        raise ValueError('La hora no existe o se repite por un cambio de horario. Elige otra hora.')
    if first.timestamp() <= value.timestamp():
        raise ValueError('La cita debe tener una fecha y hora futuras.')
    return int(first.timestamp())


def appointment_label(timestamp):
    local = datetime.fromtimestamp(timestamp).astimezone()
    return f"{local:%Y-%m-%d %H:%M} (UTC{local:%z})"
