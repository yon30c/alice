"""UTC appointments and durable reminder acknowledgments. Standard library only."""
import time
try:
    from .memory_store import StoreError, validate_content
except ImportError:
    from memory_store import StoreError, validate_content


class AgendaStore:
    def __init__(self, memory, clock=time.time):
        self.memory, self.clock = memory, clock
        with memory.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                starts_at INTEGER NOT NULL, remind_minutes INTEGER NOT NULL,
                state TEXT NOT NULL DEFAULT 'pendiente', revision INTEGER NOT NULL DEFAULT 1,
                notified INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS appointments_due ON appointments(state,notified,starts_at)")

    def timing(self, starts_at, remind_minutes):
        if type(starts_at) is not int or not self.clock() < starts_at < self.clock() + 3660 * 86400:
            raise StoreError('La cita debe estar en el futuro y dentro de los próximos diez años.')
        if type(remind_minutes) is not int or not 0 <= remind_minutes <= 10080:
            raise StoreError('La antelación debe estar entre 0 y 10.080 minutos.')

    @staticmethod
    def identifier(value):
        if type(value) is not int or value < 1:
            raise StoreError('Indica un número válido de cita.')
        return value

    def add(self, title, starts_at, remind_minutes=15):
        title = validate_content(title)
        self.timing(starts_at, remind_minutes)
        stamp = int(self.clock())
        with self.memory.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT * FROM appointments WHERE title=? AND starts_at=? AND remind_minutes=? AND state='pendiente'",
                             (title, starts_at, remind_minutes)).fetchone()
            if row:
                return dict(row)
            if db.execute('SELECT count(*) FROM appointments').fetchone()[0] >= 2000:
                raise StoreError('La agenda alcanzó el límite de 2.000 citas.')
            cursor = db.execute('INSERT INTO appointments(title,starts_at,remind_minutes,created_at,updated_at) VALUES(?,?,?,?,?)',
                                (title, starts_at, remind_minutes, stamp, stamp))
            return dict(db.execute('SELECT * FROM appointments WHERE id=?', (cursor.lastrowid,)).fetchone())

    def listing(self, start=None, end=None, state='pendiente'):
        if state not in ('pendiente', 'completada', 'cancelada', 'todas'):
            raise StoreError('Estado de agenda no válido.')
        for value in (start, end):
            if value is not None and type(value) is not int:
                raise StoreError('Intervalo de agenda no válido.')
        if start is not None and end is not None and end <= start:
            raise StoreError('Intervalo de agenda no válido.')
        sql, params = 'SELECT * FROM appointments WHERE 1=1', []
        if state != 'todas':
            sql += ' AND state=?'
            params.append(state)
        if start is not None:
            sql += ' AND starts_at>=?'
            params.append(start)
        if end is not None:
            sql += ' AND starts_at<?'
            params.append(end)
        with self.memory.connect() as db:
            count = db.execute('SELECT count(*) FROM (' + sql + ')', params).fetchone()[0]
            rows = [dict(row) for row in db.execute(sql + ' ORDER BY starts_at,id LIMIT 100', params)]
        return {'items': rows, 'total': count}

    def change(self, item_id, operation, starts_at=None, remind_minutes=15):
        item_id = self.identifier(item_id)
        if operation not in ('completar', 'cancelar', 'eliminar', 'reprogramar'):
            raise StoreError('Operación de agenda no admitida.')
        if operation == 'reprogramar':
            self.timing(starts_at, remind_minutes)
        with self.memory.connect() as db:
            row = db.execute('SELECT * FROM appointments WHERE id=?', (item_id,)).fetchone()
            if row is None:
                raise StoreError('Esa cita no existe. Consulta Mi agenda para ver sus números.')
            if operation == 'eliminar':
                db.execute('DELETE FROM appointments WHERE id=?', (item_id,))
                return dict(row)
            if operation == 'reprogramar':
                db.execute("UPDATE appointments SET starts_at=?,remind_minutes=?,state='pendiente',notified=0,revision=revision+1,updated_at=? WHERE id=?",
                           (starts_at, remind_minutes, int(self.clock()), item_id))
            else:
                db.execute('UPDATE appointments SET state=?,revision=revision+1,updated_at=? WHERE id=?',
                           ('completada' if operation == 'completar' else 'cancelada', int(self.clock()), item_id))
            return dict(db.execute('SELECT * FROM appointments WHERE id=?', (item_id,)).fetchone())

    def due(self):
        with self.memory.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM appointments WHERE state='pendiente' AND notified=0 AND starts_at-remind_minutes*60<=? ORDER BY starts_at,id LIMIT 100", (int(self.clock()),))]

    def acknowledge(self, receipts):
        if not isinstance(receipts, list) or not 1 <= len(receipts) <= 100:
            raise StoreError('Lista de avisos no válida.')
        for receipt in receipts:
            if not isinstance(receipt, dict):
                raise StoreError('Aviso no válido.')
            self.identifier(receipt.get('id'))
            self.identifier(receipt.get('revision'))
        acknowledged = []
        with self.memory.connect() as db:
            for receipt in receipts:
                cursor = db.execute("UPDATE appointments SET notified=1 WHERE id=? AND revision=? AND state='pendiente' AND starts_at-remind_minutes*60<=?",
                                    (receipt['id'], receipt['revision'], int(self.clock())))
                if cursor.rowcount:
                    acknowledged.append(receipt)
        return acknowledged
