"""Authenticated by SSH; one JSON request on stdin, one JSON result on stdout."""
import json
import os
import sys
from pathlib import Path

from memory_store import MemoryStore, StoreError
from organizer_store import OrganizerStore
from agenda_store import AgendaStore


def main():
    os.umask(0o077)
    root = Path(__file__).resolve().parent
    store = MemoryStore(root / "data" / "memory.sqlite3")
    try:
        payload = sys.stdin.buffer.read(16385)
        if len(payload) > 16384:
            raise StoreError("La petición de memoria es demasiado grande.")
        request = json.loads(payload)
        if not isinstance(request, dict):
            raise StoreError("Formato de petición no válido.")
        action = request.get("action")
        if action == "health":
            result = store.health()
        elif action == "save":
            result = store.save(request.get("content"))
        elif action == "learn":
            result = store.learn(request.get('content'), request.get('slot'))
        elif action == "search":
            result = store.search(request.get("query", ""), request.get("limit", 5))
        elif action == "retrieve":
            result = store.relevant(request.get("query", ""), request.get("limit", 5))
        elif action == "delete":
            result = store.delete(request.get("id"))
        elif action == "update":
            result = store.update(request.get("id"), request.get("content"))
        elif action == "organizer_add":
            result = OrganizerStore(store).add(request.get("kind"), request.get("content"), request.get("project", ""))
        elif action == "organizer_list":
            result = OrganizerStore(store).listing(request.get("kind"), request.get("query", ""), request.get("done", False))
        elif action == "organizer_change":
            result = OrganizerStore(store).change(request.get("kind"), request.get("id"), request.get("operation"), request.get("content"))
        elif action == "agenda_add":
            result = AgendaStore(store).add(request.get("title"), request.get("starts_at"), request.get("remind_minutes", 15))
        elif action == "agenda_list":
            result = AgendaStore(store).listing(request.get("start"), request.get("end"), request.get("state", "pendiente"))
        elif action == "agenda_change":
            result = AgendaStore(store).change(request.get("id"), request.get("operation"), request.get("starts_at"), request.get("remind_minutes", 15))
        elif action == "agenda_due":
            result = AgendaStore(store).due()
        elif action == "agenda_ack":
            result = AgendaStore(store).acknowledge(request.get("receipts"))
        else:
            raise StoreError("Acción de memoria no admitida.")
        response = {"ok": True, "result": result}
    except (StoreError, ValueError, TypeError) as exc:
        response = {"ok": False, "error": str(exc) if isinstance(exc, StoreError) else "Petición de memoria no válida."}
    except Exception:
        response = {"ok": False, "error": "No pude acceder a la base de datos de memoria."}
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
