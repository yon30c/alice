"""Explicit Spanish commands. All writes bypass the language model."""
import re


HELP = ("Puedes escribir:\nCrea nota: idea para mi proyecto\n"
        "Añade pendiente: revisar el diseño\n"
        "Crea nota para Bender: probar la voz\n"
        "Mis notas · Mis pendientes · Ver pendientes completados\n"
        "Ver notas sobre Bender · Ver pendientes sobre Bender\n"
        "Edita nota #3: nuevo texto · Edita pendiente #4: nuevo texto\n"
        "Completa pendiente #4 · Reabre pendiente #4\n"
        "Elimina nota #3 · Elimina pendiente #4\n"
        "Usa los números que aparecen en cada lista. No hay avisos automáticos todavía.")


def format_items(result, kind, done=False):
    label = "notas" if kind == "nota" else ("pendientes completados" if done else "pendientes abiertos")
    if not result['items']:
        return f"No encontré {label} que coincidan."
    lines = [f"Estos son tus {label}:"]
    for row in result['items']:
        project = f" [{row['project']}]" if row['project'] else ""
        lines.append(f"#{row['id']}{project} · {row['content']}")
    if result['total'] > len(result['items']):
        lines.append(f"Muestro {len(result['items'])} de {result['total']}. Busca con Ver {label} sobre un proyecto o palabra.")
    return '\n'.join(lines)


def handle_organizer(memory, text):
    text = text.strip()
    def require_memory():
        if memory is None:
            from .memory import MemoryError
            raise MemoryError("Activa la memoria de Debian para usar notas y pendientes.")
    if re.fullmatch(r"(?:ayuda (?:con )?(?:notas|pendientes)|qu[eé] puedo (?:anotar|guardar)|[¿]?c[oó]mo (?:creo|uso) (?:notas|pendientes)[?]?)", text, re.I):
        return HELP, False
    create = re.fullmatch(r"(?:crea|crear|guarda|guardar|a[nñ]ade|agrega)\s+(?:una?\s+)?(nota|pendiente)(?:\s+para\s+([^:\n]{1,80}))?\s*:\s*(.+)", text, re.I | re.S)
    if create:
        require_memory()
        kind, project, content = create.groups()
        row = memory.organizer_add(kind.lower(), content.strip(), (project or '').strip())
        return f"Guardado en Debian: {kind.lower()} #{row['id']} · {row['content']}", False
    listing = re.fullmatch(r"[¿]?(?:mis|ver|muestra(?:me)?(?:\s+mis)?|qu[eé])\s+(notas|pendientes)(?:\s+tengo)?(?:\s+(completados|abiertos))?(?:\s+(?:sobre|de|para)\s+(.+?))?[?]?", text, re.I | re.S)
    if listing:
        require_memory()
        noun, status, query = listing.groups()
        kind = 'nota' if noun.lower() == 'notas' else 'pendiente'
        done = (status or '').lower() == 'completados'
        return format_items(memory.organizer_list(kind, (query or '').strip(), done), kind, done), False
    edit = re.fullmatch(r"(?:edita|actualiza|corrige)\s+(?:el\s+|la\s+)?(nota|pendiente)\s*#?(\d+)\s*:\s*(.+)", text, re.I | re.S)
    if edit:
        require_memory()
        kind, number, content = edit.groups()
        row = memory.organizer_change(kind.lower(), int(number), 'editar', content.strip())
        return f"Actualizado: {kind.lower()} #{row['id']} · {row['content']}", True
    change = re.fullmatch(r"(completa|termina|reabre|elimina|borra)\s+(?:el\s+|la\s+)?(nota|pendiente)\s*#?(\d+)[.!]?", text, re.I)
    if change:
        require_memory()
        verb, kind, number = change.groups()
        operation = {'completa': 'completar', 'termina': 'completar', 'reabre': 'reabrir', 'elimina': 'eliminar', 'borra': 'eliminar'}[verb.lower()]
        row = memory.organizer_change(kind.lower(), int(number), operation)
        label = {'completar': 'Pendiente completado', 'reabrir': 'Pendiente reabierto', 'eliminar': 'Entrada eliminada'}[operation]
        return f"{label}: {kind.lower()} #{row['id']} · {row['content']}", True
    # Incomplete commands must never be turned into a fictional success by the model.
    if re.match(r"^(?:crea|crear|guarda|guardar|a[nñ]ade|agrega|edita|actualiza|corrige|completa|termina|reabre|elimina|borra)\s+(?:(?:una?|el|la)\s+)?(?:nota|pendiente)\b", text, re.I):
        return "No cambié nada.\n" + HELP, False
    return None
