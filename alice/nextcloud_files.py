"""Nextcloud Files access over the user's authenticated WebDAV scope."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import traceback
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable

from alice.nextcloud import NextcloudConfig, NextcloudError
from alice.tool_trace import track_tool
from alice.tool_permissions import deny_background_write, is_background_work
from alice.telegram_delivery import (
    MAX_TELEGRAM_DOCUMENT_BYTES,
    TelegramDeliveryError,
    send_document_to_authorized_user,
)

logger = logging.getLogger(__name__)
_DAV_NS = {"d": "DAV:"}
_PROP = """<?xml version="1.0"?>
<d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/><d:getcontentlength/>
<d:getlastmodified/><d:getcontenttype/><d:getetag/></d:prop></d:propfind>"""


class NextcloudFilesService:
    """Bounded WebDAV operations restricted to the authenticated user's Files root."""

    def __init__(self, config: NextcloudConfig) -> None:
        self.config = config
        self.timeout = float(os.getenv("ALICE_NEXTCLOUD_FILES_TIMEOUT_SECONDS", "60"))
        self.max_read_bytes = int(os.getenv("ALICE_NEXTCLOUD_FILES_MAX_READ_BYTES", "1048576"))
        self.max_upload_bytes = int(os.getenv("ALICE_NEXTCLOUD_FILES_MAX_UPLOAD_BYTES", "5242880"))

    def _root(self) -> str:
        self.config.validate()
        if not self.config.read_enabled:
            raise NextcloudError("Nextcloud read access is disabled in Alice's configuration.")
        user = urllib.parse.quote(self.config.username, safe="")
        return f"{self.config.caldav_url}/files/{user}/"

    def _path_url(self, path: str = "") -> str:
        if len(path) > 2000 or path.startswith("/") or "\\" in path:
            raise NextcloudError("Provide a relative path inside Nextcloud Files.")
        parts = [p for p in path.split("/") if p not in ("", ".")]
        if any(p == ".." or len(p) > 255 for p in parts):
            raise NextcloudError("The path is invalid.")
        return self._root() + "/".join(urllib.parse.quote(p, safe="") for p in parts) + ("/" if path.endswith("/") and parts else "")

    def _request(self, method: str, path: str = "", *, body: bytes | None = None,
                 headers: dict[str, str] | None = None, write: bool = False,
                 max_response_bytes: int | None = None) -> tuple[int, bytes, dict[str, str]]:
        if write and not self.config.write_enabled:
            raise NextcloudError("Nextcloud write access is disabled in Alice's configuration.")
        url = self._path_url(path)
        auth = base64.b64encode(f"{self.config.username}:{self.config.app_password}".encode()).decode()
        request_headers = {"Authorization": f"Basic {auth}", "User-Agent": "Alice-Nextcloud/1.0"}
        request_headers.update(headers or {})
        request = urllib.request.Request(url, data=body, headers=request_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = response.read(max_response_bytes + 1) if max_response_bytes is not None else response.read()
                if max_response_bytes is not None and len(data) > max_response_bytes:
                    raise NextcloudError(f"File exceeds the read limit ({max_response_bytes} bytes).")
                return response.status, data, dict(response.headers.items())
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise NextcloudError("The requested Nextcloud file or folder was not found.") from error
            if error.code in (401, 403):
                raise NextcloudError("Nextcloud rejected access to this file or folder.") from error
            raise NextcloudError(f"Nextcloud WebDAV returned HTTP {error.code}.") from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise NextcloudError("Nextcloud Files could not be reached.") from error

    def _propfind(self, path: str = "", depth: str = "1") -> list[dict[str, Any]]:
        _, payload, _ = self._request(
            "PROPFIND", path, body=_PROP.encode(),
            headers={"Depth": depth, "Content-Type": "application/xml; charset=utf-8"},
        )
        try:
            root = ET.fromstring(payload)
        except ET.ParseError as error:
            raise NextcloudError("Nextcloud returned an invalid WebDAV listing.") from error
        base = self._root()
        results = []
        for response in root.findall("d:response", _DAV_NS):
            href = response.findtext("d:href", default="", namespaces=_DAV_NS)
            prop = response.find(".//d:prop", _DAV_NS)
            if prop is None:
                continue
            decoded = urllib.parse.unquote(urllib.parse.urlsplit(href).path)
            root_path = urllib.parse.unquote(urllib.parse.urlsplit(base).path)
            if not decoded.startswith(root_path):
                continue
            relative = decoded[len(root_path):].strip("/")
            resource = prop.find("d:resourcetype", _DAV_NS)
            is_dir = resource is not None and resource.find("d:collection", _DAV_NS) is not None
            length = prop.findtext("d:getcontentlength", namespaces=_DAV_NS)
            results.append({
                "path": relative, "name": relative.rsplit("/", 1)[-1] if relative else "",
                "type": "folder" if is_dir else "file",
                "size": int(length) if length and length.isdigit() else None,
                "modified": prop.findtext("d:getlastmodified", namespaces=_DAV_NS),
                "content_type": prop.findtext("d:getcontenttype", namespaces=_DAV_NS),
                "etag": prop.findtext("d:getetag", namespaces=_DAV_NS),
            })
        return results

    def list_folder(self, path: str = "") -> dict[str, Any]:
        entries = self._propfind(path)
        prefix = path.strip("/")
        if prefix:
            entries = [e for e in entries if e["path"] != prefix]
        else:
            entries = [e for e in entries if e["path"]]
        return {"status": "success", "path": prefix, "count": len(entries), "items": entries[:500]}

    def search_files(self, query: str, path: str = "", max_results: int = 100) -> dict[str, Any]:
        term = query.strip().casefold()
        if not 1 <= len(term) <= 200 or not 1 <= max_results <= 200:
            raise NextcloudError("Search query must be 1–200 characters and max_results 1–200.")
        pending = [path]
        found: list[dict[str, Any]] = []
        visited = 0
        while pending and visited < 100:
            current = pending.pop(0)
            entries = self._propfind(current)
            visited += 1
            for entry in entries:
                if entry["name"] and term in entry["name"].casefold():
                    found.append(entry)
                    if len(found) >= max_results:
                        return {"status": "success", "count": len(found), "truncated": True, "items": found}
                if entry["type"] == "folder" and entry["path"] != current.strip("/"):
                    pending.append(entry["path"])
        return {"status": "success", "count": len(found), "truncated": bool(pending), "items": found}

    def list_photos(self, path: str = "", max_results: int = 200) -> dict[str, Any]:
        """Build a bounded inventory of image files without downloading their contents."""
        if not 1 <= max_results <= 500:
            raise NextcloudError("max_results must be between 1 and 500.")
        extensions = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".tif", ".tiff", ".bmp", ".avif"}
        pending = [path]
        photos: list[dict[str, Any]] = []
        visited = 0
        while pending and visited < 100:
            current = pending.pop(0)
            entries = self._propfind(current)
            visited += 1
            for entry in entries:
                if entry["type"] == "folder" and entry["path"] != current.strip("/"):
                    pending.append(entry["path"])
                elif entry["type"] == "file" and os.path.splitext(entry["name"])[1].casefold() in extensions:
                    photos.append(entry)
                    if len(photos) >= max_results:
                        return {"status": "success", "count": len(photos), "truncated": True, "photos": photos}
        return {"status": "success", "count": len(photos), "truncated": bool(pending), "photos": photos}

    def read_file(self, path: str) -> dict[str, Any]:
        _, data, headers = self._request("GET", path, max_response_bytes=self.max_read_bytes)
        content_type = headers.get("Content-Type", "application/octet-stream")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return {"status": "binary_file", "path": path, "size": len(data), "content_type": content_type}
        return {"status": "success", "path": path, "size": len(data), "content_type": content_type, "content": text}

    def download_file(
        self, path: str, max_bytes: int = MAX_TELEGRAM_DOCUMENT_BYTES
    ) -> tuple[str, str, bytes]:
        """Download one exact regular file within a strict byte limit."""
        if not path.strip():
            raise NextcloudError("A file path is required.")
        if not 1 <= max_bytes <= MAX_TELEGRAM_DOCUMENT_BYTES:
            raise NextcloudError("The requested transfer limit is invalid.")
        matches = self._propfind(path, depth="0")
        if not matches:
            raise NextcloudError("The requested Nextcloud file was not found.")
        item = matches[0]
        if item.get("type") != "file":
            raise NextcloudError("Only individual files can be sent; folders are not supported.")
        size = item.get("size")
        if isinstance(size, int) and size > max_bytes:
            raise NextcloudError(
                f"File exceeds the Telegram transfer limit ({max_bytes} bytes)."
            )
        _, payload, headers = self._request(
            "GET", path, max_response_bytes=max_bytes
        )
        if not payload:
            raise NextcloudError("The requested file is empty.")
        filename = str(item.get("name") or path.rsplit("/", 1)[-1])
        content_type = (
            headers.get("Content-Type")
            or item.get("content_type")
            or "application/octet-stream"
        )
        return filename, str(content_type), payload

    def read_office_document(self, path: str, max_chars: int = 12000) -> dict[str, Any]:
        """Download and extract a bounded modern Office document from Nextcloud."""
        from alice.office_reader import OfficeDocumentError, extract_office_document
        filename, _content_type, payload = self.download_file(path, max_bytes=12 * 1024 * 1024)
        try:
            result = extract_office_document(filename, payload, max_chars=max_chars)
        except OfficeDocumentError as error:
            raise NextcloudError(str(error)) from error
        result["path"] = path.strip("/")
        return result

    def file_metadata(self, path: str) -> dict[str, Any]:
        matches = self._propfind(path, depth="0")
        if not matches:
            raise NextcloudError("The requested Nextcloud file or folder was not found.")
        return {"status": "success", "item": matches[0]}

    def create_folder(self, path: str) -> dict[str, Any]:
        if not path.strip():
            raise NextcloudError("A folder path is required.")
        self._request("MKCOL", path, write=True)
        return {"status": "created", "path": path.strip("/")}

    def upload_file(self, path: str, content: str, overwrite: bool = False) -> dict[str, Any]:
        if not path.strip():
            raise NextcloudError("A file path is required.")
        data = content.encode("utf-8")
        if len(data) > self.max_upload_bytes:
            raise NextcloudError(f"File exceeds the {self.max_upload_bytes}-byte upload limit.")
        existing = None
        try:
            existing = self._propfind(path, depth="0")
        except NextcloudError as error:
            if "not found" not in str(error).casefold():
                raise
        if existing and not overwrite:
            raise NextcloudError("A file already exists at that path. Set overwrite=true only when replacement is intended.")
        self._request("PUT", path, body=data, headers={"Content-Type": "application/octet-stream"}, write=True)
        return {"status": "uploaded", "path": path.strip("/"), "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}

    def move_file(self, source: str, destination: str, overwrite: bool = False) -> dict[str, Any]:
        if not source.strip() or not destination.strip() or source.strip("/") == destination.strip("/"):
            raise NextcloudError("Provide different source and destination paths.")
        dest = self._path_url(destination)
        self._request("MOVE", source, headers={"Destination": dest, "Overwrite": "T" if overwrite else "F"}, write=True)
        return {"status": "moved", "source": source.strip("/"), "destination": destination.strip("/")}

    def delete_file(self, path: str, confirmed: bool = False) -> dict[str, Any]:
        if not confirmed:
            return {"status": "confirmation_required", "path": path.strip("/"), "message": "Confirma que quieres eliminar este archivo o carpeta. No se ha borrado nada."}
        if not path.strip() or not [part for part in path.split("/") if part not in ("", ".")]:
            raise NextcloudError("Deleting the Files root is not allowed.")
        self._request("DELETE", path, write=True)
        return {"status": "deleted", "path": path.strip("/")}


def build_nextcloud_file_tools(
    service_provider: Callable[[], NextcloudFilesService | None],
) -> list[Any]:
    """Build Nextcloud Files tools for LangGraph's shared ToolNode registry."""

    from langchain_core.tools import StructuredTool

    async def invoke(method: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        mutation_specs = {
            "create_folder": ("create_nextcloud_folder", ("path",)),
            "upload_file": ("upload_nextcloud_text_file", ("path", "content", "overwrite")),
            "move_file": ("move_nextcloud_file", ("source", "destination", "overwrite")),
            "delete_file": ("delete_nextcloud_file", ("path", "confirmed")),
        }
        mutation = mutation_specs.get(method)
        if mutation is not None and is_background_work():
            tool_name, argument_names = mutation
            actual_arguments = dict(zip(argument_names, args))
            actual_arguments.update(kwargs)
            blocked = deny_background_write(tool_name, actual_arguments)
            if blocked is not None:
                return blocked
            if method == "delete_file":
                args = (args[0], True, *args[2:])
        service = service_provider()
        if service is None:
            return {"status": "unavailable", "message": "Nextcloud Files is not initialized."}
        try:
            return await asyncio.to_thread(getattr(service, method), *args, **kwargs)
        except NextcloudError as error:
            return {"status": "error", "message": str(error)}
        except Exception as error:
            logger.error("Nextcloud Files operation %s failed (%s): %s", method, type(error).__name__, traceback.format_exc())
            return {"status": "error", "message": "Nextcloud Files operation failed. No success is assumed."}

    async def list_nextcloud_files(path: str = "") -> dict[str, Any]:
        """List files and folders in a relative path inside the user's Nextcloud Files."""
        return await invoke("list_folder", path)

    async def search_nextcloud_files(query: str, path: str = "", max_results: int = 100) -> dict[str, Any]:
        """Search file and folder names recursively within Nextcloud Files."""
        return await invoke("search_files", query, path, max_results)

    async def list_nextcloud_photos(path: str = "", max_results: int = 200) -> dict[str, Any]:
        """Inventory image files recursively by path, size and modified time; does not download or alter photos."""
        return await invoke("list_photos", path, max_results)

    async def get_nextcloud_file_metadata(path: str) -> dict[str, Any]:
        """Get metadata for one exact Nextcloud file or folder path."""
        return await invoke("file_metadata", path)

    async def read_nextcloud_office_document(path: str, max_chars: int = 12000) -> dict[str, Any]:
        """Extract bounded text from a DOCX, XLSX, XLSM, or PPTX file in Nextcloud."""
        return await invoke("read_office_document", path, max_chars)

    async def read_nextcloud_text_file(path: str) -> dict[str, Any]:
        """Read a small UTF-8 text file (up to configured size limit) from Nextcloud."""
        return await invoke("read_file", path)

    async def create_nextcloud_folder(path: str) -> dict[str, Any]:
        """Create a folder in Nextcloud Files. Parent folders must already exist."""
        return await invoke("create_folder", path)

    async def upload_nextcloud_text_file(path: str, content: str, overwrite: bool = False) -> dict[str, Any]:
        """Upload UTF-8 text content. Existing files are preserved unless overwrite=true is explicitly requested."""
        return await invoke("upload_file", path, content, overwrite)

    async def move_nextcloud_file(source: str, destination: str, overwrite: bool = False) -> dict[str, Any]:
        """Move or rename a file/folder inside Nextcloud. Existing destinations are preserved unless overwrite=true."""
        return await invoke("move_file", source, destination, overwrite)

    async def send_nextcloud_file_to_telegram(path: str, caption: str = "") -> dict[str, Any]:
        """Send one exact Nextcloud file to the user's configured private Telegram chat."""
        service = service_provider()
        if service is None:
            return {"status": "unavailable", "message": "Nextcloud Files is not initialized."}
        if is_background_work():
            return {"status": "unavailable", "message": "File delivery is available only during a direct conversation."}
        try:
            filename, content_type, payload = await asyncio.to_thread(service.download_file, path)
            delivery = await asyncio.to_thread(send_document_to_authorized_user, filename, payload, content_type, caption)
            return {"status": "sent", "path": path.strip("/"), "filename": filename, "size": len(payload), **delivery}
        except (NextcloudError, TelegramDeliveryError) as error:
            return {"status": "error", "message": str(error)}
        except Exception as error:
            logger.warning("Nextcloud-to-Telegram delivery failed (%s).", type(error).__name__)
            return {"status": "error", "message": "The file could not be delivered. No successful send is assumed."}

    async def delete_nextcloud_file(path: str, confirmed: bool = False) -> dict[str, Any]:
        """Delete a file/folder only after the user explicitly confirms this exact path."""
        if is_background_work():
            blocked = deny_background_write("delete_nextcloud_file", {"path": path, "confirmed": confirmed})
            if blocked is not None:
                return blocked
            confirmed = True
        return await invoke("delete_file", path, confirmed)

    functions = (
        list_nextcloud_files, search_nextcloud_files, list_nextcloud_photos,
        get_nextcloud_file_metadata, read_nextcloud_office_document,
        read_nextcloud_text_file, create_nextcloud_folder,
        upload_nextcloud_text_file, move_nextcloud_file,
        send_nextcloud_file_to_telegram, delete_nextcloud_file,
    )
    return [
        StructuredTool.from_function(
            coroutine=track_tool(function),
            name=function.__name__,
            description=function.__doc__ or function.__name__,
        )
        for function in functions
    ]
