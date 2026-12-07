"""Small persistent memory store. Standard library only; runs on Debian."""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


class StoreError(ValueError):
    pass


def normalized(text):
    plain = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", plain))


STOP = set("a al algo ante como con cual cuando de del el ella en es esa ese esto esta este hay la las lo los me mi mis muy no para por que quien se si sin sobre son su sus te tiene tu tus un una unos unas y yo acerca recuerdas recuerde sabes saber dime todo todos memoria recuerdos".split())


def words(text):
    result = set(normalized(text).split()) - STOP
    name_words = {"llamo", "llama", "llamas", "llamamos", "nombre"}
    if result & name_words:
        result -= name_words
        result.add("nombre")
    return result


def validate_content(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 1000:
        raise StoreError("Cada recuerdo debe contener entre 1 y 1.000 caracteres.")
    value = value.strip()
    if not normalized(value):
        raise StoreError("Escribe un recuerdo con palabras o números.")
    if re.search(r"\b(?:sk-[A-Za-z0-9_-]{12,}|password|contrase[nñ]a|api[_ -]?key|clave privada)\b", value, re.I):
        raise StoreError("No guardo contraseñas ni claves de acceso en la memoria de Bender.")
    return value


def kind_for(content):
    if re.search(r"\b(prefiero|me gusta)\b", content, re.I):
        return "preferencia"
    return "proyecto" if "proyecto" in normalized(content) else "dato"


class MemoryStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("CREATE TABLE IF NOT EXISTS memories (id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, normalized TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
            columns = {row['name'] for row in db.execute('PRAGMA table_info(memories)')}
            if 'source' not in columns:
                db.execute("ALTER TABLE memories ADD COLUMN source TEXT NOT NULL DEFAULT 'explicit'")
            if 'slot' not in columns:
                db.execute('ALTER TABLE memories ADD COLUMN slot TEXT')
            db.execute('CREATE UNIQUE INDEX IF NOT EXISTS memory_slot ON memories(slot) WHERE slot IS NOT NULL')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def health(self):
        with self.connect() as db:
            count = db.execute("SELECT count(*) FROM memories").fetchone()[0]
        return {"count": count, "persistent": True}

    def save(self, content):
        content = validate_content(content)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        kind = kind_for(content)
        with self.connect() as db:
            existing = db.execute("SELECT * FROM memories WHERE normalized=?", (normalized(content),)).fetchone()
            if existing:
                return dict(existing)
            if db.execute("SELECT count(*) FROM memories").fetchone()[0] >= 2000:
                raise StoreError("La memoria alcanzó el límite de 2.000 recuerdos de este prototipo.")
            cursor = db.execute("INSERT INTO memories(content,normalized,kind,created_at,updated_at) VALUES(?,?,?,?,?)", (content, normalized(content), kind, now, now))
            row = db.execute("SELECT * FROM memories WHERE id=?", (cursor.lastrowid,)).fetchone()
        return dict(row)

    def search(self, query="", limit=5, include_preferences=False):
        if not isinstance(query, str) or len(query) > 4000:
            raise StoreError("La búsqueda es demasiado larga.")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise StoreError("El límite de búsqueda debe estar entre 1 y 100.")
        with self.connect() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM memories ORDER BY updated_at DESC,id DESC")]
        terms = words(query)
        if not query.strip() or not terms:
            return rows[:limit] if not query.strip() else []
        scored = []
        phrase = normalized(query)
        for row in rows:
            overlap = len(terms & words(row["content"]))
            score = overlap * 2 + (3 if phrase and phrase in row["normalized"] else 0)
            if include_preferences and not score and row["kind"] == "preferencia" and words(row["content"]) & {"respuestas", "respuesta", "espanol", "idioma", "humor"}:
                score = 1
            if score:
                scored.append((score, row["updated_at"], row["id"], row))
        scored.sort(key=lambda item: item[:3], reverse=True)
        return [item[3] for item in scored[:limit]]

    def learn(self, content, slot):
        content = validate_content(content)
        if not isinstance(slot, str) or not re.fullmatch(r'(?:perfil|preferencia|equipo|proyecto|gusto):[a-z0-9_]{1,80}', slot):
            raise StoreError('Tipo de aprendizaje no válido.')
        now = datetime.now(timezone.utc).isoformat(timespec='seconds')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            same = db.execute('SELECT * FROM memories WHERE normalized=?', (normalized(content),)).fetchone()
            prior = db.execute('SELECT * FROM memories WHERE slot=?', (slot,)).fetchone()
            if prior and prior['source'] == 'explicit':
                return dict(prior)
            if same:
                replaced = bool(prior and prior['id'] != same['id'])
                if replaced:
                    db.execute('DELETE FROM memories WHERE id=?', (prior['id'],))
                if same['slot'] is None:
                    db.execute('UPDATE memories SET slot=? WHERE id=?', (slot, same['id']))
                return dict(db.execute('SELECT * FROM memories WHERE id=?', (same['id'],)).fetchone(), replaced=replaced)
            if prior:
                db.execute('UPDATE memories SET content=?,normalized=?,kind=?,updated_at=? WHERE id=?',
                           (content, normalized(content), kind_for(content), now, prior['id']))
                return dict(db.execute('SELECT * FROM memories WHERE id=?', (prior['id'],)).fetchone(), replaced=True)
            if db.execute('SELECT count(*) FROM memories').fetchone()[0] >= 2000:
                raise StoreError('La memoria alcanzó el límite de 2.000 recuerdos de este prototipo.')
            cursor = db.execute('INSERT INTO memories(content,normalized,kind,created_at,updated_at,source,slot) VALUES(?,?,?,?,?,?,?)',
                                (content, normalized(content), kind_for(content), now, now, 'automatic', slot))
            return dict(db.execute('SELECT * FROM memories WHERE id=?', (cursor.lastrowid,)).fetchone())

    def relevant(self, query, limit=5):
        return self.search(query, limit, include_preferences=True)

    def delete(self, memory_id):
        if not isinstance(memory_id, int) or isinstance(memory_id, bool) or memory_id < 1:
            raise StoreError("Indica un número de recuerdo válido.")
        with self.connect() as db:
            cursor = db.execute("DELETE FROM memories WHERE id=?", (memory_id,))
        return {"deleted": bool(cursor.rowcount), "id": memory_id}

    def update(self, memory_id, content):
        content = validate_content(content)
        if not isinstance(memory_id, int) or isinstance(memory_id, bool) or memory_id < 1:
            raise StoreError("Indica un número de recuerdo válido.")
        with self.connect() as db:
            try:
                cursor = db.execute("UPDATE memories SET content=?,normalized=?,kind=?,updated_at=?,source='explicit' WHERE id=?", (content, normalized(content), kind_for(content), datetime.now(timezone.utc).isoformat(timespec="seconds"), memory_id))
            except sqlite3.IntegrityError:
                raise StoreError("Ya existe otro recuerdo con ese contenido.") from None
            if not cursor.rowcount:
                raise StoreError("Ese recuerdo ya no existe.")
            row = db.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        return dict(row)
