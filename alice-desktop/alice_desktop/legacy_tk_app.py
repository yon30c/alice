"""Legacy Tkinter interface retained while the PySide6 client is validated."""
import os
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from .audio import DesktopAudioError, list_audio_devices, play_pcm, record_wav, split_speech_text
from .core_picker import CorePicker
from .gateway import ConversationMissing, GatewayCancelled, GatewayClient, GatewayError, PendingTurn
from .preferences import DEFAULTS, TTS_VOICES, load_settings, save_settings
from .shell import build_shell
from .theme import BG, apply_theme
from .tooltip import ToolTip
from .visual import ParticleCore


class AliceDesktop:
    def __init__(self, root):
        self.root = root
        self.root.title("Alice")
        self.root.geometry("1120x760")
        self.root.minsize(900, 620)
        self.root.configure(bg=BG)
        apply_theme(root)

        self.settings = load_settings()
        self.client = GatewayClient(
            base_url=os.getenv("ALICE_GATEWAY_URL") or self.settings.get("gateway_url"),
            api_key=os.getenv("ALICE_API_KEY", ""),
        )
        self.conversation_id = self.settings.get("conversation_id")
        self.conversation_action = "continue" if self.conversation_id else "create"
        if not self.conversation_id:
            self.conversation_id = self.client.new_conversation_id()
        self.pending_turn = None
        self.active_background_work = {}
        self.last_seen_sequence = 0
        self.visible_message_sequences = set()
        self.visible_final_request_ids = set()
        self.progress_poll_interval_ms = 3000
        self.progress_refresh_in_flight = False
        self.busy = False
        self.restoring = bool(self.settings.get("conversation_id"))
        self.closed = False
        self.events = queue.Queue()
        self.started = time.monotonic()
        self.core_picker = None
        self.record_stop = None
        self.recording = False
        self.record_cancelled = False
        self.speech_stop = None
        self.speaking = False
        self.chat_cancel = None
        self.stream_active = False

        build_shell(self)
        self.root.attributes("-topmost", self.settings.get("topmost", False))
        self.load_avatar()
        if self.restoring:
            self.status.set("Recuperando historial…")
            self.send_button.configure(state="disabled")
            self.start_restore()
        else:
            self.append_message(
                "SISTEMA",
                "Alice Desktop está lista. Escribe un mensaje y pulsa Enviar "
                "(Ctrl+Enter también funciona).",
            )
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Escape>", lambda event: self.stop_audio())
        self.root.after(80, self.poll_events)
        self.root.after(50, self.animate)
        self.update_clock()
        self.refresh_conversations()
        if len(self.client.api_key) < 32:
            self.status.set("Configura URL y API key en Ajustes")
            self.root.after(250, self.open_settings)

    def append_message(self, role, content):
        self.transcript.configure(state="normal")
        self.transcript.insert("end", role + "\n", role)
        self.transcript.insert("end", content.strip() + "\n\n", "body")
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def load_avatar(self):
        if hasattr(self, "core"):
            self.core = None
        for item in self.canvas.find_all():
            self.canvas.delete(item)
        self.core = ParticleCore(
            self.canvas, self.settings.get("core_style", "resonancia"),
        )

    def set_core_state(self, state):
        labels = {
            "idle": "En espera",
            "thinking": "Pensando",
            "listening": "Escuchando",
            "speaking": "Respondiendo",
        }
        self.core_state.set(labels.get(state, "En espera"))
        self.visual_state = state

    def open_core_picker(self):
        if self.core_picker is not None and self.core_picker.winfo_exists():
            self.core_picker.lift()
            return
        self.core_picker = CorePicker(self)

    def open_settings(self):
        window = tk.Toplevel(self.root)
        window.title("Conexión y ajustes de Alice")
        window.configure(bg=BG)
        window.resizable(False, False)
        window.transient(self.root)
        frame = tk.Frame(window, bg=BG, padx=24, pady=22)
        frame.pack(fill="both", expand=True)

        tk.Label(
            frame, text="Conexión con Alice", bg=BG, fg="#2ce0e9",
            font=("Segoe UI", 17, "bold"),
        ).pack(anchor="w", pady=(0, 12))

        tk.Label(frame, text="URL del Gateway", bg=BG, fg="#e0eef5").pack(anchor="w")
        gateway_url = tk.StringVar(value=self.client.base_url)
        gateway_entry = tk.Entry(
            frame, textvariable=gateway_url, width=54,
            bg="#142033", fg="#e0eef5", insertbackground="#2ce0e9",
            relief="flat",
        )
        gateway_entry.pack(fill="x", pady=(3, 10), ipady=6)

        tk.Label(frame, text="API key", bg=BG, fg="#e0eef5").pack(anchor="w")
        api_key = tk.StringVar()
        api_entry = tk.Entry(
            frame, textvariable=api_key, show="*", width=54,
            bg="#142033", fg="#e0eef5", insertbackground="#2ce0e9",
            relief="flat",
        )
        api_entry.pack(fill="x", pady=(3, 3), ipady=6)
        tk.Label(
            frame,
            text="La clave no se guarda en disco. Si la dejas vacía, se conserva la clave de esta sesión.",
            bg=BG, fg="#8298ad", wraplength=430, justify="left",
            font=("Segoe UI", 8),
        ).pack(anchor="w")

        connection_status = tk.StringVar(value="Introduce los datos y pulsa «Probar conexión».")
        tk.Label(
            frame, textvariable=connection_status, bg=BG, fg="#a8bacb",
            wraplength=430, justify="left", font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(8, 4))

        topmost = tk.BooleanVar(value=self.settings.get("topmost", False))
        topmost_control = tk.Checkbutton(
            frame, text="Mantener Alice sobre otras ventanas",
            variable=topmost, bg=BG, fg="#e0eef5", selectcolor="#0d1420",
            activebackground=BG,
        )
        topmost_control.pack(anchor="w", pady=(12, 4))
        voice_enabled = tk.BooleanVar(value=self.settings.get("voice_enabled", True))
        voice_control = tk.Checkbutton(
            frame, text="Leer las respuestas de Alice en voz alta",
            variable=voice_enabled, bg=BG, fg="#e0eef5", selectcolor="#0d1420",
            activebackground=BG,
        )
        voice_control.pack(anchor="w", pady=4)

        tk.Label(frame, text="Voz de Alice", bg=BG, fg="#e0eef5").pack(anchor="w", pady=(8, 0))
        voice_label_by_id = {voice_id: label for label, voice_id in TTS_VOICES.items()}
        selected_voice_label = voice_label_by_id.get(
            self.settings.get("tts_voice"), next(iter(TTS_VOICES))
        )
        voice_choice = tk.StringVar(value=selected_voice_label)
        voice_box = ttk.Combobox(
            frame, textvariable=voice_choice, values=list(TTS_VOICES),
            state="readonly", width=48,
        )
        voice_box.pack(fill="x", pady=(3, 6))

        tk.Label(
            frame, text="Dispositivos de audio", bg=BG, fg="#2ce0e9",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", pady=(14, 8))
        try:
            devices = list_audio_devices()
            audio_error = None
        except DesktopAudioError as exc:
            devices = []
            audio_error = str(exc)

        default_label = "Predeterminado de Windows"
        input_choices = [default_label] + [
            f'{item["index"]}: {item["name"]}'
            for item in devices if item["input_channels"] > 0
        ]
        output_choices = [default_label] + [
            f'{item["index"]}: {item["name"]}'
            for item in devices if item["output_channels"] > 0
        ]
        device_by_label = {
            f'{item["index"]}: {item["name"]}': item["index"] for item in devices
        }

        def current_label(key, choices):
            selected = self.settings.get(key)
            if selected is None:
                return default_label
            for label, index in device_by_label.items():
                if index == selected and label in choices:
                    return label
            return default_label

        input_choice = tk.StringVar(value=current_label("input_device", input_choices))
        output_choice = tk.StringVar(value=current_label("output_device", output_choices))

        tk.Label(frame, text="Micrófono", bg=BG, fg="#e0eef5").pack(anchor="w")
        input_box = ttk.Combobox(
            frame, textvariable=input_choice, values=input_choices,
            state="readonly", width=48,
        )
        input_box.pack(fill="x", pady=(3, 10))
        tk.Label(frame, text="Salida de audio", bg=BG, fg="#e0eef5").pack(anchor="w")
        output_box = ttk.Combobox(
            frame, textvariable=output_choice, values=output_choices,
            state="readonly", width=48,
        )
        output_box.pack(fill="x", pady=(3, 8))

        note = audio_error or "El reconocimiento y la síntesis siguen ejecutándose en el Gateway de Debian."
        tk.Label(
            frame, text=note, bg=BG, fg="#8298ad",
            wraplength=430, justify="left", font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(4, 0))

        def resolve_device(choice):
            return device_by_label.get(choice)

        def build_candidate():
            secret = api_key.get().strip() or self.client.api_key
            if len(secret) < 32:
                raise GatewayError("Introduce una API key válida de al menos 32 caracteres.")
            return GatewayClient(base_url=gateway_url.get().strip(), api_key=secret)

        def test_connection(candidate=None):
            try:
                target = candidate or build_candidate()
            except GatewayError as exc:
                connection_status.set(str(exc))
                return
            connection_status.set("Probando URL, autenticación y almacenamiento de conversaciones…")
            test_button.configure(state="disabled")

            def work():
                try:
                    result = target.test_connection()
                    self.events.put(("connection_test_ok", target, result))
                except GatewayError as exc:
                    self.events.put(("connection_test_error", target, str(exc)))

            threading.Thread(target=work, name="alice-connection-test", daemon=True).start()

        def save():
            try:
                candidate = build_candidate()
                updated = dict(
                    self.settings,
                    gateway_url=candidate.base_url,
                    topmost=topmost.get(),
                    voice_enabled=voice_enabled.get(),
                    tts_voice=TTS_VOICES.get(voice_choice.get(), DEFAULTS["tts_voice"]),
                    input_device=resolve_device(input_choice.get()),
                    output_device=resolve_device(output_choice.get()),
                )
                saved = save_settings(updated)
            except (GatewayError, OSError, ValueError) as exc:
                messagebox.showerror("Ajustes", str(exc), parent=window)
                return
            self.settings = saved
            self.client = candidate
            self.root.attributes("-topmost", self.settings["topmost"])
            connection_status.set("Configuración guardada. Comprobando conexión…")
            test_connection(candidate)

        connection_actions = tk.Frame(frame, bg=BG)
        connection_actions.pack(fill="x", pady=(8, 4))
        test_button = tk.Button(
            connection_actions, text="Probar conexión",
            command=test_connection, bg="#25354a", fg="#e0eef5",
            activebackground="#334a63", relief="flat", padx=14, pady=8,
        )
        test_button.pack(side="left")
        save_button = tk.Button(
            connection_actions, text="Guardar conexión y preferencias",
            command=save, bg="#2ce0e9", fg=BG, relief="flat", padx=14, pady=8,
        )
        save_button.pack(side="right")

        self.settings_tooltips = [
            ToolTip(gateway_entry, "Dirección HTTP o HTTPS del Gateway de Alice en Debian."),
            ToolTip(api_entry, "Clave Bearer configurada en el Gateway. Solo se conserva en memoria."),
            ToolTip(test_button, "Comprueba conectividad, API key y almacenamiento persistente."),
            ToolTip(save_button, "Guarda la URL y preferencias; la API key solo queda en memoria."),
            ToolTip(topmost_control, "Mantiene la ventana de Alice por encima de otras aplicaciones."),
            ToolTip(voice_control, "Activa o desactiva la lectura de respuestas mediante Phonon en Debian."),
            ToolTip(voice_box, "Selecciona la voz de Phonon que Alice utilizará en las respuestas."),
            ToolTip(input_box, "Selecciona el micrófono que Windows usará para pulsar para hablar."),
            ToolTip(output_box, "Selecciona el dispositivo donde se reproducirá la voz de Alice."),
        ]
        self.connection_settings_status = connection_status
        self.connection_settings_test_button = test_button
        window.grab_set()

    def update_clock(self):
        """Display the Windows local clock; Gateway timestamps remain UTC."""
        if self.closed:
            return
        self.clock.set(datetime.now().astimezone().strftime("%H:%M"))
        self.root.after(1000, self.update_clock)

    def toggle_conversations(self):
        """Show or hide the server-owned conversation drawer."""
        if self.conversation_sidebar.winfo_manager():
            self.conversation_sidebar.pack_forget()
            self.conversations_button.configure(text="☰")
        else:
            self.conversation_sidebar.pack(
                side="left", before=self.stage, fill="y", padx=(0, 12),
            )
            self.conversations_button.configure(text="×")

    def refresh_conversations(self):
        """Fetch the canonical conversation index on a worker thread."""
        self.conversation_list_status.set("Actualizando…")

        def work():
            try:
                items = self.client.list_conversations()
                self.events.put(("conversation_list", None, items))
            except GatewayError as exc:
                self.events.put(("conversation_list_error", None, str(exc)))

        threading.Thread(
            target=work, name="alice-conversation-index", daemon=True,
        ).start()

    def select_conversation(self, event=None):
        selection = self.conversation_list.curselection()
        if not selection or self.busy or self.restoring:
            return
        index = selection[0]
        if index >= len(self.conversation_items):
            return
        item = self.conversation_items[index]
        target_id = item["conversation_id"]
        if target_id == self.conversation_id:
            return
        if self.pending_turn is not None:
            if not messagebox.askyesno(
                "Turno pendiente",
                "Hay un turno sin respuesta confirmada. Si cambias de conversación, "
                "no podrás reintentarlo desde esta ventana. ¿Continuar?",
                parent=self.root,
            ):
                return
        if self.speaking:
            self.stop_audio()
        self.pending_turn = None
        self.active_background_work.clear()
        self.last_seen_sequence = 0
        self.visible_message_sequences.clear()
        self.visible_final_request_ids.clear()
        self.retry_button.configure(state="disabled")
        self.conversation_id = target_id
        self.conversation_action = "continue"
        try:
            self.settings = save_settings(
                dict(self.settings, conversation_id=target_id),
            )
        except (OSError, ValueError):
            self.append_message(
                "SISTEMA",
                "No pude guardar localmente la conversación seleccionada. "
                "El historial sigue intacto en el Gateway.",
            )
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")
        self.restoring = True
        self.send_button.configure(state="disabled")
        self.status.set("Recuperando conversación…")
        self.start_restore()

    def start_restore(self):
        """Restore the visible transcript without moving history to the PC."""
        conversation_id = self.conversation_id
        def work():
            try:
                messages = self.client.get_transcript(conversation_id)
                self.events.put(("restored", None, messages))
            except ConversationMissing as exc:
                self.events.put(("restore_missing", None, str(exc)))
            except GatewayError as exc:
                self.events.put(("restore_error", None, str(exc)))
        threading.Thread(target=work, name="alice-transcript-restore", daemon=True).start()

    def start_progress_refresh(self):
        """Poll background work without holding the foreground chat input."""
        if (
            self.closed or not self.active_background_work
            or self.progress_refresh_in_flight
        ):
            return
        self.progress_refresh_in_flight = True
        conversation_id = self.conversation_id

        def work():
            try:
                messages = self.client.get_transcript(
                    conversation_id, after_sequence=self.last_seen_sequence,
                )
                self.events.put(("progress_refresh", conversation_id, messages))
            except GatewayError:
                self.events.put(("progress_refresh", conversation_id, []))

        threading.Thread(
            target=work, name="alice-work-progress-refresh", daemon=True,
        ).start()

    def ptt_press(self, event=None):
        if self.busy or self.restoring or self.recording or self.speaking or self.pending_turn is not None:
            return "break"
        self.stop_audio()
        self.record_stop = threading.Event()
        self.record_cancelled = False
        self.recording = True
        self.mic_button.configure(text="Escuchando…", bg="#285b62")
        self.status.set("Escuchando · suelta para transcribir")
        self.set_core_state("listening")
        stop_event = self.record_stop

        def work():
            try:
                wav_bytes = record_wav(stop_event, device=self.settings.get("input_device"))
                if wav_bytes and not self.record_cancelled:
                    self.events.put(("transcribing", None, None))
                    transcript = self.client.transcribe_audio(wav_bytes)
                    if self.record_cancelled:
                        self.events.put(("audio_cancelled", None, None))
                    elif not transcript:
                        raise DesktopAudioError("No pude reconocer palabras. Intenta otra vez.")
                    else:
                        self.events.put(("transcribed", None, transcript))
                elif self.record_cancelled:
                    self.events.put(("audio_cancelled", None, None))
                else:
                    raise DesktopAudioError("La grabación no contiene audio.")
            except (DesktopAudioError, GatewayError) as exc:
                self.events.put(("audio_error", None, str(exc)))
            except Exception:
                self.events.put(("audio_error", None, "No pude completar la captura o el reconocimiento de voz."))
        threading.Thread(target=work, name="alice-push-to-talk", daemon=True).start()
        return "break"

    def ptt_release(self, event=None):
        if self.recording and self.record_stop is not None:
            self.record_stop.set()
            self.mic_button.configure(text="Procesando voz…", bg="#25354a")
            self.status.set("Enviando grabación al Gateway…")
        return "break"

    def stop_audio(self):
        if self.recording:
            self.record_cancelled = True
        if self.busy and self.chat_cancel is not None:
            self.chat_cancel.set()
            self.client.cancel_chat()
            self.status.set("Interrumpiendo la respuesta de Alice…")
        if self.speech_stop is not None:
            self.speech_stop.set()
        if self.record_stop is not None:
            self.record_stop.set()
        if self.speaking:
            self.status.set("Deteniendo reproducción…")
            self.stop_audio_button.configure(state="disabled")
        return "break"

    def start_speech(self, text):
        if not self.settings.get("voice_enabled", True) or not text.strip():
            return
        self.stop_audio()
        stop_event = threading.Event()
        self.speech_stop = stop_event
        self.speaking = True
        self.stop_audio_button.configure(state="normal")
        self.status.set("Alice está hablando…")
        self.set_core_state("speaking")

        def work():
            try:
                def pcm_chunks():
                    for part in split_speech_text(text):
                        if stop_event.is_set():
                            return
                        yield from self.client.stream_speech(
                            part,
                            stop_event,
                            voice=self.settings.get("tts_voice"),
                        )
                play_pcm(pcm_chunks(), stop_event, device=self.settings.get("output_device"))
                self.events.put(("speech_stopped" if stop_event.is_set() else "speech_done", None, None))
            except (DesktopAudioError, GatewayError) as exc:
                self.events.put(("speech_error", None, str(exc)))
            except Exception:
                self.events.put(("speech_error", None, "No pude reproducir la respuesta de Alice."))
        threading.Thread(target=work, name="alice-phonon-playback", daemon=True).start()

    def send_event(self, event=None):
        self.send()
        return "break"

    def send(self):
        if self.busy or self.restoring or self.pending_turn is not None:
            return
        if self.speaking:
            self.stop_audio()
        content = self.input.get("1.0", "end-1c").strip()
        if not content:
            return
        try:
            self.settings = save_settings(
                dict(self.settings, conversation_id=self.conversation_id),
            )
            self.pending_turn = self.client.prepare_turn(
                self.conversation_id, self.conversation_action, content,
            )
        except (GatewayError, OSError, ValueError) as exc:
            self.append_message("SISTEMA", f"No pude preparar el envío de forma segura: {exc}")
            return
        self.input.delete("1.0", "end")
        self.append_message("TÚ", content)
        self.submit_pending()

    def retry(self):
        if self.busy or self.pending_turn is None:
            return
        self.submit_pending()

    def submit_pending(self):
        turn = self.pending_turn
        if turn is None or self.busy:
            return
        self.busy = True
        self.send_button.configure(state="disabled")
        self.retry_button.configure(state="disabled")
        self.new_chat_button.configure(state="disabled")
        self.status.set("Alice está pensando…")
        self.set_core_state("thinking")
        self.chat_cancel = threading.Event()
        self.stream_active = False
        self.stop_audio_button.configure(text="Interrumpir", state="normal")

        def work():
            try:
                answer = self.client.complete_stream(
                    turn,
                    lambda delta: self.events.put(("chat_delta", turn, delta)),
                    self.chat_cancel,
                )
                self.events.put((
                    "success", turn, (*answer, self.client.last_work_request_id)
                ))
            except GatewayCancelled as exc:
                self.events.put(("cancelled", turn, str(exc)))
            except GatewayError as exc:
                self.events.put(("error", turn, str(exc)))
            except Exception:
                self.events.put((
                    "error", turn,
                    "Ocurrió un error inesperado en el cliente. El turno queda "
                    "pendiente y conserva su identificador para reintentar.",
                ))

        threading.Thread(target=work, name="alice-gateway", daemon=True).start()

    def append_stream_delta(self, delta):
        self.transcript.configure(state="normal")
        if not self.stream_active:
            self.transcript.mark_set("alice_stream_start", "end-1c")
            self.transcript.mark_gravity("alice_stream_start", "left")
            self.transcript.insert("end", "ALICE\n", "ALICE")
            self.stream_active = True
        self.transcript.insert("end", delta, "body")
        self.transcript.see("end")
        self.transcript.configure(state="disabled")

    def finish_stream(self, keep):
        if self.stream_active:
            self.transcript.configure(state="normal")
            if keep:
                self.transcript.insert("end", "\n\n")
            else:
                self.transcript.delete("alice_stream_start", "end")
            self.transcript.mark_unset("alice_stream_start")
            self.transcript.configure(state="disabled")
            self.stream_active = False

    def poll_events(self):
        if self.closed:
            return
        try:
            while True:
                event, turn, value = self.events.get_nowait()
                if event in ("connection_test_ok", "connection_test_error"):
                    try:
                        connection_status = getattr(self, "connection_settings_status", None)
                        if connection_status is not None:
                            connection_status.set(value)
                        test_button = getattr(self, "connection_settings_test_button", None)
                        if test_button is not None and test_button.winfo_exists():
                            test_button.configure(state="normal")
                    except tk.TclError:
                        pass
                    if event == "connection_test_ok":
                        self.client = turn
                        self.status.set("Conexión con Alice correcta")
                        self.refresh_conversations()
                        if self.settings.get("conversation_id"):
                            self.restoring = True
                            self.send_button.configure(state="disabled")
                            self.start_restore()
                    else:
                        self.status.set("No se pudo conectar con Alice")
                    continue
                if event == "conversation_list":
                    self.conversation_items = value
                    self.conversation_list.delete(0, "end")
                    for item in value:
                        title = " ".join(item["title"].split())
                        if len(title) > 27:
                            title = title[:26] + "…"
                        self.conversation_list.insert("end", title or "Conversación")
                    self.conversation_list_status.set(
                        f"{len(value)} conversaciones" if value else "Aún no hay conversaciones"
                    )
                    continue
                if event == "conversation_list_error":
                    self.conversation_list_status.set("No se pudo cargar la lista")
                    self.status.set(value)
                    continue
                if event in ("restored", "restore_missing", "restore_error"):
                    self.restoring = False
                    if event == "restored":
                        self.last_seen_sequence = 0
                        self.visible_message_sequences.clear()
                        self.active_background_work.clear()
                        for message in value:
                            role = "TÚ" if message["role"] == "user" else "ALICE"
                            self.append_message(role, message["content"])
                            self.last_seen_sequence = max(
                                self.last_seen_sequence, message["sequence"]
                            )
                            self.visible_message_sequences.add(message["sequence"])
                            if message.get("role") == "assistant" and message.get("message_type") == "assistant_final":
                                self.visible_final_request_ids.add(message["request_id"])
                        active_work = [
                            message for message in value
                            if message["role"] == "user"
                            and message["request_has_work"]
                            and message["request_status"] == "processing"
                            and message["request_lease_active"]
                        ]
                        self.active_background_work = {
                            message["request_id"]: PendingTurn(
                                self.conversation_id, message["request_id"],
                                "continue", message["content"],
                            )
                            for message in active_work
                        }
                        active_normal = next((
                            message for message in reversed(value)
                            if message["role"] == "user"
                            and message["request_status"] == "processing"
                            and message["request_lease_active"]
                            and not message["request_has_work"]
                        ), None)
                        failed_work = next((
                            message for message in reversed(value)
                            if message["role"] == "user"
                            and message["request_has_work"]
                            and (
                                message["request_status"] == "failed"
                                or (
                                    message["request_status"] == "processing"
                                    and not message["request_lease_active"]
                                )
                            )
                        ), None)
                        incomplete = next((
                            message for message in reversed(value)
                            if message["role"] == "user"
                            and not message["request_has_work"]
                            and (
                                message["request_status"] == "failed"
                                or (
                                    message["request_status"] == "processing"
                                    and not message["request_lease_active"]
                                )
                            )
                        ), None)
                        if self.active_background_work:
                            self.pending_turn = None
                            self.retry_button.configure(state="disabled")
                            self.send_button.configure(state="normal")
                            self.status.set("Alice sigue trabajando · puedes conversar")
                            self.progress_poll_interval_ms = 3000
                            self.root.after(3000, self.start_progress_refresh)
                            self.append_message(
                                "SISTEMA",
                                "He retomado el seguimiento del trabajo en segundo plano. "
                                "Puedes seguir conversando mientras termina.",
                            )
                        elif failed_work is not None:
                            self.pending_turn = None
                            self.retry_button.configure(state="disabled")
                            self.send_button.configure(state="normal")
                            self.status.set("El trabajo anterior terminó o perdió su lease")
                            self.append_message(
                                "SISTEMA",
                                "El trabajo no está activo. Los checkpoints y el error "
                                "permanecen en el historial; puedes continuar conversando.",
                            )
                        elif active_normal is not None:
                            self.pending_turn = None
                            self.retry_button.configure(state="disabled")
                            self.send_button.configure(state="disabled")
                            self.status.set("Alice sigue procesando este turno")
                            self.append_message(
                                "SISTEMA",
                                "Este turno normal sigue activo. Espera a que termine antes de enviar otro mensaje.",
                            )
                        elif incomplete is not None:
                            self.pending_turn = PendingTurn(
                                self.conversation_id,
                                incomplete["request_id"],
                                "continue",
                                incomplete["content"],
                            )
                            self.retry_button.configure(state="normal")
                            self.send_button.configure(state="disabled")
                            self.status.set("Turno pendiente · puedes reintentar")
                            self.append_message(
                                "SISTEMA",
                                "He encontrado un turno sin respuesta confirmada. Puedes reintentar; Alice reutilizará su request_id original.",
                            )
                        else:
                            self.status.set("Historial recuperado")
                        self.restore_notice.set("Historial restaurado desde el Gateway de Alice.")
                    elif event == "restore_missing":
                        self.conversation_action = "create"
                        self.append_message("SISTEMA", value + " Se conservará el UUID y se intentará crear la conversación al enviar.")
                        self.restore_notice.set("No se encontró historial previo para este UUID.")
                        self.status.set("Lista para iniciar conversación")
                    else:
                        self.append_message("SISTEMA", value)
                        self.restore_notice.set("No se pudo recuperar el historial; la conversación sigue seleccionada.")
                        self.status.set("Historial no disponible")
                    self.send_button.configure(
                        state="disabled" if self.pending_turn is not None else "normal"
                    )
                    continue
                if event == "progress_refresh":
                    self.progress_refresh_in_flight = False
                    if turn != self.conversation_id:
                        continue
                    received_new = False
                    for message in value:
                        sequence = message.get("sequence")
                        if isinstance(sequence, int):
                            self.last_seen_sequence = max(self.last_seen_sequence, sequence)
                        if (
                            message.get("role") == "user"
                            and message.get("request_has_work")
                            and message.get("request_status") == "processing"
                        ):
                            self.active_background_work[message["request_id"]] = PendingTurn(
                                self.conversation_id, message["request_id"],
                                "continue", message["content"],
                            )
                        if (
                            message.get("message_type") in ("assistant_progress", "assistant_final")
                            and isinstance(sequence, int)
                            and sequence not in self.visible_message_sequences
                        ):
                            self.visible_message_sequences.add(sequence)
                            status = message.get("request_status")
                            request_id = message.get("request_id")
                            already_shown = (
                                message.get("message_type") == "assistant_final"
                                and (
                                    request_id in self.visible_final_request_ids
                                    or (
                                        self.pending_turn is not None
                                        and self.pending_turn.request_id == request_id
                                    )
                                )
                            )
                            if message.get("message_type") == "assistant_final":
                                self.visible_final_request_ids.add(request_id)
                            if not already_shown:
                                self.append_message("ALICE", message["content"])
                                received_new = True
                            if status in ("completed", "failed", "waiting"):
                                self.active_background_work.pop(request_id, None)
                                self.status.set(
                                    "Alice espera tu aclaración" if status == "waiting"
                                    else "El trabajo terminó con un error" if status == "failed"
                                    else "Trabajo terminado · resultado recibido"
                                )
                    if self.active_background_work:
                        self.progress_poll_interval_ms = (
                            3000 if received_new
                            else min(15000, int(self.progress_poll_interval_ms * 1.5))
                        )
                        self.root.after(self.progress_poll_interval_ms, self.start_progress_refresh)
                    continue
                if event == "chat_delta":
                    if self.pending_turn is turn:
                        self.append_stream_delta(value)
                    continue
                if event == "transcribing":
                    self.mic_button.configure(text="Reconociendo…", bg="#25354a")
                    self.status.set("Reconociendo voz en Debian…")
                    self.set_core_state("thinking")
                    continue
                if event == "transcribed":
                    self.recording = False
                    self.record_stop = None
                    self.mic_button.configure(text="◉ Mantener para hablar", bg="#25354a")
                    self.input.delete("1.0", "end")
                    self.input.insert("1.0", value)
                    self.input.focus_set()
                    self.append_message("SISTEMA", "Transcripción recibida. Revísala, corrígela si hace falta y pulsa Enviar.")
                    self.status.set("Transcripción lista para confirmar")
                    self.set_core_state("idle")
                    continue
                if event == "audio_cancelled":
                    self.recording = False
                    self.record_stop = None
                    self.mic_button.configure(text="◉ Mantener para hablar", bg="#25354a")
                    self.status.set("Grabación cancelada")
                    self.set_core_state("idle")
                    continue
                if event == "audio_error":
                    self.recording = False
                    self.record_stop = None
                    self.mic_button.configure(text="◉ Mantener para hablar", bg="#25354a")
                    self.append_message("SISTEMA", value)
                    self.status.set("Audio no disponible")
                    self.set_core_state("idle")
                    continue
                if event in ("speech_done", "speech_stopped", "speech_error"):
                    self.speaking = False
                    self.speech_stop = None
                    self.stop_audio_button.configure(state="disabled")
                    if event == "speech_error":
                        self.append_message("SISTEMA", value)
                        self.status.set("Respuesta disponible en el chat · audio fallido")
                    elif event == "speech_stopped":
                        self.status.set("Reproducción detenida")
                    else:
                        if request_status != "processing" and request_status != "failed":
                        self.status.set(
                            "Alice espera tu aclaración" if request_status == "waiting"
                            else "Respuesta recibida"
                        )
                    self.set_core_state("idle")
                    continue
                if self.pending_turn is not turn:
                    continue
                self.busy = False
                self.chat_cancel = None
                if event == "success":
                    answer, request_status, work_request_id = value
                    if self.stream_active:
                        self.finish_stream(True)
                    else:
                        self.append_message("ALICE", answer)
                    if work_request_id is None or work_request_id != turn.request_id:
                        self.visible_final_request_ids.add(turn.request_id)
                    if work_request_id is not None:
                        work_turn = PendingTurn(
                            self.conversation_id, work_request_id,
                            "continue", turn.content,
                        )
                        self.pending_turn = None
                        self.active_background_work[work_request_id] = work_turn
                        self.progress_poll_interval_ms = 3000
                        self.root.after(3000, self.start_progress_refresh)
                        self.status.set(
                            "Alice espera tu aclaración" if request_status == "waiting"
                            else "El trabajo terminó; recuperando el resultado"
                            if request_status in ("completed", "failed")
                            else "Alice está trabajando · puedes seguir conversando"
                        )
                    elif request_status == "failed":
                        self.pending_turn = turn
                        self.retry_button.configure(state="normal")
                        self.status.set("El turno terminó con un error · puedes reintentar")
                    else:
                        self.pending_turn = None
                        self.status.set("Respuesta recibida")
                    self.conversation_action = "continue"
                    updated = dict(
                        self.settings, conversation_id=self.conversation_id,
                    )
                    try:
                        self.settings = save_settings(updated)
                    except (OSError, ValueError):
                        self.append_message(
                            "SISTEMA",
                            "La respuesta se guardó en Alice, pero no pude "
                            "guardar localmente el identificador de conversación.",
                        )
                    self.set_core_state("idle")
                    self.retry_button.configure(state="disabled")
                    self.stop_audio_button.configure(text="Interrumpir", state="disabled")
                    self.refresh_conversations()
                    self.start_speech(value)
                else:
                    self.finish_stream(False)
                    self.append_message("SISTEMA", value)
                    self.status.set("Turno pendiente · puedes reintentar")
                    self.set_core_state("idle")
                    self.retry_button.configure(state="normal")
                    self.stop_audio_button.configure(text="Detener voz", state="disabled")
                self.send_button.configure(
                    state="disabled" if self.pending_turn is not None else "normal"
                )
                self.new_chat_button.configure(state="normal")
        except queue.Empty:
            pass
        self.root.after(80, self.poll_events)

    def new_chat(self):
        if self.busy or self.restoring:
            return
        if self.speaking:
            self.stop_audio()
        if self.pending_turn is not None:
            if not messagebox.askyesno(
                "Turno pendiente",
                "Hay un turno que no recibió respuesta. Si empiezas otra "
                "conversación, ya no podrás reintentar ese turno desde esta ventana.",
                parent=self.root,
            ):
                return
        self.conversation_id = self.client.new_conversation_id()
        self.conversation_action = "create"
        self.pending_turn = None
        self.active_background_work.clear()
        self.last_seen_sequence = 0
        self.visible_message_sequences.clear()
        self.visible_final_request_ids.clear()
        self.conversation_list.selection_clear(0, "end")
        self.retry_button.configure(state="disabled")
        try:
            self.settings = save_settings(
                dict(self.settings, conversation_id=None),
            )
        except (OSError, ValueError):
            self.append_message(
                "SISTEMA",
                "No pude actualizar la preferencia local. La nueva conversación "
                "se iniciará en esta sesión, pero no quedará seleccionada al reiniciar.",
            )
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")
        self.append_message(
            "SISTEMA",
            "Conversación nueva. Alice creará su historial en el Gateway al enviar el primer mensaje.",
        )

    def animate(self):
        if self.closed:
            return
        state = getattr(self, "visual_state", "idle")
        self.core.render(time.monotonic() - self.started, state)
        self.root.after(50, self.animate)

    def close(self):
        if self.busy and not messagebox.askyesno(
            "Cerrar Alice",
            "Hay una solicitud en curso. Al cerrar, no podrás reintentarla desde esta sesión.",
            parent=self.root,
        ):
            return
        self.stop_audio()
        self.closed = True
        self.root.destroy()


def main():
    root = tk.Tk()
    AliceDesktop(root)
    root.mainloop()


if __name__ == "__main__":
    main()
