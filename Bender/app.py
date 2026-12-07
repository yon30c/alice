"""Run the Windows desktop client. Network calls always run off the UI thread."""
import ctypes
import logging
import math
import os
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

from bender.config import ROOT, instructions, load_settings, save_settings
from bender.core import AssistantError, Conversation, OllamaProvider, OpenAIProvider
from bender.audio import AudioError, Microphone, PiperSpeaker, WhisperRecognizer, available_microphones
from bender.memory import MemoryError, SSHMemoryClient, format_memories
from bender.organizer import format_items
from bender.clock import now
from bender.agenda_ui import AgendaController
from bender.visual import CORE_STYLES, ParticleCore
from bender.core_picker import CorePicker
from bender.theme import BG, PANEL, TEXT, MUTED, ACCENT, VIOLET, apply_theme



def paste_into_entry(entry):
    """Explicit paste for Windows shortcuts, context menu and the paste button."""
    try:
        value = entry.clipboard_get().strip()
    except tk.TclError:
        messagebox.showinfo(
            "Portapapeles", "No pude acceder al texto copiado. Copia de nuevo la clave. "
            "Si continúa, cierra Bender y ábrelo desde Iniciar Bender.cmd.",
            parent=entry.winfo_toplevel())
        return "break"
    if not value:
        return "break"
    if entry.selection_present():
        entry.delete("sel.first", "sel.last")
    entry.insert("insert", value)
    entry.icursor("end")
    entry.xview_moveto(1)
    entry.focus_set()
    return "break"


def button(parent, text, command, primary=False):
    return tk.Button(parent, text=text, command=command, relief="flat", bd=0,
                     bg=ACCENT if primary else "#172437", fg=BG if primary else TEXT,
                     activebackground="#80f5fa" if primary else "#273858",
                     activeforeground=BG if primary else TEXT, cursor="hand2",
                     font=("Segoe UI", 10, "bold"), padx=15, pady=9)


