"""Session-only appointment drafts and references; the model cannot execute them."""
import re
import time
from datetime import datetime, timedelta
from .clock import now, local_appointment
from .voice import plain, spoken_date, hour, SPOKEN_DATE
from .agenda import WHEN


class Dialogue:
    def __init__(self):
        self.clear()

    def clear(self):
        self.draft = None
        self.selected = None
        self.touched = 0
        self.last_subject = None

    def observe(self, text, result):
        if not isinstance(result, str):
            return
        rows = re.findall(r'#(\d+) · (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}) \(UTC[+-]\d+\) · (.+?) · pendiente · aviso (\d+) min antes', result)
        if 'No hay citas en esta lista' in result or 'Tus citas (hora de tu PC)' in result:
            self.selected = None
        if rows:
            self.selected = None
            if len(rows) == 1:
                identifier, date, clock, title, lead = rows[0]
                self.selected = dict(id=int(identifier), date=date, hour=clock, title=title, lead=int(lead))
                self.touched = time.monotonic()
        if re.match(r'(?:Crea nota|Añade pendiente|Crea pendiente):', text, re.I) and 'guardad' in result.lower():
            self.last_subject = text.split(':', 1)[1].strip()

    def remember_subject(self, text):
        match = re.fullmatch(r'(?:tengo que|debo|necesito) (.{3,160})[.!]?', text, re.I)
        if match:
            self.last_subject = match.group(1).rstrip('.!')
            self.touched = time.monotonic()

    def extract(self, body, draft):
        """Parse explicit dates/times only; never guess missing values."""
        date_match = re.search(r'\b' + SPOKEN_DATE + r'\b', body, re.I)
        if date_match:
            try:
                value = spoken_date(date_match.group(1))
                if value in ('hoy', 'mañana'):
                    value = (now().date() + timedelta(days=value == 'mañana')).isoformat()
                draft['date'] = value
                body = body[:date_match.start()] + ' ' + body[date_match.end():]
            except ValueError:
                pass
        clock = re.search(r'\ba\s+las?\s+(.+?)(?=\s+(?:para|sobre|con)\b|:(?!\d)|$)', body, re.I)
        if clock:
            self.set_hour(clock.group(1), draft)
            body = body[:clock.start()] + ' ' + body[clock.end():]
        title = re.sub(r'\s+', ' ', body).strip(' ,.:')
        title = re.sub(r'^(?:para|el|que diga|sobre)\s+', '', title, flags=re.I).strip()
        if title and len(title) <= 200 and not draft.get('id'):
            draft['title'] = title

    def set_hour(self, text, draft):
        value = hour(text)
        draft['hour'] = value
        draft['ambiguous'] = (':' not in text and '.' not in text and not re.search(r'\b(?:manana|tarde|noche|madrugada)\b', plain(text)) and 1 <= int(value[:2]) <= 12)

    def prompt(self):
        draft = self.draft
        if not draft.get('title'):
            draft['waiting'] = 'title'
            return 'Falta el título de la cita. Pregunta brevemente de qué se trata. Todavía no se guardó nada.'
        if not draft.get('date'):
            draft['waiting'] = 'date'
            return 'Falta el día de la cita. Pregunta qué día será. Todavía no se guardó nada.'
        if not draft.get('hour'):
            draft['waiting'] = 'hour'
            return 'Falta la hora de la cita. Pregunta a qué hora, indicando mañana o tarde si hace falta. Todavía no se guardó nada.'
        if draft.get('ambiguous'):
            draft['waiting'] = 'period'
            return f"Hora ambigua: {draft['hour']}. Pregunta si es de la mañana, tarde o noche. Todavía no se guardó nada."
        try:
            local_appointment(draft['date'], draft['hour'])
        except ValueError as exc:
            draft.pop('date', None)
            draft['waiting'] = 'date'
            return str(exc) + ' Pregunta otra fecha futura. No se guardó nada.'
        draft['waiting'] = 'confirm'
        operation = 'Reprogramar' if draft.get('id') else 'Crear'
        return (f"Borrador sin ejecutar. {operation} cita: {draft['title']}; día {draft['date']}; hora {draft['hour']}; "
                f"aviso {draft['lead']} minutos antes. Resume exactamente esos datos y pregunta si lo confirmo. No afirmes que ya está guardada.")

    def handle(self, text):
        if time.monotonic() - self.touched > 600:
            self.clear()
        value = plain(text)
        if self.draft and value in ('cancela', 'cancelar', 'dejalo', 'olvidalo', 'no', 'no gracias', 'cancela el borrador'):
            self.draft = None
            return 'result', 'Borrador descartado. No se creó ni modificó ninguna cita.'
        # Complete explicit commands retain their existing immediate behavior.
        if re.fullmatch(r'(?:(?:agenda|crea|añade) (?:una )?cita|recuérdame)\s+' + WHEN + r'\s*:\s*.+', text, re.I):
            self.draft = None
            return None
        start = re.fullmatch(r'(?:(?:agenda|crea|a[nñ]ade)\s+(?:una\s+)?cita|tengo\s+(?:una\s+)?cita)\b\s*(.*)', text, re.I)
        remind = re.fullmatch(r'recu[eé]rdame(?:lo)?\s+(.+)', text, re.I)
        move = re.fullmatch(r'(?:c[aá]mbial[oa]|mu[eé]vel[oa]|p[aá]sal[oa]|reprogr[aá]mal[oa])\s+(?:para\s+)?(.+)', text, re.I)
        if start or remind or move:
            draft = dict(lead=15)
            if move:
                if not self.selected:
                    return 'result', 'No hay una única cita seleccionada en esta charla. Pide el número de la cita y no cambies nada.'
                draft.update(self.selected)
                body = move.group(1)
                body = re.sub(r'^las?\s+', 'a las ', body, flags=re.I)
            else:
                body = (start or remind).group(1)
                if remind and (value.startswith('recuerdamelo ') or re.match(r'^(?:hoy|mañana|el |a las?)', body, re.I)):
                    if not self.last_subject and not self.selected:
                        return 'result', 'No está claro qué hay que recordar. Pregunta qué quiere recordar; no guardes nada.'
                    draft['title'] = self.last_subject or self.selected['title']
            try:
                self.extract(body, draft)
            except ValueError as exc:
                return 'result', str(exc) + ' No se cambió nada.'
            self.draft = draft
            self.touched = time.monotonic()
            return 'result', self.prompt()
        if not self.draft:
            return None
        draft = self.draft
        waiting = draft['waiting']
        if waiting == 'confirm' and value in ('si', 'si confirma', 'si confirmo', 'confirmo', 'confirmar', 'confirma', 'adelante', 'si guardala', 'guardala', 'de acuerdo'):
            self.draft = None
            if draft.get('id'):
                return 'command', f"Reprograma cita #{draft['id']} {draft['date']} a las {draft['hour']} avisar {draft['lead']} min antes"
            return 'command', f"Agenda cita {draft['date']} a las {draft['hour']} avisar {draft['lead']} min antes: {draft['title']}"
        # Questions and unrelated commands do not become appointment titles.
        if re.search(r'[¿?]', text) or re.match(r'^(?:que |como |ver |mi agenda|agenda de|mis |recuerda que|olvida|crea nota|anota|prefiero|me llamo|mi servidor)', value):
            return None
        try:
            if waiting == 'title':
                if len(text) > 200:
                    return 'result', 'El título es demasiado largo. Pide uno de hasta 200 caracteres.'
                draft['title'] = re.sub(r'^(?:es |se llama |con el titulo )', '', text, flags=re.I).strip(' .!')
            elif waiting == 'date':
                date = spoken_date(re.sub(r'^(?:para |sera )', '', text, flags=re.I))
                draft['date'] = (now().date() + timedelta(days=date == 'mañana')).isoformat() if date in ('hoy', 'mañana') else date
            elif waiting == 'hour':
                self.set_hour(re.sub(r'^a\s+las?\s+', '', text, flags=re.I), draft)
            elif waiting == 'period':
                period = re.sub(r'^(?:de la |por la |en la |de |la )', '', value)
                if period not in ('manana', 'tarde', 'noche', 'madrugada'):
                    raise ValueError('Indica mañana, tarde o noche para aclarar la hora.')
                h = int(draft['hour'][:2])
                h = (h % 12) + (12 if period in ('tarde', 'noche') else 0)
                draft['hour'] = f"{h:02}:{draft['hour'][3:]}"
                draft['ambiguous'] = False
            else:
                return None
        except ValueError as exc:
            return 'result', str(exc) + ' El borrador sigue pendiente; no se ejecutó ningún cambio.'
        self.touched = time.monotonic()
        return 'result', self.prompt()
