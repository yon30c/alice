"""A core-first desktop shell, with a hidden chat drawer and discoverable tools."""
import tkinter as tk
from tkinter import ttk
from .theme import BG, PANEL, TEXT, MUTED, ACCENT, VIOLET


def tip(widget, text, root):
    popup = [None]
    timer = [None]
    def hide(event=None):
        if timer[0] is not None:
            root.after_cancel(timer[0])
            timer[0] = None
        if popup[0] is not None:
            popup[0].destroy()
            popup[0] = None
    def show():
        timer[0] = None
        if not widget.winfo_exists(): return
        window = popup[0] = tk.Toplevel(root)
        window.overrideredirect(True)
        window.attributes('-topmost', True)
        window.geometry(f'+{widget.winfo_rootx()}+{widget.winfo_rooty()+widget.winfo_height()+6}')
        tk.Label(window, text=text, bg=PANEL, fg=TEXT, padx=10, pady=7).pack()
    def enter(event):
        hide()
        timer[0] = root.after(450, show)
    widget.bind('<Enter>', enter)
    widget.bind('<Leave>', hide)
    widget.bind('<ButtonPress>', hide, add='+')


def control(parent, text, command):
    return tk.Button(parent, text=text, command=command, relief='flat', bd=0,
                     bg=PANEL, fg=TEXT, activebackground='#23334a', activeforeground=ACCENT,
                     padx=12, pady=8, cursor='hand2', font=('Segoe UI', 10))


