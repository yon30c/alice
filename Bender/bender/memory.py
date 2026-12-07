"""Explicit memory commands and encrypted SSH transport, independent of the LLM."""
import json
import os
import re
import shutil
import subprocess


class MemoryError(Exception):
    pass


class SSHMemoryClient:
    def request(self, action, **fields):
        executable = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "OpenSSH", "ssh.exe") if os.name == "nt" else shutil.which("ssh")
        if not executable:
            raise MemoryError("No está instalado el cliente SSH necesario para consultar la memoria.")
        args = [executable, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ConnectionAttempts=1",
                "-o", "StrictHostKeyChecking=yes", "greed@10.0.0.81",
                "python3 .local/share/bender-memory/memory_rpc.py"]
        try:
            process = subprocess.run(args, input=json.dumps(dict(action=action, **fields), ensure_ascii=False).encode("utf-8"),
                                     capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except (OSError, subprocess.TimeoutExpired):
            raise MemoryError("La memoria de Debian no está disponible. Comprueba el servidor y la conexión SSH.") from None
        if process.returncode:
            raise MemoryError("No pude acceder a la memoria de Debian por SSH. Comprueba que la clave del usuario greed siga disponible.")
        try:
            response = json.loads(process.stdout)
        except (ValueError, UnicodeError):
            raise MemoryError("El servidor no devolvió una respuesta válida de memoria.") from None
        if not isinstance(response, dict) or not response.get("ok"):
            message = response.get("error") if isinstance(response, dict) else None
            raise MemoryError(message if isinstance(message, str) and len(message) < 500 else "No pude completar la operación de memoria.")
        if "result" not in response:
            raise MemoryError("La respuesta de memoria llegó incompleta.")
        return response["result"]

    def health(self): return self.request("health")
    def save(self, content): return self.request("save", content=content)
    def learn(self, content, slot): return self.request('learn', content=content, slot=slot)
    def search(self, query="", limit=5): return self.request("search", query=query, limit=limit)
    def relevant(self, query, limit=5): return self.request("retrieve", query=query, limit=limit)
    def delete(self, memory_id): return self.request("delete", id=memory_id)
    def update(self, memory_id, content): return self.request("update", id=memory_id, content=content)
    def organizer_add(self, kind, content, project=""):
        return self.request("organizer_add", kind=kind, content=content, project=project)
    def organizer_list(self, kind, query="", done=False):
        return self.request("organizer_list", kind=kind, query=query, done=done)
    def organizer_change(self, kind, item_id, operation, content=None):
        return self.request("organizer_change", kind=kind, id=item_id, operation=operation, content=content)
    def agenda_add(self, title, starts_at, remind_minutes=15):
        return self.request("agenda_add", title=title, starts_at=starts_at, remind_minutes=remind_minutes)
    def agenda_list(self, start=None, end=None, state="pendiente"):
        return self.request("agenda_list", start=start, end=end, state=state)
    def agenda_change(self, item_id, operation, starts_at=None, remind_minutes=15):
        return self.request("agenda_change", id=item_id, operation=operation, starts_at=starts_at, remind_minutes=remind_minutes)
    def agenda_due(self): return self.request("agenda_due")
    def agenda_ack(self, receipts): return self.request("agenda_ack", receipts=receipts)


def format_memories(rows):
    if not rows:
        return "No encontré recuerdos guardados que coincidan."
    return "Estos son los recuerdos guardados:\n" + "\n".join(f"#{row['id']} · {row['content']}" + (' · aprendido automáticamente' if row.get('source') == 'automatic' else '') for row in rows)


def handle_command(memory, text):
    """Return (answer, reset_context), or None when this is normal conversation."""
    original = text.strip()
    from .agenda import handle_agenda
    appointment = handle_agenda(memory, original)
    if appointment is not None:
        return appointment
    from .organizer import handle_organizer
    organized = handle_organizer(memory, original)
    if organized is not None:
        return organized
    save = re.fullmatch(r"(?:por favor[, ]+)?(?:recuerda\s+que|recuerda\s*:|guarda en (?:tu|la) memoria\s*:?)\s*(.+)", original, re.I | re.S)
    if save:
        row = memory.save(save.group(1).strip())
        return f"Guardado en mi memoria de Debian: #{row['id']} · {row['content']}", False
    update = re.fullmatch(r"(?:actualiza|corrige)\s+(?:el\s+)?recuerdo\s*#?(\d+)\s*:\s*(.+)", original, re.I | re.S)
    if update:
        row = memory.update(int(update.group(1)), update.group(2).strip())
        return f"Recuerdo actualizado: #{row['id']} · {row['content']}", True
    listing = re.fullmatch(r"[¿]?(?:qu[eé] recuerdas|qu[eé] sabes de m[ií]|ver recuerdos|muestra (?:mis|tus|los) recuerdos)(?: (?:sobre|de|acerca de)\s+(.+?))?[?]?", original, re.I | re.S)
    if listing:
        query = (listing.group(1) or "").strip(" ?¿")
        return format_memories(memory.search(query, 20)), False
    forget = re.fullmatch(r"olvida(?:\s+(?:el\s+)?recuerdo)?\s+(.+?)[.!]?", original, re.I | re.S)
    if forget:
        query = forget.group(1).strip()
        number = re.fullmatch(r"#?(\d+)", query)
        if number:
            result = memory.delete(int(number.group(1)))
            return (f"Olvidé el recuerdo #{result['id']}." if result["deleted"] else "Ese recuerdo ya no existe."), True
        query = re.sub(r"^que\s+", "", query, flags=re.I)
        if query.casefold() in ("todo", "todos", "esto", "eso", "todos los recuerdos", "todos mis recuerdos"):
            return "Indica qué recuerdo quieres borrar con su número; por ejemplo, Olvida #3. Puedes consultarlos con Ver recuerdos.", False
        rows = memory.search(query, 20)
        if len(rows) != 1:
            return format_memories(rows) + ("\nIndica el número que quieres borrar: Olvida #3." if rows else " No borré nada."), False
        result = memory.delete(rows[0]["id"])
        return (f"Olvidé el recuerdo #{result['id']}." if result["deleted"] else "Ese recuerdo ya no existe."), True
    return None
