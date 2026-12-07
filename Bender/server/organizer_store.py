"""Notes and tasks in the same private SQLite database as explicit memories."""
from datetime import datetime, timezone

try:
    from .memory_store import StoreError, normalized, validate_content, words
except ImportError:
    from memory_store import StoreError, normalized, validate_content, words


class OrganizerStore:
    def __init__(self, memory):
        self.memory = memory
        with memory.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS organizer (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK(kind IN ('nota','pendiente')),
                content TEXT NOT NULL, project TEXT NOT NULL DEFAULT '',
                done INTEGER NOT NULL DEFAULT 0 CHECK(done IN (0,1)),
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")

    @staticmethod
    def kind(value):
        if value not in ('nota', 'pendiente'):
            raise StoreError("Indica nota o pendiente.")
        return value

    @staticmethod
    def identifier(value):
        if type(value) is not int or value < 1:
            raise StoreError("Indica un número válido de nota o pendiente.")
        return value

    @staticmethod
    def content(value):
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 1000:
            raise StoreError("Cada nota o pendiente admite entre 1 y 1.000 caracteres.")
        return validate_content(value)

    def add(self, kind, content, project=""):
        kind, content = self.kind(kind), self.content(content)
        if not isinstance(project, str) or len(project.strip()) > 80:
            raise StoreError("El nombre del proyecto admite hasta 80 caracteres.")
        project = project.strip()
        if project:
            validate_content(project)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.memory.connect() as db:
            # Repeating an explicit command does not create duplicate open entries.
            for row in db.execute("SELECT * FROM organizer WHERE kind=? AND done=0", (kind,)):
                if normalized(row['content']) == normalized(content) and normalized(row['project']) == normalized(project):
                    return dict(row)
            if db.execute("SELECT count(*) FROM organizer").fetchone()[0] >= 2000:
                raise StoreError("Has alcanzado el límite de 2.000 notas y pendientes.")
            cursor = db.execute("INSERT INTO organizer(kind,content,project,created_at,updated_at) VALUES(?,?,?,?,?)",
                                (kind, content, project, now, now))
            return dict(db.execute("SELECT * FROM organizer WHERE id=?", (cursor.lastrowid,)).fetchone())

    def listing(self, kind, query="", done=False):
        kind = self.kind(kind)
        if not isinstance(query, str) or len(query) > 4000 or type(done) is not bool:
            raise StoreError("La consulta de notas o pendientes no es válida.")
        with self.memory.connect() as db:
            rows = [dict(row) for row in db.execute(
                "SELECT * FROM organizer WHERE kind=? AND done=? ORDER BY updated_at DESC,id DESC", (kind, int(done)))]
        if query.strip():
            terms = words(query)
            phrase = normalized(query)
            rows = [row for row in rows if (terms and terms <= words(row['content'] + ' ' + row['project']))
                    or (phrase and phrase in normalized(row['content'] + ' ' + row['project']))]
        return {"items": rows[:100], "total": len(rows)}

    def change(self, kind, item_id, operation, content=None):
        kind, item_id = self.kind(kind), self.identifier(item_id)
        if operation not in ('editar', 'eliminar', 'completar', 'reabrir'):
            raise StoreError("Operación de organización no admitida.")
        if operation in ('completar', 'reabrir') and kind != 'pendiente':
            raise StoreError("Solo los pendientes se pueden completar o reabrir.")
        if operation == 'editar':
            content = self.content(content)
        with self.memory.connect() as db:
            row = db.execute("SELECT * FROM organizer WHERE id=? AND kind=?", (item_id, kind)).fetchone()
            if row is None:
                raise StoreError("No existe ese número en la lista indicada. Consulta Mis notas o Mis pendientes.")
            if operation == 'eliminar':
                db.execute("DELETE FROM organizer WHERE id=? AND kind=?", (item_id, kind))
                return dict(row)
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if operation == 'editar':
                db.execute("UPDATE organizer SET content=?,updated_at=? WHERE id=?", (content, now, item_id))
            else:
                db.execute("UPDATE organizer SET done=?,updated_at=? WHERE id=?", (int(operation == 'completar'), now, item_id))
            return dict(db.execute("SELECT * FROM organizer WHERE id=?", (item_id,)).fetchone())