def build_shell(app):
    root = app.root
    header = tk.Frame(root, bg=BG, padx=24, pady=14)
    header.pack(fill='x')
    tk.Label(header, text='B E N D E R', font=('Segoe UI', 14, 'bold'), bg=BG, fg=TEXT).pack(side='left')
    app.clock_text = tk.StringVar()
    tk.Label(header, textvariable=app.clock_text, font=('Segoe UI', 9), bg=BG, fg=MUTED).pack(side='left', padx=22)
    app.options_button = control(header, '☰', app.open_tools)
    app.options_button.configure(font=('Segoe UI', 15))
    app.options_button.pack(side='right')
    tip(app.options_button, 'Opciones: agenda, datos, núcleos, audio y ajustes', root)
    app.chat_button = control(header, '▤', app.toggle_chat)
    app.chat_button.configure(font=('Segoe UI', 15))
    app.chat_button.pack(side='right', padx=8)
    tip(app.chat_button, 'Mostrar u ocultar el chat', root)
    app.body = tk.Frame(root, bg=BG)
    app.body.pack(fill='both', expand=True, padx=20, pady=(0, 16))
    app.stage = tk.Frame(app.body, bg=BG)
    app.stage.pack(side='left', fill='both', expand=True)
    dock = tk.Frame(app.stage, bg=BG)
    dock.pack(side='bottom', pady=(5, 8))
    app.microphone_button = control(dock, '◉', app.toggle_voice_session)
    app.microphone_button.configure(font=('Segoe UI', 26), fg=ACCENT, padx=24, pady=5)
    app.microphone_button.pack(side='left', padx=8)
    tip(app.microphone_button, 'Iniciar o pausar conversación por voz · F8', root)
    app.stop_voice_button = control(dock, '■', app.stop_speaking)
    app.stop_voice_button.configure(font=('Segoe UI', 16), state='disabled')
    app.stop_voice_button.pack(side='left', padx=8)
    tip(app.stop_voice_button, 'Detener la respuesta de voz', root)
    app.status = tk.StringVar()
    tk.Label(app.stage, textvariable=app.status, bg=BG, fg=MUTED, font=('Segoe UI', 10),
             wraplength=600).pack(side='bottom', pady=4)
    app.session_text = tk.StringVar(value='Pulsa el micrófono o F8 para conversar')
    tk.Label(app.stage, textvariable=app.session_text, bg=BG, fg=ACCENT,
             font=('Segoe UI', 9)).pack(side='bottom', pady=(0, 6))
    app.canvas = tk.Canvas(app.stage, width=400, height=480, bg='#030609', highlightthickness=0)
    app.canvas.pack(fill='both', expand=True, pady=(4, 8))

    app.chat_visible = False
    app.chat_panel = chat = tk.Frame(app.body, bg=PANEL, width=390, padx=14, pady=14)
    chat.pack_propagate(False)
    top = tk.Frame(chat, bg=PANEL)
    top.pack(fill='x')
    tk.Label(top, text='CONVERSACIÓN', bg=PANEL, fg=TEXT, font=('Segoe UI', 11, 'bold')).pack(side='left')
    control(top, '×', app.toggle_chat).pack(side='right')
    app.model_label = tk.Label(chat, text=app.model_caption(), bg=PANEL, fg=MUTED,
                               font=('Segoe UI', 9), wraplength=350, anchor='w')
    app.model_label.pack(fill='x', pady=8)
    app.memory_status = tk.StringVar(value='Memoria: comprobando conexión…' if app.memory else 'Memoria desactivada')
    tk.Label(chat, textvariable=app.memory_status, bg=PANEL, fg=MUTED, wraplength=350,
             font=('Segoe UI', 9), anchor='w').pack(fill='x', pady=(0, 8))
    composer = tk.Frame(chat, bg=PANEL)
    composer.pack(side='bottom', fill='x')
    app.input = tk.Text(composer, height=3, wrap='word', bg='#142033', fg=TEXT,
                        insertbackground=ACCENT, relief='flat', padx=10, pady=8,
                        font=('Segoe UI', 10), undo=True)
    app.input.pack(fill='x', pady=(8, 6))
    app.input.bind('<Return>', app.enter)
    app.input.bind('<Shift-Return>', lambda event: None)
    app.voice_checkbox = tk.Checkbutton(composer, text='Leer respuestas', variable=app.voice_enabled,
                                       command=app.toggle_auto_voice, bg=PANEL, fg=TEXT,
                                       selectcolor=BG, activebackground=PANEL, font=('Segoe UI', 9))
    app.voice_checkbox.pack(side='left')
    app.send_button = control(composer, 'Enviar  →', app.send)
    app.send_button.configure(bg=ACCENT, fg=BG)
    app.send_button.pack(side='right')
    transcript_frame = tk.Frame(chat, bg=PANEL)
    transcript_frame.pack(fill='both', expand=True)
    scroll = ttk.Scrollbar(transcript_frame)
    scroll.pack(side='right', fill='y')
    app.transcript = tk.Text(transcript_frame, wrap='word', state='disabled', bg=PANEL, fg=TEXT,
                             relief='flat', padx=5, pady=8, font=('Segoe UI', 10), spacing3=10,
                             yscrollcommand=scroll.set, cursor='arrow', width=28, height=7)
    app.transcript.pack(fill='both', expand=True)
    scroll.configure(command=app.transcript.yview)
    for role, color in (('BENDER', ACCENT), ('TÚ', VIOLET), ('AVISO', '#e8a58a')):
        app.transcript.tag_configure(role, foreground=color, font=('Segoe UI', 9, 'bold'))
    app.transcript.tag_configure('body', foreground=TEXT)
    app.privacy_text = tk.StringVar(value=app.privacy_caption())
    # Existing utilities remain available in the compact drawer and the menu.
    utilities = tk.Frame(chat, bg=PANEL)
    utilities.pack(side='bottom', fill='x', before=composer)
    app.settings_button = control(utilities, 'Ajustes', app.open_settings)
    app.audio_settings_button = control(utilities, 'Audio', app.open_audio_settings)
    app.memory_button = control(utilities, 'Mis datos', app.open_memory)
    app.clear_button = control(utilities, 'Nueva charla', app.new_chat)
    for index, widget in enumerate((app.settings_button, app.audio_settings_button, app.memory_button, app.clear_button)):
        widget.grid(row=index//2, column=index%2, sticky='ew', padx=2, pady=2)
    utilities.columnconfigure(0, weight=1)
    utilities.columnconfigure(1, weight=1)
    app.agenda_button = control(utilities, 'Agenda', app.agenda.open)
    app.agenda_button.grid(row=2, column=0, columnspan=2, sticky='ew', pady=2)
    root.bind('<F8>', lambda event: app.toggle_voice_session())
    root.bind('<Escape>', lambda event: app.pause_voice_session())
