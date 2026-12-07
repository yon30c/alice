"""Live comparison of the three original, procedural core designs."""
import time
import tkinter as tk
from tkinter import ttk

from .config import save_settings
from .theme import BG, TEXT, MUTED, ACCENT
from .visual import CORE_STYLES, ParticleCore


class CorePicker(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.timer = None
        self.started = time.monotonic()
        self.title('Bender · Tres núcleos originales')
        self.configure(bg=BG)
        self.transient(app.root)
        self.cards = {}
        tk.Label(self, text='Tres formas de Bender', bg=BG, fg=TEXT,
                 font=('Segoe UI', 19, 'bold')).pack(anchor='w', padx=22, pady=(20, 6))
        tk.Label(self, text='Compara su movimiento y elige el que quieres usar.', bg=BG, fg=MUTED).pack(anchor='w', padx=22)
        cards = tk.Frame(self, bg=BG)
        cards.pack(fill='both', expand=True, padx=16, pady=16)
        self.buttons = {}
        for column, (key, (name, description)) in enumerate(CORE_STYLES.items()):
            frame = tk.Frame(cards, bg='#030609', highlightthickness=1, highlightbackground='#243544')
            frame.grid(row=0, column=column, padx=5, sticky='nsew')
            color = {'resonancia': ACCENT, 'canalla': '#ffce77', 'umbral': '#ec94b2'}[key]
            tk.Label(frame, text=name, bg='#030609', fg=color, font=('Segoe UI', 15, 'bold')).pack(pady=(14, 0))
            canvas = tk.Canvas(frame, width=250, height=300, bg='#030609', highlightthickness=0)
            canvas.pack()
            tk.Label(frame, text=description, bg='#030609', fg=MUTED, wraplength=220,
                     justify='center', height=3).pack(padx=12)
            button = tk.Button(frame, text='Usar ' + name, command=lambda k=key: self.select(k),
                               bg='#192538', fg=color, relief='flat', padx=12, pady=8)
            button.pack(pady=(10, 16))
            self.buttons[key] = button
            self.cards[key] = ParticleCore(canvas, key)
        controls = tk.Frame(self, bg=BG)
        controls.pack(fill='x', padx=22, pady=(0, 10))
        tk.Label(controls, text='Probar movimiento:', bg=BG, fg=TEXT).pack(side='left', padx=(0, 12))
        self.state_choice = ttk.Combobox(controls, values=('En espera', 'Pensando', 'Escuchando', 'Hablando'),
                                         state='readonly', width=18)
        self.state_choice.set('En espera')
        self.state_choice.pack(side='left')
        self.notice = tk.StringVar(value='El cambio solo modifica el avatar. Tu voz y tus datos se conservan.')
        tk.Label(self, textvariable=self.notice, bg=BG, fg=MUTED, wraplength=760,
                 justify='left').pack(anchor='w', padx=22, pady=(0, 18))
        self.refresh_buttons()
        self.timer = self.after(50, self.animate)

    def refresh_buttons(self):
        for key, button in self.buttons.items():
            selected = self.app.settings['avatar_mode'] == 'abstract' and self.app.settings['core_style'] == key
            button.configure(text='Seleccionado ✓' if selected else 'Usar ' + CORE_STYLES[key][0])

    def select(self, key):
        updated = dict(self.app.settings, avatar_mode='abstract', core_style=key)
        try:
            save_settings(updated)
        except OSError:
            self.notice.set('No pude guardar el núcleo elegido. Inténtalo de nuevo.')
            return
        self.app.settings = updated
        self.app.load_avatar()
        self.refresh_buttons()
        self.notice.set(CORE_STYLES[key][0] + ' está seleccionado y guardado para la próxima vez.')

    def animate(self):
        if not self.winfo_exists():
            return
        state = {'En espera': 'idle', 'Pensando': 'thinking', 'Escuchando': 'listening', 'Hablando': 'speaking'}[self.state_choice.get()]
        seconds = time.monotonic() - self.started
        for core in self.cards.values():
            core.render(seconds, state)
        self.timer = self.after(90, self.animate)

    def destroy(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        super().destroy()
