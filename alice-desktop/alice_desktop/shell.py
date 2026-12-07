"""Alice Desktop shell: collapsible canonical conversation drawer and chat layout."""
import tkinter as tk
from tkinter import ttk

from .theme import ACCENT, BG, MUTED, PANEL, TEXT, VIOLET
from .tooltip import ToolTip


def build_shell(app):
    root = app.root
    header = tk.Frame(root, bg=BG, padx=22, pady=14)
    header.pack(fill="x")

    app.conversations_button = tk.Button(
        header, text="☰", command=app.toggle_conversations,
        bg=PANEL, fg=TEXT, activebackground="#23334a",
        relief="flat", padx=11, pady=7, cursor="hand2",
    )
    app.conversations_button.pack(side="left", padx=(0, 12))
    app.menu_button = tk.Menubutton(
        header, text="Menú ▾", bg=PANEL, fg=TEXT,
        activebackground="#23334a", relief="flat",
        padx=11, pady=7, cursor="hand2",
    )
    app.main_menu = tk.Menu(
        app.menu_button, tearoff=False, bg=PANEL, fg=TEXT,
        activebackground="#254354", activeforeground="#ffffff",
        relief="flat", borderwidth=0,
    )
    app.main_menu.add_command(label="Nueva conversación", command=app.new_chat)
    app.main_menu.add_command(label="Actualizar conversaciones", command=app.refresh_conversations)
    app.main_menu.add_separator()
    app.main_menu.add_command(label="Mostrar/ocultar conversaciones", command=app.toggle_conversations)
    app.main_menu.add_command(label="Cambiar núcleo", command=app.open_core_picker)
    app.main_menu.add_command(label="Ajustes", command=app.open_settings)
    app.main_menu.add_separator()
    app.main_menu.add_command(label="Salir", command=app.close)
    app.menu_button.configure(menu=app.main_menu)
    app.menu_button.pack(side="left")
    tk.Label(
        header, text="A L I C E", bg=BG, fg=TEXT,
        font=("Segoe UI", 14, "bold"),
    ).pack(side="left")
    app.status = tk.StringVar(value="Conectada al Gateway cuando envíes un mensaje")
    tk.Label(
        header, textvariable=app.status, bg=BG, fg=MUTED,
        font=("Segoe UI", 9),
    ).pack(side="left", padx=22)

    app.clock = tk.StringVar(value="--:--")
    app.clock_label = tk.Label(
        header, textvariable=app.clock, bg=BG, fg=ACCENT,
        font=("Segoe UI", 10, "bold"),
    )
    app.clock_label.pack(side="right", padx=(14, 2))
    app.core_button = tk.Button(
        header, text="Núcleo", command=app.open_core_picker,
        bg=PANEL, fg=TEXT, activebackground="#23334a",
        relief="flat", padx=12, pady=7, cursor="hand2",
    )
    app.core_button.pack(side="right")
    app.settings_button = tk.Button(
        header, text="Ajustes", command=app.open_settings,
        bg=PANEL, fg=TEXT, activebackground="#23334a",
        relief="flat", padx=12, pady=7, cursor="hand2",
    )
    app.settings_button.pack(side="right", padx=8)

    body = tk.Frame(root, bg=BG)
    body.pack(fill="both", expand=True, padx=20, pady=(0, 16))

    app.conversation_sidebar = tk.Frame(
        body, bg=PANEL, width=220, padx=10, pady=12,
    )
    app.conversation_sidebar.pack(side="left", fill="y", padx=(0, 12))
    app.conversation_sidebar.pack_propagate(False)
    sidebar_heading = tk.Frame(app.conversation_sidebar, bg=PANEL)
    sidebar_heading.pack(fill="x", pady=(0, 8))
    tk.Label(
        sidebar_heading, text="CONVERSACIONES", bg=PANEL, fg=TEXT,
        font=("Segoe UI", 9, "bold"),
    ).pack(side="left")
    app.refresh_conversations_button = tk.Button(
        sidebar_heading, text="↻", command=app.refresh_conversations,
        bg=PANEL, fg=MUTED, activebackground="#23334a",
        relief="flat", padx=7, pady=3, cursor="hand2",
    )
    app.refresh_conversations_button.pack(side="right")
    list_frame = tk.Frame(app.conversation_sidebar, bg=PANEL)
    list_frame.pack(fill="both", expand=True)
    app.conversation_list = tk.Listbox(
        list_frame, bg=PANEL, fg=TEXT, selectbackground="#254354",
        selectforeground="#ffffff", activestyle="none", relief="flat",
        borderwidth=0, highlightthickness=0, font=("Segoe UI", 9),
        exportselection=False,
    )
    list_scroll = ttk.Scrollbar(
        list_frame, orient="vertical", command=app.conversation_list.yview,
    )
    app.conversation_list.configure(yscrollcommand=list_scroll.set)
    app.conversation_list.pack(side="left", fill="both", expand=True)
    list_scroll.pack(side="right", fill="y")
    app.conversation_list.bind("<<ListboxSelect>>", app.select_conversation)
    app.conversation_items = []
    app.conversation_list_status = tk.StringVar(value="Cargando conversaciones…")
    tk.Label(
        app.conversation_sidebar, textvariable=app.conversation_list_status,
        bg=PANEL, fg=MUTED, wraplength=190, justify="left",
        font=("Segoe UI", 8),
    ).pack(fill="x", pady=(8, 0))

    stage = tk.Frame(body, bg=BG)
    app.stage = stage
    stage.pack(side="left", fill="both", expand=True)
    app.canvas = tk.Canvas(
        stage, width=300, height=380, bg="#030609", highlightthickness=0,
    )
    app.canvas.pack(fill="both", expand=True, pady=(4, 8))
    app.core_state = tk.StringVar(value="En espera")
    tk.Label(
        stage, textvariable=app.core_state, bg=BG, fg=ACCENT,
        font=("Segoe UI", 10),
    ).pack(pady=(0, 8))

    panel = tk.Frame(body, bg=PANEL, width=420, padx=14, pady=14)
    panel.pack(side="right", fill="both", padx=(12, 0))
    panel.pack_propagate(False)
    tk.Label(
        panel, text="CONVERSACIÓN", bg=PANEL, fg=TEXT,
        font=("Segoe UI", 11, "bold"),
    ).pack(anchor="w", pady=(0, 8))
    app.transcript = tk.Text(
        panel, wrap="word", state="disabled", bg=PANEL, fg=TEXT,
        relief="flat", padx=5, pady=8, font=("Segoe UI", 10),
        spacing3=9, cursor="arrow",
    )
    scroll = ttk.Scrollbar(panel, command=app.transcript.yview)
    app.transcript.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    for role, color in (("ALICE", ACCENT), ("TÚ", VIOLET), ("SISTEMA", "#e8a58a")):
        app.transcript.tag_configure(
            role, foreground=color, font=("Segoe UI", 9, "bold"),
        )
    app.transcript.tag_configure("body", foreground=TEXT)

    app.restore_notice = tk.StringVar(
        value="El historial permanece en Alice y se recupera desde el Gateway al iniciar."
    )
    app.restore_notice_label = tk.Label(
        panel, textvariable=app.restore_notice, bg=PANEL, fg=MUTED,
        wraplength=360, justify="left", font=("Segoe UI", 8),
    )
    app.restore_notice_label.pack(fill="x", pady=(8, 4))
    composer = tk.Frame(panel, bg=PANEL)
    composer.pack(fill="x", pady=(8, 0))
    app.input = tk.Text(
        composer, height=4, wrap="word", bg="#142033", fg=TEXT,
        insertbackground=ACCENT, relief="flat", padx=10, pady=8,
        font=("Segoe UI", 10), undo=True,
    )
    app.input.pack(fill="x", pady=(0, 8))
    app.input.bind("<Control-Return>", app.send_event)
    actions = tk.Frame(composer, bg=PANEL)
    actions.pack(fill="x")
    utility_actions = tk.Frame(composer, bg=PANEL)
    utility_actions.pack(fill="x", pady=(6, 0))
    app.new_chat_button = tk.Button(
        utility_actions, text="Nueva conversación", command=app.new_chat,
        bg=PANEL, fg=MUTED, activebackground="#23334a",
        relief="flat", padx=8, pady=7, cursor="hand2",
    )
    app.new_chat_button.pack(side="left")
    app.retry_button = tk.Button(
        utility_actions, text="Reintentar", command=app.retry,
        bg="#25354a", fg=TEXT, activebackground="#334a63",
        relief="flat", padx=10, pady=7, state="disabled",
    )
    app.retry_button.pack(side="left", padx=6)
    app.send_button = tk.Button(
        actions, text="Enviar  →", command=app.send,
        bg=ACCENT, fg=BG, activebackground="#7af1f3",
        relief="flat", padx=14, pady=7,
    )
    app.send_button.pack(side="right")
    app.stop_audio_button = tk.Button(
        actions, text="Interrumpir", command=app.stop_audio,
        bg="#49303a", fg=TEXT, activebackground="#69414d",
        relief="flat", padx=10, pady=7, state="disabled",
    )
    app.stop_audio_button.pack(side="left", padx=6)
    app.mic_button = tk.Button(
        actions, text="◉ Mantener para hablar",
        bg="#25354a", fg=TEXT, activebackground="#334a63",
        relief="flat", padx=10, pady=7, cursor="hand2",
    )
    app.mic_button.pack(side="left", padx=6)
    app.mic_button.bind("<ButtonPress-1>", app.ptt_press)
    app.mic_button.bind("<ButtonRelease-1>", app.ptt_release)

    app.mic_button.bind("<Leave>", app.ptt_release)

    # Reserve space for fixed controls before the transcript expands. Otherwise,
    # the disabled panel propagation can push the composer below the window.
    app.transcript.pack(fill="both", expand=True)

    app.tooltips = [
        ToolTip(app.conversations_button, "Mostrar u ocultar el historial de conversaciones."),
        ToolTip(app.menu_button, "Acciones y navegación de Alice Desktop."),
        ToolTip(app.settings_button, "Preferencias de ventana y audio."),
        ToolTip(app.core_button, "Cambiar la apariencia del núcleo animado."),
        ToolTip(app.clock_label, "Hora local de este equipo."),
        ToolTip(app.refresh_conversations_button, "Actualizar la lista desde el Gateway."),
        ToolTip(app.conversation_list, "Selecciona una conversación para recuperar su historial desde Alice."),
        ToolTip(app.input, "Escribe aquí. Ctrl+Enter envía el mensaje."),
        ToolTip(app.new_chat_button, "Crear una conversación nueva en el Gateway."),
        ToolTip(app.retry_button, "Reintentar el último turno conservando su request_id."),
        ToolTip(app.send_button, "Enviar el mensaje a Alice (Ctrl+Enter)."),
        ToolTip(app.stop_audio_button, "Interrumpir la generación o reproducción de voz."),
        ToolTip(app.mic_button, "Mantén pulsado mientras hablas y suelta para transcribir."),
    ]