class BenderApp:
    def __init__(self, root):
        self.root = root
        self.settings = load_settings()
        self.api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        self.memory = SSHMemoryClient() if self.settings["memory_enabled"] else None
        self.conversation = Conversation(self.make_provider(),
                                         instructions(self.settings["sarcasm"]), memory=self.memory,
                                         auto_learning=self.settings['auto_learning'])
        self.events = queue.Queue()
        self.busy = False
        self.closed = False
        self.audio_phase = "idle"
        self.capture_stop = threading.Event()
        self.speech_stop = threading.Event()
        self.voice_session = False
        self.voice_after = None
        self.automatic_capture = False
        self.suppress_next_voice = False
        self.last_from_voice = False
        self.microphone = Microphone(self.settings["microphone"])
        self.recognizer = WhisperRecognizer()
        self.speaker = PiperSpeaker(self.settings["voice_style"], self.settings["voice_speed"])
        self.voice_enabled = tk.BooleanVar(value=self.settings["voice_enabled"])
        self.settings_window = None
        self.audio_settings_window = None
        self.memory_window = None
        self.avatar_image = None
        self.avatar_item = None
        self.particle_core = None
        self.core_picker = None
        self.avatar_started = time.monotonic()
        self.agenda = AgendaController(self)
        root.title("Bender · Voz y memoria · 1.1")
        root.geometry("1040x820")
        root.minsize(760, 620)
        apply_theme(root)
        root.configure(bg=BG)
        root.attributes("-topmost", self.settings["topmost"])
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.build()
        self.load_avatar()
        self.welcome()
        self.set_status("Conectando con la IA…" if self.busy else self.ready_status())
        self.update_clock()
        root.after(100, self.poll)
        root.after(40, self.animate)
        root.after(1000, self.agenda.tick)
        if self.memory is not None:
            threading.Thread(target=self.check_memory, daemon=True).start()

    def build(self):
        from bender.shell import build_shell
        build_shell(self)

    def toggle_chat(self):
        self.show_chat(not self.chat_visible)

    def show_chat(self, visible=True):
        self.chat_visible = visible
        if visible:
            self.chat_panel.pack(side='right', fill='y', padx=(14, 0), before=self.stage)
            self.chat_button.configure(fg=ACCENT)
        else:
            self.chat_panel.pack_forget()
            self.chat_button.configure(fg=TEXT)

    def open_tools(self):
        menu = tk.Menu(self.root, tearoff=False, bg=PANEL, fg=TEXT, activebackground='#273858', activeforeground=ACCENT)
        locked = self.busy or self.audio_phase != 'idle'
        for label, callback in (('Agenda / calendario', self.agenda.open), ('Mis datos', self.open_memory),
                                ('Cambiar núcleo', self.open_core_picker), ('Audio', self.open_audio_settings),
                                ('Ajustes', self.open_settings), ('Nueva charla', self.new_chat),
                                ('Dictar al chat', self.toggle_microphone)):
            menu.add_command(label=label, command=callback, state='disabled' if locked else 'normal')
        menu.add_separator()
        menu.add_checkbutton(label='Leer respuestas', variable=self.voice_enabled, command=self.toggle_auto_voice)
        menu.add_command(label='Ayuda de voz', command=self.voice_help)
        try:
            menu.tk_popup(self.options_button.winfo_rootx(), self.options_button.winfo_rooty()+self.options_button.winfo_height())
        finally:
            menu.grab_release()

    def voice_help(self):
        from bender.voice import HELP
        messagebox.showinfo('Conversación por voz', HELP, parent=self.root)

    def model_caption(self):
        model = self.settings["local_model"] if self.is_local() else self.settings["model"]
        label = "SERVIDOR · " if self.on_server() else "LOCAL · "
        return (label if self.is_local() else "GPT · ") + model + "   /   Humor " + self.settings["sarcasm"].lower()

    def update_clock(self):
        if not self.closed:
            self.clock_text.set(now().strftime("%d/%m/%Y  %H:%M:%S"))
            self.root.after(1000, self.update_clock)

    def is_local(self):
        return self.settings["provider"] == "ollama"

    def on_server(self):
        return self.is_local() and "10.0.0.81" in self.settings["ollama_url"]

    def make_provider(self):
        if self.is_local():
            return OllamaProvider(self.settings["local_model"], self.settings["ollama_url"])
        return OpenAIProvider(self.api_key, self.settings["model"])

    def ready_status(self):
        if self.is_local():
            return "Servidor · sin clave" if self.on_server() else "Modo local · sin clave"
        return "Listo para conectar" if self.api_key else "Falta configurar GPT"

    def privacy_caption(self):
        if self.is_local():
            if self.on_server():
                return "Texto y recuerdos en tu servidor. El micrófono y la voz se procesan en este ordenador."
            return "Modo local: mensajes a Ollama en este ordenador. El historial solo vive durante esta sesión."
        return "La conversación y los recuerdos relevantes se envían a OpenAI. El historial vive durante esta sesión."

    def load_avatar(self):
        self.canvas.delete("all")
        self.avatar_item = None
        self.particle_core = None
        if self.settings["avatar_mode"] == "abstract":
            self.particle_core = ParticleCore(self.canvas, self.settings['core_style'])
            self.avatar_item = self.particle_core.anchor
            return
        path = ROOT / self.settings["avatar"]
        try:
            # Pillow is optional; native Tk also supports PNG for a minimal install.
            try:
                from PIL import Image, ImageTk
                with Image.open(path) as image:
                    image.thumbnail((230, 350), Image.Resampling.LANCZOS)
                    self.avatar_image = ImageTk.PhotoImage(image.copy())
            except ImportError:
                raw = tk.PhotoImage(file=str(path))
                factor = max(1, math.ceil(max(raw.width() / 230, raw.height() / 350)))
                self.avatar_image = raw.subsample(factor, factor)
            self.avatar_item = self.canvas.create_image(122, 185, image=self.avatar_image)
        except (OSError, tk.TclError, ValueError):
            self.canvas.create_text(122, 180, text="BENDER\nSin imagen", fill=ACCENT,
                                    font=("Segoe UI", 18, "bold"), justify="center")

    def animate(self):
        if self.closed:
            return
        previewing = self.core_picker is not None and self.core_picker.winfo_exists()
        if self.avatar_item and not previewing:
            phase = time.monotonic() - self.avatar_started
            active = self.busy or self.audio_phase != "idle"
            if self.particle_core:
                state = ('speaking' if self.audio_phase in ('speaking', 'preparing_speech') else
                         'listening' if self.audio_phase in ('opening', 'listening') else
                         'thinking' if self.busy or self.audio_phase == 'transcribing' else 'idle')
                self.particle_core.render(phase, state)
            else:
                self.canvas.coords(self.avatar_item, self.canvas.winfo_width()/2,
                                   self.canvas.winfo_height()/2 + math.sin(phase * (3 if active else 1.6)) * 3)
        self.root.after(50, self.animate)

    def open_core_picker(self):
        if self.core_picker is not None and self.core_picker.winfo_exists():
            self.core_picker.lift()
        else:
            self.core_picker = CorePicker(self)

    def add_message(self, role, text):
        self.transcript.configure(state="normal")
        self.transcript.insert("end", role + "\n", role)
        self.transcript.insert("end", text + "\n\n", "body")
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def welcome(self):
        if not self.is_local() and not self.api_key:
            self.add_message("AVISO", "Configura la IA desde Ajustes para empezar a conversar.")
            return
        self.busy = True
        self.last_text = ""
        self.refresh_controls()
        def worker():
            try:
                self.events.put(("reply", self.conversation.greet()))
            except AssistantError as exc:
                self.events.put(("error", str(exc)))
            except Exception:
                self.events.put(("error", "No pude conectar con la IA para el saludo."))
        threading.Thread(target=worker, daemon=True).start()

    def set_status(self, text):
        self.status.set(("●  " if self.busy else "•  ") + text)

    def enter(self, event):
        self.send()
        return "break"

    def send(self):
        if self.busy or self.audio_phase != "idle":
            return
        text = self.input.get("1.0", "end-1c").strip()
        if not text:
            return
        if len(text) > 4000:
            messagebox.showinfo("Mensaje largo", "Usa hasta 4.000 caracteres por mensaje.", parent=self.root)
            return
        if not self.is_local() and not self.api_key:
            self.open_settings()
            return
        self.input.delete("1.0", "end")
        self.submit_text(text)

    def submit_text(self, text, from_voice=False):
        self.last_from_voice = from_voice
        self.add_message("TÚ", text)
        self.busy = True
        self.last_text = text
        self.refresh_controls()
        self.set_status("Pensando…")
        threading.Thread(target=self.request_reply, args=(text,), daemon=True).start()

    def request_reply(self, text):
        try:
            answer = self.conversation.ask(text)
            self.events.put(("reply", answer))
        except AssistantError as exc:
            self.events.put(("error", str(exc)))
        except Exception:
            self.events.put(("error", "Ocurrió un error inesperado. Puedes volver a intentarlo."))

    def poll(self):
        if self.closed:
            return
        while True:
            try:
                kind, text = self.events.get_nowait()
            except queue.Empty:
                break
            if kind in ("reply", "error"):
                self.busy = False
                self.add_message("BENDER" if kind == "reply" else "AVISO", text)
                self.set_status("Listo" if kind == "reply" else "No pude responder")
                if kind == "error" and not self.last_from_voice and not self.input.get("1.0", "end-1c").strip():
                    self.input.insert("1.0", self.last_text)
                if kind == "error":
                    self.set_status(text[:180])
                    if self.last_from_voice:
                        self.pause_voice_session()
                if kind == "reply" and self.voice_enabled.get() and not self.suppress_next_voice:
                    self.start_speaking(text)
                self.suppress_next_voice = False
                if self.conversation.memory_notice:
                    self.add_message("AVISO", self.conversation.memory_notice)
                    self.memory_status.set("Memoria sin conexión · chat disponible")
                elif self.memory is not None:
                    self.memory_status.set(self.memory_caption())
                if self.conversation.learning_notice:
                    self.add_message('MEMORIA', self.conversation.learning_notice)
                if self.settings['auto_learning'] != self.conversation.auto_learning:
                    self.settings['auto_learning'] = self.conversation.auto_learning
                    try:
                        save_settings(self.settings)
                    except OSError:
                        self.add_message('AVISO', 'No pude guardar el modo de aprendizaje para el próximo inicio.')
            elif kind == "memory_status":
                self.memory_status.set(text)
            elif kind == "agenda_due":
                self.agenda.receive(*text)
            elif kind == "agenda_narrated":
                popup, answer = text
                if popup.winfo_exists():
                    self.add_message("BENDER", answer)
                    self.agenda.pending_voice.append(answer)
            elif kind == "agenda_narration_error":
                if text.winfo_exists():
                    self.add_message("AVISO", "El aviso de cita está visible, pero la IA no pudo redactarlo.")
            elif kind == "agenda_ack":
                window, error, control, status = text
                if window.winfo_exists():
                    if error:
                        status.set(error)
                        control.configure(state="normal")
                    else:
                        self.agenda.pending_voice.clear()
                        window.destroy()
            elif kind == "agenda_list":
                window, generation, result, error = text
                if window.winfo_exists() and generation == window.generation:
                    if error:
                        window.notice.set(error)
                    else:
                        for row in result["items"]:
                            hour = datetime.fromtimestamp(row["starts_at"]).strftime("%H:%M")
                            window.items.insert("", "end", iid=str(row["id"]), values=(hour, row["title"], row["state"]))
                        window.notice.set(f"{result['total']} cita(s) en el día elegido." + (" Se muestran las primeras 100." if result['total'] > 100 else ""))
            elif kind == "agenda_changed":
                window, message, error, clear = text
                if window.winfo_exists():
                    for control in [window.create_button, *window.operation_buttons]:
                        control.configure(state="normal")
                    if error:
                        window.notice.set(error)
                    else:
                        self.conversation.clear()
                        if clear:
                            window.subject.delete(0, "end")
                        window.refresh()
            elif kind == "memory_list":
                window, rows, error = text
                if window.winfo_exists():
                    window.results.configure(state="normal")
                    window.results.delete("1.0", "end")
                    window.results.insert("1.0", error or rows)
                    window.results.configure(state="disabled")
                    window.search_button.configure(state="normal")
                    window.section.configure(state="readonly")
            elif kind == "listening":
                self.audio_phase = "listening"
                self.set_status("Escuchando… Haz una pausa al terminar." if self.automatic_capture else "Dictando · máximo 20 s")
            elif kind == "transcribing":
                self.audio_phase = "transcribing"
                self.set_status("Transcribiendo…")
            elif kind == "transcript":
                self.audio_phase = "idle"
                self.show_chat()
                existing = self.input.get("1.0", "end-1c")
                self.input.insert("end", ("\n" if existing.strip() else "") + text)
                self.input.see("end")
                self.input.focus_set()
                self.set_status("Revisa el texto y pulsa Enviar")
            elif kind == "voice_transcript":
                self.audio_phase = 'idle'
                if self.voice_session:
                    self.process_voice(text)
            elif kind == "voice_empty":
                self.audio_phase = 'idle'
                self.set_status('Esperando tu voz…' if self.voice_session else self.ready_status())
            elif kind == "audio_error":
                self.audio_phase = "idle"
                self.pause_voice_session(stop_output=False)
                self.add_message("AVISO", text)
                self.set_status(text[:180])
            elif kind == "speech_started":
                if not self.speech_stop.is_set():
                    self.audio_phase = "speaking"
                    self.set_status("Hablando…")
            elif kind == "speech_done":
                self.audio_phase = "idle"
                self.set_status(self.ready_status())
            if self.closed:
                return
            self.refresh_controls()
        self.agenda.maybe_speak()
        self.schedule_voice_turn()
        self.root.after(100, self.poll)

    def refresh_controls(self):
        locked = self.busy or self.audio_phase != "idle"
        self.send_button.configure(state="disabled" if locked else "normal",
                                   text="Pensando…" if self.busy else "Enviar  →")
        for control in (self.clear_button, self.settings_button, self.audio_settings_button, self.memory_button):
            control.configure(state="disabled" if locked else "normal")
        recording = self.audio_phase in ("opening", "listening")
        can_record = not self.busy and self.audio_phase in ("idle", "opening", "listening")
        self.microphone_button.configure(text="Ⅱ" if self.voice_session else "■" if recording else "◉",
                                          state="normal" if self.voice_session or can_record else "disabled")
        self.stop_voice_button.configure(state="normal" if self.audio_phase in (
            "preparing_speech", "speaking", "stopping") else "disabled")

    def toggle_auto_voice(self):
        self.settings["voice_enabled"] = self.voice_enabled.get()
        if not self.voice_enabled.get():
            self.stop_speaking()
        try:
            save_settings(self.settings)
        except OSError:
            self.add_message("AVISO", "No pude guardar la preferencia de voz; se aplicará durante esta sesión.")

    def toggle_microphone(self):
        if self.audio_phase in ("opening", "listening"):
            self.capture_stop.set()
            self.microphone_button.configure(state="disabled")
            self.set_status("Cerrando micrófono…")
            return
        if self.busy or self.audio_phase != "idle":
            return
        self.show_chat()
        self.begin_capture(False)

    def begin_capture(self, automatic):
        if self.busy or self.audio_phase != 'idle' or self.closed:
            return
        self.automatic_capture = automatic
        self.capture_stop.clear()
        self.audio_phase = "opening"
        self.refresh_controls()
        self.set_status("Abriendo micrófono…")
        threading.Thread(target=self.record_and_transcribe, args=(automatic,), daemon=True).start()

    def record_and_transcribe(self, automatic=False):
        try:
            kwargs = {'max_seconds': 30, 'auto_stop': True} if automatic else {}
            recording = self.microphone.record(self.capture_stop, lambda: self.events.put(("listening", "")), **kwargs)
            if self.closed:
                return
            if automatic and (not recording.pcm or self.capture_stop.is_set()):
                self.events.put(('voice_empty', ''))
                return
            self.events.put(("transcribing", ""))
            text = self.recognizer.transcribe(recording)
            self.events.put(("voice_transcript" if automatic else "transcript", text))
        except AudioError as exc:
            if automatic and 'No pude entender' in str(exc):
                self.events.put(('voice_empty', ''))
            else:
                self.events.put(("audio_error", str(exc)))
        except Exception:
            self.events.put(("audio_error", "Ocurrió un error con el audio. Puedes seguir usando el chat escrito."))

    def toggle_voice_session(self):
        if self.voice_session:
            self.pause_voice_session()
            return
        if self.audio_phase in ('opening', 'listening'):
            self.toggle_microphone()
            return
        self.voice_session = True
        self.suppress_next_voice = False
        self.voice_enabled.set(True)
        self.session_text.set('Conversación activa · Di «deja de escuchar» para pausar')
        self.refresh_controls()
        self.schedule_voice_turn()

    def pause_voice_session(self, stop_output=True):
        self.voice_session = False
        if self.voice_after is not None:
            self.root.after_cancel(self.voice_after)
            self.voice_after = None
        self.capture_stop.set()
        if stop_output:
            self.suppress_next_voice = self.busy
            self.stop_speaking()
        self.session_text.set('Micrófono apagado · Pulsa ◉ o F8 para conversar')
        self.refresh_controls()

    def schedule_voice_turn(self):
        if self.voice_session and not self.closed and not self.busy and self.audio_phase == 'idle' and self.voice_after is None:
            def start():
                self.voice_after = None
                if self.voice_session:
                    self.begin_capture(True)
            self.voice_after = self.root.after(650, start)

    def process_voice(self, text):
        from bender.voice import HELP, interpret
        try:
            kind, payload = interpret(text)
        except ValueError as exc:
            self.voice_result(text, 'No se ejecutó ninguna acción. ' + str(exc))
            return
        if kind == 'command':
            self.submit_text(payload, from_voice=True)
            return
        if payload == 'pause':
            self.pause_voice_session()
            self.set_status('Conversación en pausa. Micrófono apagado.')
            return
        if payload == 'quit':
            self.close()
            return
        if payload == 'new_chat':
            self.new_chat()
            return
        if payload == 'ack_reminders':
            if self.agenda.popup is not None and self.agenda.popup.winfo_exists():
                self.agenda.acknowledge_callback()
            else:
                self.submit_text(text, from_voice=True)
            return
        try:
            actions = {'chat_on': lambda: self.show_chat(True), 'chat_off': lambda: self.show_chat(False),
                       'settings': self.open_settings, 'audio': self.open_audio_settings, 'agenda': self.agenda.open,
                       'data': self.open_memory, 'cores': self.open_core_picker}
            if payload in actions:
                actions[payload]()
                result = 'La aplicación abrió la vista solicitada.' if payload != 'chat_off' else 'El chat está oculto.'
            elif payload == 'close_panel':
                for window in (self.settings_window, self.audio_settings_window, self.memory_window, self.core_picker, self.agenda.window):
                    if window is not None and window.winfo_exists(): window.destroy()
                result = 'Los paneles de herramientas están cerrados.'
            elif payload == 'help':
                result = HELP
            else:
                updated = dict(self.settings)
                if payload.startswith('core:'):
                    updated.update(avatar_mode='abstract', core_style=payload.split(':', 1)[1])
                elif payload.startswith('voice:'):
                    updated['voice_style'] = payload.split(':', 1)[1]
                elif payload in ('faster', 'slower'):
                    updated['voice_speed'] = round(min(1.35, max(.9, updated['voice_speed'] + (.05 if payload == 'faster' else -.05))), 2)
                save_settings(updated)
                self.settings = updated
                self.load_avatar()
                self.speaker.style = updated['voice_style']
                self.speaker.speed = updated['voice_speed']
                result = f"Configuración guardada: núcleo {updated['core_style']}, voz {updated['voice_style']}, ritmo {updated['voice_speed']}."
            self.voice_result(text, result)
        except OSError:
            self.voice_result(text, 'No pude guardar el cambio de configuración. No confirmes que se aplicó.')

    def voice_result(self, text, result):
        self.add_message('TÚ', text)
        self.busy = True
        self.last_text = text
        self.last_from_voice = True
        self.refresh_controls()
        self.set_status('Pensando…')
        def worker():
            try:
                self.events.put(('reply', self.conversation.describe_result(text, result)))
            except AssistantError as exc:
                self.events.put(('error', str(exc)))
            except Exception:
                self.events.put(('error', 'No pude obtener la respuesta de la IA.'))
        threading.Thread(target=worker, daemon=True).start()

    def start_speaking(self, text):
        self.speech_stop.clear()
        self.audio_phase = "preparing_speech"
        self.set_status("Preparando voz…")
        threading.Thread(target=self.speak_reply, args=(text,), daemon=True).start()

    def speak_reply(self, text):
        try:
            self.speaker.speak(text, self.speech_stop, lambda: self.events.put(("speech_started", "")))
            self.events.put(("speech_done", ""))
        except AudioError as exc:
            self.events.put(("audio_error", str(exc)))
        except Exception:
            self.events.put(("audio_error", "No pude reproducir la voz. Puedes leer la respuesta en el chat."))

    def stop_speaking(self):
        self.speech_stop.set()
        if self.audio_phase in ("preparing_speech", "speaking", "stopping"):
            self.audio_phase = "stopping"
            self.set_status("Deteniendo voz…")
            self.refresh_controls()

    def check_memory(self):
        try:
            self.memory.health()
            self.events.put(("memory_status", self.memory_caption()))
        except MemoryError:
            self.events.put(("memory_status", "Memoria sin conexión · chat disponible"))

    def memory_caption(self):
        return 'Memoria en Debian · aprendizaje ' + ('activo' if self.conversation.auto_learning else 'pausado')

    def open_memory(self):
        if self.busy or self.audio_phase != "idle":
            return
        if self.memory is None:
            messagebox.showinfo("Memoria", "La memoria no está activada en esta configuración.", parent=self.root)
            return
        if self.memory_window and self.memory_window.winfo_exists():
            self.memory_window.lift()
            return
        window = tk.Toplevel(self.root)
        self.memory_window = window
        window.title("Memoria, notas y pendientes de Bender")
        window.configure(bg=BG)
        window.transient(self.root)
        window.grab_set()
        frame = tk.Frame(window, bg=BG, padx=22, pady=20)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text="Tus recuerdos, notas y pendientes", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 17, "bold")).pack(anchor="w")
        tk.Label(frame, text="Guardado en tu servidor. La conversación completa no se guarda automáticamente.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9), wraplength=600, justify="left").pack(anchor="w", pady=(8, 15))
        learning = tk.BooleanVar(value=self.conversation.auto_learning)
        def change_learning():
            updated = dict(self.settings, auto_learning=learning.get())
            try:
                save_settings(updated)
            except OSError:
                learning.set(self.conversation.auto_learning)
                messagebox.showerror('Memoria', 'No pude guardar el modo de aprendizaje.', parent=window)
                return
            self.settings = updated
            self.conversation.auto_learning = learning.get()
            self.memory_status.set(self.memory_caption())
        tk.Checkbutton(frame, text='Aprender automáticamente datos y preferencias que te cuente', variable=learning,
                       command=change_learning, bg=BG, fg=TEXT, selectcolor=PANEL,
                       activebackground=BG, activeforeground=TEXT).pack(anchor='w', pady=(0, 8))
        def open_agenda():
            window.destroy()
            self.agenda.open()
        button(frame, "Abrir agenda y calendario", open_agenda).pack(anchor="w", pady=(0, 10))
        window.section = ttk.Combobox(frame, values=("Recuerdos", "Notas", "Pendientes", "Completados"), state="readonly")
        window.section.set("Recuerdos")
        window.section.pack(fill="x", pady=(0, 8))
        query = tk.Entry(frame, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                         font=("Segoe UI", 11), relief="flat")
        query.pack(fill="x", ipady=8)
        window.results = tk.Text(frame, width=65, height=13, bg=PANEL, fg=TEXT, wrap="word",
                                 relief="flat", padx=12, pady=12, font=("Segoe UI", 10), state="disabled")
        window.results.pack(fill="both", expand=True, pady=12)
        tk.Label(frame, text="En el chat: Crea nota: idea · Añade pendiente: tarea\n"
                 "Completa pendiente #4 · Edita nota #3: texto · Ayuda notas\n"
                 "Recuerda que… · Ver recuerdos · Olvida #3\n"
                 "Corrige recuerdo #3: texto · Pausa el aprendizaje", bg=BG, fg=MUTED,
                 font=("Segoe UI", 10), justify="left").pack(anchor="w")

        def refresh():
            window.search_button.configure(state="disabled")
            section = window.section.get()
            window.section.configure(state="disabled")
            threading.Thread(target=self.fetch_memories, args=(window, query.get(), section), daemon=True).start()

        window.search_button = button(frame, "Buscar / actualizar lista", refresh, True)
        window.search_button.pack(anchor="e", pady=(15, 0))
        query.bind("<Return>", lambda event: refresh())
        window.section.bind("<<ComboboxSelected>>", lambda event: refresh())
        refresh()

    def fetch_memories(self, window, query, section="Recuerdos"):
        try:
            if section == "Recuerdos":
                rendered = format_memories(self.memory.search(query, 100))
            else:
                kind = "nota" if section == "Notas" else "pendiente"
                done = section == "Completados"
                rendered = format_items(self.memory.organizer_list(kind, query, done), kind, done)
            self.events.put(("memory_list", (window, rendered, None)))
        except MemoryError as exc:
            self.events.put(("memory_list", (window, [], str(exc))))

    def open_audio_settings(self):
        if self.busy or self.audio_phase != "idle":
            return
        if self.audio_settings_window and self.audio_settings_window.winfo_exists():
            self.audio_settings_window.lift()
            return
        window = tk.Toplevel(self.root)
        self.audio_settings_window = window
        window.title("Audio de Bender")
        window.geometry("650x440")
        window.configure(bg=BG)
        window.resizable(False, False)
        window.transient(self.root)
        window.grab_set()
        frame = tk.Frame(window, bg=BG, padx=25, pady=20)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text="Tu voz, tu micrófono", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 18, "bold")).pack(anchor="w")
        tk.Label(frame, text="Micrófono de entrada", bg=BG, fg=TEXT,
                 font=("Segoe UI", 10)).pack(anchor="w", pady=(20, 8))
        try:
            choices = available_microphones()
        except AudioError as exc:
            choices = []
            messagebox.showinfo("Audio", str(exc), parent=window)
        labels = ["Predeterminado de Windows"] + [item["label"] for item in choices]
        selected = ttk.Combobox(frame, values=labels, state="readonly", font=("Segoe UI", 10))
        selected.set(self.settings["microphone"] or labels[0])
        selected.pack(fill="x", ipady=6)
        tk.Label(frame, text="Estilo de voz", bg=BG, fg=TEXT,
                 font=("Segoe UI", 10)).pack(anchor="w", pady=(15, 6))
        voice_style = ttk.Combobox(frame, values=("Natural", "Robot grave", "Canalla grave"), state="readonly", font=("Segoe UI", 10))
        voice_style.set(self.settings["voice_style"])
        voice_style.pack(fill="x", ipady=6)
        tk.Label(frame, text="Velocidad de voz (1.00 = ritmo anterior)", bg=BG, fg=TEXT,
                 font=("Segoe UI", 10)).pack(anchor="w", pady=(15, 3))
        voice_speed = tk.Scale(frame, from_=.9, to=1.35, resolution=.05, orient="horizontal",
                               bg=BG, fg=TEXT, highlightthickness=0, troughcolor=PANEL,
                               activebackground=ACCENT, font=("Segoe UI", 9))
        voice_speed.set(self.settings["voice_speed"])
        voice_speed.pack(fill="x")
        tk.Label(frame, text="Solo se activa al pulsar Hablar. Pulsa Terminar o espera hasta 20 segundos.\n"
                 "La voz de respuesta es sintética en español; no reproduce la voz del actor.", bg=BG, fg=MUTED,
                 justify="left", wraplength=595, font=("Segoe UI", 10)).pack(anchor="w", pady=18)

        def apply():
            preferred = selected.get() if selected.current() != 0 else None
            if preferred and preferred not in labels[1:]:
                messagebox.showinfo("Micrófono", "Elige un micrófono disponible de la lista.", parent=window)
                return
            updated = dict(self.settings, microphone=preferred, voice_style=voice_style.get(), voice_speed=voice_speed.get())
            try:
                save_settings(updated)
            except OSError:
                messagebox.showinfo("Audio", "No pude guardar el micrófono elegido.", parent=window)
                return
            self.settings = updated
            self.microphone.preferred = preferred
            self.speaker.style = updated["voice_style"]
            self.speaker.speed = updated["voice_speed"]
            window.destroy()
            return True

        def preview():
            if apply():
                self.start_speaking("Bueno, jefe. Tú pon las ideas, que yo pongo el talento. Vamos por partes, que tampoco hay que trabajar de más.")
                self.refresh_controls()

        controls = tk.Frame(frame, bg=BG)
        controls.pack(fill="x")
        button(controls, "Probar voz", preview).pack(side="left")
        button(controls, "Guardar audio", apply, True).pack(side="right")
        # Let Tk size this dialog from its contents, including the active DPI scale.
        window.geometry("")

    def new_chat(self):
        if self.busy or self.audio_phase != "idle":
            return
        if self.conversation.messages and not messagebox.askyesno(
                "Nueva charla", "¿Descartar el contexto de esta conversación?", parent=self.root):
            return
        self.conversation.clear()
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")
        self.welcome()
        self.set_status(self.ready_status())

    def open_settings(self):
        if self.busy or self.audio_phase != "idle":
            return
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.lift()
            return
        window = tk.Toplevel(self.root)
        self.settings_window = window
        window.title("Ajustes de Bender")
        window.configure(bg=BG)
        window.geometry("520x570")
        window.resizable(False, False)
        window.transient(self.root)
        window.grab_set()
        frame = tk.Frame(window, bg=BG, padx=26, pady=20)
        frame.pack(fill="both", expand=True)

        def label(text):
            tk.Label(frame, text=text, bg=BG, fg=TEXT, font=("Segoe UI", 10), anchor="w").pack(fill="x", pady=(12, 5))

        def field(value, secret=False, parent=None):
            row = tk.Frame(parent or frame, bg=BG)
            row.pack(fill="x")
            entry = tk.Entry(row, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                             font=("Segoe UI", 11), show="•" if secret else "")
            entry.insert(0, value)
            if secret:
                button(row, "Pegar", lambda: paste_into_entry(entry)).pack(side="right", padx=(8, 0))
            entry.pack(side="left", fill="x", expand=True, ipady=8)
            for shortcut in ("<Control-v>", "<Control-V>", "<Shift-Insert>", "<<Paste>>"):
                entry.bind(shortcut, lambda event, target=entry: paste_into_entry(target))
            menu = tk.Menu(entry, tearoff=False)
            menu.add_command(label="Pegar", command=lambda: paste_into_entry(entry))

            def context_menu(event):
                entry.focus_set()
                try:
                    menu.tk_popup(event.x_root, event.y_root)
                finally:
                    menu.grab_release()
                return "break"

            entry.bind("<Button-3>", context_menu)
            return entry

        tk.Label(frame, text="A tu manera", bg=BG, fg=ACCENT, font=("Segoe UI", 19, "bold")).pack(anchor="w")
        label("Motor de conversación")
        provider_box = ttk.Combobox(frame, values=("Local (Ollama)", "OpenAI (GPT)"), state="readonly")
        provider_box.set("Local (Ollama)" if self.is_local() else "OpenAI (GPT)")
        provider_box.pack(fill="x", ipady=4)
        secret_section = tk.Frame(frame, bg=BG)
        tk.Label(secret_section, text="Clave de OpenAI · solo durante esta sesión", bg=BG, fg=TEXT,
                 font=("Segoe UI", 10), anchor="w").pack(fill="x", pady=(12, 5))
        key = field(self.api_key, True, parent=secret_section)
        tk.Label(secret_section, text="No se guarda en archivos. En modo local no se utiliza.", bg=BG,
                 fg=MUTED, font=("Segoe UI", 9), wraplength=460, justify="left").pack(anchor="w", pady=5)
        local_section = tk.Frame(frame, bg=BG)
        tk.Label(local_section, text="Dirección de Ollama", bg=BG, fg=TEXT,
                 font=("Segoe UI", 10), anchor="w").pack(fill="x", pady=(12, 5))
        endpoint = field(self.settings["ollama_url"], parent=local_section)
        label("Modelo")
        model = field(self.settings["local_model"] if self.is_local() else self.settings["model"])
        model_values = {"ollama": self.settings["local_model"], "openai": self.settings["model"]}
        previous_provider = [self.settings["provider"]]

        def selected_provider():
            return "ollama" if provider_box.get() == "Local (Ollama)" else "openai"

        def update_provider(event=None):
            selected = selected_provider()
            if event is not None:
                model_values[previous_provider[0]] = model.get().strip()
                model.delete(0, "end")
                model.insert(0, model_values[selected])
            previous_provider[0] = selected
            if selected == "openai":
                local_section.pack_forget()
                secret_section.pack(fill="x", after=provider_box)
                window.geometry("")
            else:
                secret_section.pack_forget()
                local_section.pack(fill="x", after=provider_box)
                window.geometry("")

        provider_box.bind("<<ComboboxSelected>>", update_provider)
        update_provider()
        label("Intensidad del sarcasmo")
        humor = ttk.Combobox(frame, values=("Suave", "Moderado", "Alto"), state="readonly")
        humor.set(self.settings["sarcasm"])
        humor.pack(fill="x", ipady=4)
        on_top = tk.BooleanVar(value=self.settings["topmost"])
        tk.Checkbutton(frame, text="Mantener Bender sobre otras ventanas", variable=on_top,
                       bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG,
                       activeforeground=TEXT, font=("Segoe UI", 10)).pack(anchor="w", pady=15)
        selected_avatar = [self.settings["avatar"]]
        label("Aspecto del núcleo")
        avatar_mode = ttk.Combobox(frame, values=("Núcleo de partículas", "Imagen personalizada"), state="readonly")
        avatar_mode.set("Núcleo de partículas" if self.settings["avatar_mode"] == "abstract" else "Imagen personalizada")
        avatar_mode.pack(fill="x", ipady=4)
        label("Diseño del núcleo")
        core_style = ttk.Combobox(frame, values=tuple(value[0] for value in CORE_STYLES.values()), state="readonly")
        core_style.set(CORE_STYLES[self.settings['core_style']][0])
        core_style.pack(fill="x", ipady=4)

        def choose_avatar():
            path = filedialog.askopenfilename(parent=window, title="Elegir personaje",
                                              filetypes=[("Imagen PNG", "*.png")])
            if path:
                selected_avatar[0] = path
                avatar_mode.set("Imagen personalizada")
                avatar_button.configure(text="Personaje seleccionado ✓")

        avatar_button = button(frame, "Cambiar personaje (PNG)", choose_avatar)
        avatar_button.pack(anchor="w")

        def apply():
            name = model.get().strip()
            credential = key.get().strip()
            if not name or len(name) > 120 or any(c.isspace() for c in name):
                messagebox.showinfo("Modelo", "Introduce un nombre de modelo válido, sin espacios.", parent=window)
                return
            if any(c.isspace() for c in credential) or (credential and not credential.isascii()):
                messagebox.showinfo("Clave", "La clave contiene caracteres o espacios no válidos.", parent=window)
                return
            selected = selected_provider()
            from bender.core import normalize_ollama_url
            try:
                url = normalize_ollama_url(endpoint.get())
            except AssistantError as exc:
                messagebox.showinfo("Dirección de Ollama", str(exc), parent=window)
                return
            model_values[selected] = name
            updated = dict(self.settings, provider=selected, model=model_values["openai"],
                           local_model=model_values["ollama"], sarcasm=humor.get(), topmost=on_top.get(),
                           avatar=selected_avatar[0], ollama_url=url)
            updated["avatar_mode"] = "abstract" if avatar_mode.get() == "Núcleo de partículas" else "image"
            updated["core_style"] = next(key for key, value in CORE_STYLES.items() if value[0] == core_style.get())
            changed = (updated["provider"], name, url if selected == "ollama" else "") != (
                self.settings["provider"], self.settings["local_model"] if self.is_local() else self.settings["model"],
                self.settings["ollama_url"] if self.is_local() else "")
            if changed and self.conversation.messages:
                if not messagebox.askyesno("Cambiar motor", "El cambio comenzará una conversación nueva, sin transferir el historial al otro modelo. ¿Continuar?", parent=window):
                    return
            try:
                save_settings(updated)
            except OSError:
                messagebox.showerror("Ajustes", "No pude guardar los ajustes en la carpeta de Bender.", parent=window)
                return
            if changed:
                self.conversation.clear()
                self.transcript.configure(state="normal")
                self.transcript.delete("1.0", "end")
                self.transcript.configure(state="disabled")
            self.settings = updated
            self.api_key = credential
            self.conversation.provider = self.make_provider()
            self.conversation.instructions = instructions(updated["sarcasm"])
            self.root.attributes("-topmost", updated["topmost"])
            self.model_label.configure(text=self.model_caption())
            self.privacy_text.set(self.privacy_caption())
            self.load_avatar()
            self.set_status(self.ready_status())
            if changed:
                self.welcome()
            window.destroy()

        button(frame, "Guardar ajustes", apply, True).pack(anchor="e", pady=(20, 0))
        window.geometry("")

    def close(self):
        if self.busy and not messagebox.askyesno("Cerrar Bender", "Hay una respuesta en curso. ¿Cerrar de todos modos?" + ("" if self.is_local() else " La solicitud ya enviada podría generar consumo."), parent=self.root):
            return
        self.closed = True
        self.voice_session = False
        self.capture_stop.set()
        self.speech_stop.set()
        self.api_key = ""
        if self.core_picker is not None and self.core_picker.winfo_exists():
            self.core_picker.destroy()
        for task in self.root.tk.call("after", "info"):
            self.root.after_cancel(task)
        self.root.destroy()


def main():
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    root = tk.Tk()
    BenderApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
