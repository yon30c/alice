"""Send a selected Nextcloud file to the user's configured private Telegram chat."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid

from alice.telegram import parse_allowed_user_ids

MAX_TELEGRAM_DOCUMENT_BYTES = 49_000_000


class TelegramDeliveryError(RuntimeError):
    """A Telegram document delivery could not be completed."""


def send_document_to_authorized_user(
    filename: str,
    payload: bytes,
    content_type: str,
    caption: str = "",
) -> dict[str, int]:
    """Send one file only to the single private user configured in the allowlist."""
    token = os.getenv("ALICE_TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise TelegramDeliveryError("Telegram no está configurado.")

    try:
        allowed_ids = parse_allowed_user_ids(
            os.getenv("ALICE_TELEGRAM_ALLOWED_USER_IDS", "")
        )
    except ValueError as error:
        raise TelegramDeliveryError("La lista de usuarios permitidos de Telegram no es válida.") from error
    if len(allowed_ids) != 1:
        raise TelegramDeliveryError(
            "Para enviar archivos, Telegram debe tener exactamente un usuario privado autorizado."
        )

    if not payload or len(payload) > MAX_TELEGRAM_DOCUMENT_BYTES:
        raise TelegramDeliveryError("El archivo está vacío o supera el límite de 49 MB.")
    if len(caption) > 1024:
        raise TelegramDeliveryError("El texto del archivo no puede superar 1024 caracteres.")
    if not filename or any(char in filename for char in ("\r", "\n", "\x00")):
        raise TelegramDeliveryError("El nombre del archivo no es válido.")

    boundary = f"----AliceTelegram{uuid.uuid4().hex}"
    body = bytearray()

    def add_field(name: str, value: str) -> None:
        body.extend(f"--{boundary}\r\n".encode("ascii"))
        body.extend(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii")
        )
        body.extend(value.encode("utf-8"))
        body.extend(b"\r\n")

    add_field("chat_id", str(next(iter(allowed_ids))))
    if caption:
        add_field("caption", caption)

    safe_name = filename.replace("\\", "_").replace('"', "_")
    safe_name = "".join(char if ord(char) >= 32 else "_" for char in safe_name)
    safe_name = safe_name.encode("ascii", "replace").decode("ascii")
    encoded_name = urllib.parse.quote(filename, safe="")
    body.extend(f"--{boundary}\r\n".encode("ascii"))
    body.extend(
        (
            f'Content-Disposition: form-data; name="document"; filename="{safe_name}"; '
            f"filename*=UTF-8''{encoded_name}\r\n"
        ).encode("ascii")
    )
    safe_content_type = content_type.split(";", 1)[0].strip() or "application/octet-stream"
    if any(char in safe_content_type for char in ("\r", "\n")):
        safe_content_type = "application/octet-stream"
    try:
        safe_content_type.encode("ascii")
    except UnicodeEncodeError:
        safe_content_type = "application/octet-stream"
    body.extend(f"Content-Type: {safe_content_type}\r\n\r\n".encode("ascii"))
    body.extend(payload)
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode("ascii"))

    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendDocument",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise TelegramDeliveryError(f"Telegram devolvió HTTP {error.code}.") from None
    except Exception as error:
        raise TelegramDeliveryError(
            f"No se pudo completar el envío a Telegram ({type(error).__name__})."
        ) from None

    if not isinstance(result, dict) or result.get("ok") is not True:
        raise TelegramDeliveryError("Telegram rechazó el envío del archivo.")
    message = result.get("result")
    message_id = message.get("message_id") if isinstance(message, dict) else None
    return {"message_id": message_id} if isinstance(message_id, int) else {}
