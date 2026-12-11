"""Authenticated client for Alice persistent OpenAI-compatible Gateway API.

The desktop sends one new user message per request. Transcript, identity,
memory, summaries, retrieval, and inference remain server-owned.
"""
from __future__ import annotations

import json
import os
import socket
from http.client import IncompleteRead
import threading
import uuid
from dataclasses import dataclass
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MODEL_ID = "alice-local"

class GatewayError(Exception):
    """Safe error suitable for display in the desktop UI."""

class ConversationMissing(GatewayError):
    """The saved conversation UUID does not exist on the Gateway."""

class GatewayCancelled(GatewayError):
    """The active persistent chat stream was deliberately interrupted."""

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

@dataclass(frozen=True, slots=True)
class PendingTurn:
    """Immutable request identity; reuse the same object for a retry."""
    conversation_id: str
    request_id: str
    action: Literal["create", "continue"]
    content: str

class GatewayClient:
    """Small synchronous HTTP client; call it from a worker thread, never Tk."""
    def __init__(self, base_url: str | None = None, api_key: str | None = None, *, timeout: float = 3600.0) -> None:
        raw_url = (base_url or os.getenv("ALICE_GATEWAY_URL", "http://10.0.0.81:8000")).strip()
        self.api_key = (api_key if api_key is not None else os.getenv("ALICE_API_KEY", "")).strip()
        self.timeout = timeout
        self.base_url = self._normalize_url(raw_url)
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())
        self._chat_lock = threading.Lock()
        self._active_chat_response = None
        self.last_work_request_id: str | None = None
        self.last_error_code: str | None = None

    @staticmethod
    def _normalize_url(value: str) -> str:
        try:
            parsed = urlsplit(value.rstrip("/"))
            if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username
                    or parsed.password or parsed.path or parsed.query or parsed.fragment):
                raise ValueError
            return f"{parsed.scheme}://{parsed.netloc}"
        except (ValueError, AttributeError):
            raise GatewayError("La dirección del Gateway no es válida. Usa, por ejemplo, http://10.0.0.81:8000.") from None

    @staticmethod
    def new_conversation_id() -> str:
        return str(uuid.uuid4())

    @staticmethod
    def prepare_turn(conversation_id: str, action: Literal["create", "continue"], content: str) -> PendingTurn:
        if not content.strip():
            raise GatewayError("Escribe un mensaje antes de enviarlo.")
        if len(content) > 4000:
            raise GatewayError("El mensaje supera el límite de 4.000 caracteres.")
        try:
            conversation = str(uuid.UUID(conversation_id))
        except (ValueError, TypeError, AttributeError):
            raise GatewayError("El identificador de conversación no es válido.") from None
        if action not in ("create", "continue"):
            raise GatewayError("La acción de conversación no es válida.")
        return PendingTurn(conversation, str(uuid.uuid4()), action, content)

    def test_connection(self) -> str:
        """Verify network access, Bearer authentication, and persistent storage."""
        items = self.list_conversations(limit=1)
        count = len(items)
        return (
            "Conexión correcta: Gateway accesible, API key aceptada y "
            f"almacenamiento de conversaciones operativo ({count} conversación(es) reciente(s) visible(s))."
        )

    def list_conversations(self, *, limit: int = 100) -> list[dict[str, object]]:
        """List canonical conversations without copying transcript ownership locally."""
        if len(self.api_key) < 32:
            raise GatewayError("Falta ALICE_API_KEY o no cumple el mínimo requerido.")
        if not 1 <= limit <= 200:
            raise GatewayError("El límite de conversaciones no es válido.")
        query = urlencode({"limit": limit})
        request = Request(
            self.base_url + "/v1/conversations?" + query,
            headers={"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"},
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                data = json.loads(response.read(1_000_000).decode("utf-8"))
        except HTTPError as error:
            detail = self._read_error(error)
            if error.code == 401:
                raise GatewayError("Alice rechazó la autenticación. Revisa ALICE_API_KEY.") from None
            if error.code == 503:
                raise GatewayError("El Gateway respondió, pero el almacenamiento persistente de conversaciones no está disponible.") from None
            raise GatewayError(f"Alice devolvió HTTP {error.code}. {detail}") from None
        except (TimeoutError, socket.timeout):
            raise GatewayError("Se agotó el tiempo al consultar las conversaciones.") from None
        except URLError:
            raise GatewayError("No pude conectar con el Gateway de Alice.") from None
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise GatewayError("No pude interpretar la lista de conversaciones.") from None
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list) or len(items) > limit:
            raise GatewayError("El Gateway devolvió una lista de conversaciones no válida.")
        validated = []
        try:
            for item in items:
                conversation_id = str(uuid.UUID(item["conversation_id"]))
                title = item["title"]
                preview = item["preview"]
                latest_at = item["latest_at"]
                count = item["message_count"]
                if (not isinstance(title, str) or not isinstance(preview, str)
                        or not isinstance(latest_at, str) or not isinstance(count, int)
                        or count < 1):
                    raise ValueError
                validated.append({
                    "conversation_id": conversation_id,
                    "title": title[:80],
                    "preview": preview[:160],
                    "latest_at": latest_at,
                    "message_count": count,
                })
        except (KeyError, TypeError, ValueError):
            raise GatewayError("El Gateway devolvió una conversación con formato inesperado.") from None
        return validated

    def get_transcript(
        self,
        conversation_id: str,
        *,
        after_sequence: int = 0,
    ) -> list[dict[str, object]]:
        """Fetch canonical transcript pages after a sequence cursor."""

        if len(self.api_key) < 32:
            raise GatewayError("Falta ALICE_API_KEY o no cumple el mínimo requerido. Configura el secreto en el entorno de Windows.")
        try:
            conversation = str(uuid.UUID(conversation_id))
        except (ValueError, TypeError, AttributeError):
            raise GatewayError("El identificador de conversación no es válido.") from None
        if after_sequence < 0:
            raise GatewayError("El cursor del historial no es válido.")
        messages: list[dict[str, object]] = []
        while True:
            query = urlencode({
                "conversation_id": conversation,
                "after_sequence": after_sequence,
                "limit": 100,
            })
            request = Request(
                self.base_url + "/v1/chat/completions?" + query,
                headers={"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"},
                method="GET",
            )
            try:
                with self._opener.open(request, timeout=self.timeout) as response:
                    data = json.loads(response.read(2_000_000).decode("utf-8"))
            except HTTPError as error:
                detail = self._read_error(error)
                if error.code == 404:
                    raise ConversationMissing("La conversación guardada ya no existe en el Gateway.") from None
                if error.code == 401:
                    raise GatewayError("Alice rechazó la autenticación. Revisa ALICE_API_KEY.") from None
                if error.code == 503:
                    raise GatewayError("El Gateway de Alice no puede leer el historial. Comprueba la base de conversaciones.") from None
                raise GatewayError(f"Alice devolvió un error HTTP {error.code}. {detail}") from None
            except (TimeoutError, socket.timeout):
                raise GatewayError("Se agotó el tiempo de espera al recuperar el historial de Alice.") from None
            except URLError:
                raise GatewayError("No pude conectar con el Gateway para recuperar el historial.") from None
            except (OSError, UnicodeError, json.JSONDecodeError):
                raise GatewayError("No pude interpretar la página del historial de Alice.") from None
            try:
                page = data["data"]
                has_more = data["has_more"]
                next_sequence = data["next_after_sequence"]
                if data["conversation_id"] != conversation or not isinstance(page, list):
                    raise ValueError
                for item in page:
                    sequence = item["sequence"]
                    role = item["role"]
                    content = item["content"]
                    request_id = item["request_id"]
                    request_status = item["request_status"]
                    request_has_work = item.get("request_has_work", False)
                    if (not isinstance(sequence, int) or sequence <= after_sequence
                            or role not in ("user", "assistant") or not isinstance(content, str)
                            or not isinstance(request_id, str)
                            or request_status not in ("processing", "waiting", "failed", "completed")
                            or not isinstance(item.get("request_lease_active"), bool)
                            or not isinstance(request_has_work, bool)):
                        raise ValueError
                    uuid.UUID(request_id)
                    item["request_has_work"] = request_has_work
                    messages.append(item)
                if not isinstance(has_more, bool) or not isinstance(next_sequence, int):
                    raise ValueError
                if has_more and (not page or next_sequence <= after_sequence):
                    raise ValueError
                if page and next_sequence != page[-1]["sequence"]:
                    raise ValueError
                if len(messages) > 50000:
                    raise GatewayError("El historial supera el límite de seguridad de 50.000 mensajes para restaurarlo de una vez.")
            except (KeyError, TypeError, ValueError):
                raise GatewayError("El Gateway devolvió una página de historial con formato inesperado.") from None
            if not has_more:
                return messages
            after_sequence = next_sequence

    def complete(self, turn: PendingTurn) -> str:
        """Submit a persistent turn. Keep and reuse turn if the request fails."""
        if len(self.api_key) < 32:
            raise GatewayError("Falta ALICE_API_KEY o no cumple el mínimo requerido. Configura el secreto en el entorno de Windows.")
        payload = {
            "model": MODEL_ID,
            "messages": [{"role": "user", "content": turn.content}],
            "stream": False,
            "conversation_id": turn.conversation_id,
            "conversation_action": turn.action,
            "request_id": turn.request_id,
        }
        request = Request(self.base_url + "/v1/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json", "Accept": "application/json"},
            method="POST")
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                data = json.loads(response.read(2_000_000).decode("utf-8"))
        except HTTPError as error:
            detail = self._read_error(error)
            if error.code == 401:
                raise GatewayError("Alice rechazó la autenticación. Revisa ALICE_API_KEY.") from None
            if error.code == 404:
                raise GatewayError("Alice no encontró la conversación o el recurso solicitado. Comprueba el identificador y si corresponde crear o continuar.") from None
            if error.code == 409:
                raise GatewayError("Alice detectó un conflicto de conversación o de reintento. No se generó otro identificador automáticamente. " + detail) from None
            if error.code == 503:
                raise GatewayError("El Gateway de Alice no está disponible para conversaciones persistentes. Comprueba el servicio y la base de conversaciones.") from None
            if error.code == 504:
                raise GatewayError("El modelo local agotó el tiempo de espera. Puedes reintentar el mismo turno.") from None
            raise GatewayError(f"Alice devolvió un error HTTP {error.code}. {detail}") from None
        except (TimeoutError, socket.timeout):
            raise GatewayError("Se agotó el tiempo de espera al contactar con Alice. Puedes reintentar este mismo turno usando el mismo request_id.") from None
        except URLError:
            raise GatewayError("No pude conectar con el Gateway de Alice. Comprueba la red y su dirección.") from None
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise GatewayError("No pude interpretar la respuesta del Gateway de Alice.") from None
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise GatewayError("El Gateway devolvió una respuesta con formato inesperado.") from None
        if not isinstance(content, str) or not content.strip():
            raise GatewayError("Alice devolvió una respuesta vacía.")
        return content.strip()

    def cancel_chat(self) -> None:
        """Close the active SSE response; the Gateway marks the turn retryable."""
        with self._chat_lock:
            response = self._active_chat_response
        if response is not None:
            response.close()

    def complete_stream(
        self, turn: PendingTurn, on_delta, stop_event
    ) -> tuple[str, str]:
        """Stream one persistent assistant turn and preserve request identity on retry."""
        if len(self.api_key) < 32:
            raise GatewayError("Falta ALICE_API_KEY. Configura el secreto en el entorno de Windows.")
        payload = {
            "model": MODEL_ID,
            "messages": [{"role": "user", "content": turn.content}],
            "stream": True,
            "conversation_id": turn.conversation_id,
            "conversation_action": turn.action,
            "request_id": turn.request_id,
        }
        request = Request(
            self.base_url + "/v1/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            },
            method="POST",
        )
        response = None
        pieces: list[str] = []
        request_status = "completed"
        self.last_work_request_id = None
        self.last_error_code = None
        completed = False
        try:
            try:
                response = self._opener.open(request, timeout=self.timeout)
            except HTTPError as error:
                detail = self._read_error(error)
                if error.code == 401:
                    raise GatewayError("Alice rechazó la autenticación. Revisa ALICE_API_KEY.") from None
                if error.code == 404:
                    raise GatewayError("Alice no encontró la conversación o el recurso solicitado.") from None
                if error.code == 409:
                    raise GatewayError("Alice detectó un conflicto de conversación o de reintento. " + detail) from None
                if error.code == 503:
                    raise GatewayError("El Gateway de Alice no está disponible para conversaciones persistentes.") from None
                raise GatewayError(f"Alice devolvió HTTP {error.code}. {detail}") from None
            with self._chat_lock:
                self._active_chat_response = response
            if stop_event.is_set():
                response.close()
                raise GatewayCancelled("Turno interrumpido. Puedes reintentar el mismo turno.")
            for raw_line in response:
                if stop_event.is_set():
                    raise GatewayCancelled("Turno interrumpido. Puedes reintentar el mismo turno.")
                line = raw_line.decode("utf-8").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    completed = True
                    break
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict):
                    status_value = event.get("alice_request_status")
                    if status_value in ("processing", "waiting", "failed", "completed"):
                        request_status = status_value
                    work_id_value = event.get("alice_work_request_id")
                    if isinstance(work_id_value, str):
                        try:
                            self.last_work_request_id = str(uuid.UUID(work_id_value))
                        except ValueError:
                            raise GatewayError(
                                "Alice devolvió un identificador de trabajo no válido."
                            ) from None
                    error_code_value = event.get("alice_error_code")
                    if isinstance(error_code_value, str):
                        self.last_error_code = error_code_value
                if isinstance(event, dict) and "error" in event:
                    raise GatewayError("Alice no pudo completar la respuesta. El turno queda disponible para reintentar.")
                try:
                    delta = event["choices"][0]["delta"].get("content", "")
                except (KeyError, IndexError, TypeError, AttributeError):
                    continue
                if isinstance(delta, str) and delta:
                    pieces.append(delta)
                    on_delta(delta)
            if stop_event.is_set():
                raise GatewayCancelled("Turno interrumpido. Puedes reintentar el mismo turno.")
            if not completed:
                raise GatewayError("La transmisión terminó antes de confirmar la respuesta. Puedes reintentar el mismo turno.")
            answer = "".join(pieces).strip()
            if not answer:
                raise GatewayError("Alice devolvió una respuesta vacía.")
            return answer, request_status
        except GatewayCancelled:
            raise
        except GatewayError:
            raise
        except (OSError, UnicodeError, socket.timeout):
            if stop_event.is_set():
                raise GatewayCancelled("Turno interrumpido. Puedes reintentar el mismo turno.") from None
            raise GatewayError("Se perdió la transmisión de Alice. El turno conserva su request_id para reintentar.") from None
        except URLError:
            if stop_event.is_set():
                raise GatewayCancelled("Turno interrumpido. Puedes reintentar el mismo turno.") from None
            raise GatewayError("No pude conectar con el Gateway de Alice.") from None
        except Exception:
            if stop_event.is_set():
                raise GatewayCancelled("Turno interrumpido. Puedes reintentar el mismo turno.") from None
            raise GatewayError("Falló la transmisión de Alice. El turno conserva su request_id para reintentar.") from None
        finally:
            if response is not None:
                response.close()
            with self._chat_lock:
                if self._active_chat_response is response:
                    self._active_chat_response = None

    def transcribe_audio(self, wav_bytes: bytes) -> str:
        """Upload an ephemeral WAV recording to the authenticated Debian STT endpoint."""
        if len(self.api_key) < 32:
            raise GatewayError("Falta ALICE_API_KEY. Configura el secreto en el entorno de Windows.")
        if not wav_bytes or len(wav_bytes) > 10 * 1024 * 1024:
            raise GatewayError("La grabación está vacía o supera el límite de 10 MiB.")
        boundary = "----AliceDesktop" + uuid.uuid4().hex
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="language"\r\n\r\n'
            "es\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="recording.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode("ascii") + wav_bytes + f"\r\n--{boundary}--\r\n".encode("ascii")
        request = Request(
            self.base_url + "/v1/audio/transcriptions",
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=120.0) as response:
                data = json.loads(response.read(1_000_000).decode("utf-8"))
        except HTTPError as error:
            detail = self._read_error(error)
            if error.code == 401:
                raise GatewayError("Alice rechazó la autenticación. Revisa ALICE_API_KEY.") from None
            if error.code == 429:
                raise GatewayError("El procesador de voz está ocupado. Espera un momento y vuelve a intentarlo.") from None
            if error.code == 503:
                raise GatewayError("El reconocimiento de voz no está disponible en la GPU de Debian.") from None
            raise GatewayError(f"El reconocimiento devolvió HTTP {error.code}. {detail}") from None
        except (TimeoutError, socket.timeout):
            raise GatewayError("El reconocimiento de voz agotó el tiempo de espera.") from None
        except URLError:
            raise GatewayError("No pude conectar con el servicio de voz de Alice.") from None
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise GatewayError("No pude interpretar la respuesta del reconocimiento de voz.") from None
        text = data.get("text") if isinstance(data, dict) else None
        if not isinstance(text, str):
            raise GatewayError("El servicio de voz devolvió una transcripción con formato inesperado.")
        return text.strip()

    def stream_speech(self, text: str, stop_event, *, voice: str | None = None):
        """Yield Phonon PCM16LE chunks; closing this generator closes the HTTP stream."""
        if len(self.api_key) < 32:
            raise GatewayError("Falta ALICE_API_KEY. Configura el secreto en el entorno de Windows.")
        if not text.strip() or len(text) > 4000:
            raise GatewayError("El texto para sintetizar está vacío o supera los 4.000 caracteres.")
        payload = json.dumps({"input": text, "voice": voice}, ensure_ascii=False).encode("utf-8")
        request = Request(
            self.base_url + "/v1/audio/speech",
            data=payload,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/octet-stream",
            },
            method="POST",
        )
        response = None
        try:
            try:
                response = self._opener.open(request, timeout=self.timeout)
            except HTTPError as error:
                detail = self._read_error(error)
                if error.code == 401:
                    raise GatewayError("Alice rechazó la autenticación. Revisa ALICE_API_KEY.") from None
                if error.code == 429:
                    raise GatewayError("La GPU de voz está ocupada. Espera un momento.") from None
                if error.code == 503:
                    raise GatewayError("Phonon no está disponible en la GPU de Debian.") from None
                raise GatewayError(f"La síntesis devolvió HTTP {error.code}. {detail}") from None
            if (response.headers.get("X-Audio-Encoding") != "pcm_s16le"
                    or response.headers.get("X-Audio-Sample-Rate") != "24000"
                    or response.headers.get("X-Audio-Channels") != "1"):
                raise GatewayError("Alice devolvió un formato de audio incompatible.")
            raw_length = response.headers.get("X-Audio-Length")
            try:
                expected_bytes = int(raw_length or "")
            except ValueError:
                raise GatewayError("Alice no indicó la longitud del audio; la respuesta no es válida.") from None
            if expected_bytes <= 0 or expected_bytes > 64 * 1024 * 1024 or expected_bytes % 2:
                raise GatewayError("Alice indicó una longitud de audio no válida.")

            # urllib has no public per-read timeout setter. A short socket timeout
            # lets the worker observe the stop event between streamed PCM chunks.
            try:
                response.fp.raw._sock.settimeout(0.5)
            except (AttributeError, OSError):
                pass
            received_bytes = 0
            while not stop_event.is_set():
                try:
                    chunk = response.read1(8192)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                received_bytes += len(chunk)
                if received_bytes > expected_bytes:
                    raise GatewayError("Alice transmitió más audio del que había anunciado.")
                yield chunk
            if not stop_event.is_set():
                if received_bytes != expected_bytes:
                    raise GatewayError("La transmisión de audio terminó incompleta. Vuelve a intentarlo.")
                if received_bytes % 2:
                    raise GatewayError("Alice devolvió audio PCM16 truncado.")
        except (TimeoutError, socket.timeout):
            if not stop_event.is_set():
                raise GatewayError("La síntesis de voz agotó el tiempo de espera.") from None
        except URLError:
            if not stop_event.is_set():
                raise GatewayError("Se perdió la conexión con la síntesis de Alice.") from None
        except (OSError, IncompleteRead):
            if not stop_event.is_set():
                raise GatewayError("Se interrumpió la transmisión de audio de Alice.") from None
        finally:
            if response is not None:
                response.close()

    @staticmethod
    def _read_error(error: HTTPError) -> str:
        try:
            body = json.loads(error.read(8192).decode("utf-8"))
            detail = body.get("detail", "") if isinstance(body, dict) else ""
            return detail[:500] if isinstance(detail, str) else ""
        except (OSError, UnicodeError, json.JSONDecodeError):
            return ""
