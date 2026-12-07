"""Conservative learning from direct first-person statements, never model output."""
import re
from .voice import plain


def candidates(text):
    if len(text) > 1000 or re.search(r'[?¿"“”«»\n]|https?://|[`{}]', text):
        return []
    value = plain(text)
    if re.search(r'\b(?:no guardes|no recuerdes|no aprendas|por ejemplo|imagina|supongamos|quizas|tal vez|si fuera|dice que|dijo que|contrasena|password|clave|token|api key|tarjeta|diagnostico)\b', value):
        return []
    # Each supported statement is grounded in the user's actual words.
    patterns = [
        (r'(?:me llamo|mi nombre es) ([\wáéíóúñ -]{2,60})', 'perfil:nombre'),
        (r'(?:ahora )?prefiero (?:las? )?respuestas? (.{2,120})', 'preferencia:respuestas'),
        (r'(?:ahora )?prefiero que me respondas (.{2,120})', 'preferencia:respuestas'),
        (r'(?:ahora )?prefiero (?:hablar|conversar|que me hables) en (.{2,60})', 'preferencia:idioma'),
        (r'(?:mi ordenador|mi pc|mi computadora) (?:usa|tiene|utiliza) (.{2,120})', 'equipo:pc'),
        (r'mi servidor (?:usa|tiene|utiliza) (.{2,120})', 'equipo:servidor'),
        (r'mi proyecto se llama ([\wáéíóúñ -]{2,70})', 'proyecto:principal'),
        (r'(?:estoy trabajando|trabajo) en (?:el proyecto )?([\wáéíóúñ -]{2,70})', None),
        (r'(?:no )?me gusta (?:el |la |los |las )?([\wáéíóúñ -]{2,60})', None),
    ]
    result = []
    for sentence in re.split(r'[.!;]+\s*', text.strip()):
        sentence = sentence.strip()
        for pattern, slot in patterns:
            match = re.fullmatch(pattern, sentence, re.I)
            if not match:
                continue
            subject = plain(match.group(1))
            if re.search(r'\b(?:pero|aunque|porque|ayer|hoy|manana|ejemplo|que|si|no se)\b', subject):
                break
            if slot is None:
                prefix = 'proyecto' if 'trabaj' in plain(sentence) else 'gusto'
                slot = prefix + ':' + re.sub(r'[^a-z0-9]+', '_', subject)[:70]
            result.append({'content': sentence, 'slot': slot})
            break
    return result[:3]
