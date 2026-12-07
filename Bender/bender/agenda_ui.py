"""Calendar and reminder delivery. Tk work stays on the main thread."""
import calendar
import threading
import tkinter as tk
from datetime import date, datetime
from tkinter import ttk

from .clock import MONTHS, appointment_label, date_label, local_appointment, now
from .agenda import interval
from .config import save_settings
from .memory import MemoryError
from .theme import BG, PANEL, TEXT, MUTED, ACCENT



def action(parent, text, command):
    return tk.Button(parent, text=text, command=command, bg='#263346', fg=TEXT,
                     relief='flat', padx=10, pady=6)


class AgendaController:
    def __init__(self, app):
        self.app = app
        self.window = None
        self.popup = None
        self.checking = False
        self.status = 'Avisos activos mientras Bender esté abierto.'
        self.pending_voice = []

    def open(self):
        if self.window and self.window.winfo_exists():
            self.window.lift()
        else:
            self.window = AgendaWindow(self.app)

    def tick(self):
        if self.app.closed:
            return
        if self.app.memory is not None and self.app.settings['agenda_notifications'] and not self.checking:
            self.checking = True
            threading.Thread(target=self.fetch, daemon=True).start()
        self.app.root.after(15000, self.tick)

    def fetch(self):
        try:
            rows = self.app.memory.agenda_due()
            self.app.events.put(('agenda_due', (rows, None)))
        except MemoryError as exc:
            self.app.events.put(('agenda_due', ([], str(exc))))
        except Exception:
            self.app.events.put(('agenda_due', ([], 'No pude consultar los avisos de la agenda.')))

    def receive(self, rows, error):
        self.checking = False
        self.status = ('Agenda sin conexión; reintentaré los avisos.' if error else
                       'Avisos activos mientras Bender esté abierto.')
        if self.window and self.window.winfo_exists():
            self.window.connection.set(self.status)
        if error or not self.app.settings['agenda_notifications'] or not rows:
            return
        if self.popup and self.popup.winfo_exists():
            return
        self.popup = popup = tk.Toplevel(self.app.root)
        popup.title('Bender · Recordatorio de citas')
        popup.configure(bg=BG)
        popup.attributes('-topmost', True)
        tk.Label(popup, text='Recordatorio de agenda', bg=BG, fg=ACCENT,
                 font=('Segoe UI', 15, 'bold')).pack(padx=20, pady=(18, 8), anchor='w')
        text = '\n\n'.join(f"#{row['id']} · {appointment_label(row['starts_at'])}\n{row['title']}" for row in rows)
        field = tk.Text(popup, width=58, height=min(14, max(4, len(rows) * 3)), wrap='word',
                        bg=PANEL, fg=TEXT, relief='flat', padx=10, pady=10)
        field.insert('1.0', text)
        field.configure(state='disabled')
        field.pack(fill='both', expand=True, padx=20)
        status = tk.StringVar(value='Entendido confirma el aviso; la cita seguirá pendiente en tu agenda.')
        tk.Label(popup, textvariable=status, bg=BG, fg=MUTED, wraplength=480,
                 justify='left').pack(padx=20, pady=10, anchor='w')
        receipts = [{'id': row['id'], 'revision': row['revision']} for row in rows]

        def acknowledge():
            acknowledge_button.configure(state='disabled')
            status.set('Confirmando el aviso en Debian…')
            def worker():
                try:
                    self.app.memory.agenda_ack(receipts)
                    self.app.events.put(('agenda_ack', (popup, None, acknowledge_button, status)))
                except Exception:
                    self.app.events.put(('agenda_ack', (popup, 'No pude confirmar. Revisa la conexión y pulsa Entendido otra vez.', acknowledge_button, status)))
            threading.Thread(target=worker, daemon=True).start()

        acknowledge_button = action(popup, 'Entendido', acknowledge)
        self.acknowledge_callback = acknowledge
        acknowledge_button.pack(padx=20, pady=(0, 18), anchor='e')
        popup.protocol('WM_DELETE_WINDOW', acknowledge)
        self.app.root.bell()
        self.app.add_message('AVISO', 'Recordatorio de agenda:\n' + text)
        def narrate():
            try:
                answer = self.app.conversation.describe_result('Avisa al usuario de estas citas. No las marques completadas.', text)
                self.app.events.put(('agenda_narrated', (popup, answer)))
            except Exception:
                self.app.events.put(('agenda_narration_error', popup))
        threading.Thread(target=narrate, daemon=True).start()

    def maybe_speak(self):
        if self.pending_voice and not self.app.busy and self.app.audio_phase == 'idle':
            text = self.pending_voice.pop(0)
            if self.app.voice_enabled.get() and self.app.settings['agenda_notifications']:
                self.app.start_speaking(text)
                self.app.refresh_controls()


class AgendaWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.selected = now().date()
        self.year, self.month = self.selected.year, self.selected.month
        self.generation = 0
        self.title('Bender · Calendario y agenda')
        self.configure(bg=BG)
        self.transient(app.root)
        self.frame = tk.Frame(self, bg=BG, padx=18, pady=16)
        self.frame.pack(fill='both', expand=True)
        header = tk.Frame(self.frame, bg=BG)
        header.pack(fill='x')
        action(header, '‹', lambda: self.move(-1)).pack(side='left')
        self.month_label = tk.Label(header, bg=BG, fg=ACCENT, font=('Segoe UI', 14, 'bold'))
        self.month_label.pack(side='left', expand=True)
        action(header, '›', lambda: self.move(1)).pack(side='right')
        self.grid_frame = tk.Frame(self.frame, bg=BG)
        self.grid_frame.pack(fill='x', pady=8)
        self.day_label = tk.StringVar()
        tk.Label(self.frame, textvariable=self.day_label, bg=BG, fg=TEXT).pack(anchor='w')
        self.items = ttk.Treeview(self.frame, columns=('hour', 'title', 'state'), show='headings', height=5)
        for column, title, width in [('hour', 'Hora', 55), ('title', 'Cita', 290), ('state', 'Estado', 85)]:
            self.items.heading(column, text=title)
            self.items.column(column, width=width)
        self.items.pack(fill='both', expand=True, pady=(6, 8))
        commands = tk.Frame(self.frame, bg=BG)
        commands.pack(fill='x')
        self.operation_buttons = []
        for label, operation in [('Completar', 'completar'), ('Cancelar cita', 'cancelar'), ('Eliminar', 'eliminar')]:
            control = action(commands, label, lambda op=operation: self.change(op))
            control.pack(side='left', padx=(0, 5))
            self.operation_buttons.append(control)
        action(commands, 'Actualizar', self.refresh).pack(side='right')
        form = tk.Frame(self.frame, bg=BG)
        form.pack(fill='x', pady=(12, 5))
        tk.Label(form, text='Nueva cita en el día elegido', bg=BG, fg=ACCENT).grid(row=0, column=0, columnspan=4, sticky='w')
        tk.Label(form, text='Hora (24 h)', bg=BG, fg=TEXT).grid(row=1, column=0, sticky='w')
        self.hour = tk.Entry(form, width=7, bg=PANEL, fg=TEXT, insertbackground=ACCENT)
        self.hour.insert(0, '09:00')
        self.hour.grid(row=2, column=0, sticky='w', padx=(0, 8))
        tk.Label(form, text='Avisar antes (min)', bg=BG, fg=TEXT).grid(row=1, column=1, sticky='w')
        self.lead = tk.Entry(form, width=7, bg=PANEL, fg=TEXT, insertbackground=ACCENT)
        self.lead.insert(0, '15')
        self.lead.grid(row=2, column=1, sticky='w', padx=(0, 8))
        tk.Label(form, text='Motivo', bg=BG, fg=TEXT).grid(row=1, column=2, sticky='w')
        self.subject = tk.Entry(form, width=27, bg=PANEL, fg=TEXT, insertbackground=ACCENT)
        self.subject.grid(row=2, column=2, sticky='ew', padx=(0, 8))
        self.create_button = action(form, 'Guardar cita', self.create)
        self.create_button.grid(row=2, column=3)
        self.notice = tk.StringVar(value='Para cambiar la hora: Reprograma cita #3 mañana a las 19:00')
        tk.Label(self.frame, textvariable=self.notice, bg=BG, fg=ACCENT, wraplength=540,
                 justify='left').pack(anchor='w', pady=5)
        self.enabled = tk.BooleanVar(value=app.settings['agenda_notifications'])
        tk.Checkbutton(self.frame, text='Avisarme mientras Bender esté abierto', variable=self.enabled,
                       command=self.toggle, bg=BG, fg=TEXT, selectcolor=PANEL,
                       activebackground=BG, activeforeground=TEXT).pack(anchor='w')
        self.connection = tk.StringVar(value=app.agenda.status)
        tk.Label(self.frame, textvariable=self.connection, bg=BG, fg=MUTED,
                 wraplength=540, justify='left').pack(anchor='w')
        tk.Label(self.frame, text='Hora y zona del PC. Requiere el PC activo y conexión al servidor.\n'
                 'Si Bender estaba cerrado o el PC suspendido, recuperará los avisos al volver.',
                 bg=BG, fg=MUTED, justify='left').pack(anchor='w', pady=(5, 0))
        self.draw()
        self.refresh()

    def toggle(self):
        self.app.settings['agenda_notifications'] = self.enabled.get()
        try:
            save_settings(self.app.settings)
        except OSError:
            self.notice.set('El cambio solo se aplicará durante esta sesión; no pude guardarlo.')

    def draw(self):
        for widget in self.grid_frame.winfo_children():
            widget.destroy()
        self.month_label.configure(text=f'{MONTHS[self.month - 1].capitalize()} {self.year}')
        for col, day in enumerate(('Lu', 'Ma', 'Mi', 'Ju', 'Vi', 'Sá', 'Do')):
            tk.Label(self.grid_frame, text=day, bg=BG, fg=MUTED).grid(row=0, column=col, sticky='ew')
            self.grid_frame.columnconfigure(col, weight=1)
        for row, week in enumerate(calendar.monthcalendar(self.year, self.month), 1):
            for col, number in enumerate(week):
                if number:
                    chosen = date(self.year, self.month, number)
                    control = action(self.grid_frame, str(number), lambda d=chosen: self.choose(d))
                    if chosen == self.selected:
                        control.configure(bg=ACCENT, fg=BG)
                    elif chosen == now().date():
                        control.configure(fg=ACCENT)
                    control.grid(row=row, column=col, sticky='ew', padx=1, pady=1)
        self.day_label.set(date_label(self.selected).capitalize())

    def move(self, offset):
        index = self.year * 12 + self.month - 1 + offset
        self.year, month = divmod(index, 12)
        self.month = month + 1
        self.choose(date(self.year, self.month, 1))

    def choose(self, selected):
        self.selected = selected
        self.draw()
        self.refresh()

    def refresh(self):
        self.generation += 1
        generation = self.generation
        self.items.delete(*self.items.get_children())
        self.notice.set('Consultando las citas del día…')
        start, end = interval(self.selected)
        def worker():
            try:
                if self.app.memory is None:
                    raise MemoryError('La agenda necesita la memoria de Debian activada.')
                result = self.app.memory.agenda_list(start, end, 'todas')
                self.app.events.put(('agenda_list', (self, generation, result, None)))
            except Exception as exc:
                error = str(exc) if isinstance(exc, MemoryError) else 'No pude consultar la agenda.'
                self.app.events.put(('agenda_list', (self, generation, None, error)))
        threading.Thread(target=worker, daemon=True).start()

    def create(self):
        try:
            starts = local_appointment(self.selected.isoformat(), self.hour.get().strip())
            lead = int(self.lead.get())
            title = self.subject.get().strip()
            if not title or not 0 <= lead <= 10080:
                raise ValueError('Escribe el motivo y una antelación de 0 a 10.080 minutos.')
        except ValueError as exc:
            self.notice.set(str(exc))
            return
        self.perform(lambda: self.app.memory.agenda_add(title, starts, lead), 'Cita guardada en Debian.', clear=True)

    def change(self, operation):
        selected = self.items.selection()
        if not selected:
            self.notice.set('Selecciona una cita de la lista primero.')
            return
        number = int(selected[0])
        self.perform(lambda: self.app.memory.agenda_change(number, operation), 'Cita actualizada en Debian.')

    def perform(self, request, message, clear=False):
        if self.app.memory is None:
            self.notice.set('Activa la memoria de Debian para usar la agenda.')
            return
        for control in [self.create_button, *self.operation_buttons]:
            control.configure(state='disabled')
        self.notice.set('Guardando el cambio…')
        def worker():
            try:
                request()
                self.app.events.put(('agenda_changed', (self, message, None, clear)))
            except Exception as exc:
                error = str(exc) if isinstance(exc, MemoryError) else 'No pude confirmar el cambio en la agenda.'
                self.app.events.put(('agenda_changed', (self, None, error, False)))
        threading.Thread(target=worker, daemon=True).start()
