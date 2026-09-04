#!/usr/bin/env python3
"""Local offline HTTP bridge for the instant Web canvas (stdlib only)."""
from __future__ import annotations

import json
import mimetypes
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlparse


MessageHandler = Callable[[dict[str, Any]], None]


class CanvasHttpBridge:
    """Serves canvas_web + images and relays JSON messages both ways."""

    def __init__(
        self,
        web_root: Path,
        *,
        on_message: MessageHandler | None = None,
        extra_roots: dict[str, Path] | None = None,
    ) -> None:
        self.web_root = Path(web_root).resolve()
        self.on_message = on_message
        self.asset_roots: dict[str, Path] = {}
        self.extra_roots: dict[str, Path] = {
            key: Path(value).resolve() for key, value in (extra_roots or {}).items()
        }
        self._outbound: queue.Queue[dict[str, Any]] = queue.Queue()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0
        self._lock = threading.Lock()
        self._sequence = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def set_asset_root(self, name: str, folder: Path) -> None:
        self.asset_roots[name] = Path(folder).resolve()

    def set_extra_root(self, mount: str, folder: Path) -> None:
        self.extra_roots[mount.strip("/")] = Path(folder).resolve()

    def start(self) -> str:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
                return

            def _send(self, code: int, body: bytes, content_type: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = unquote(parsed.path)
                if path == "/api/pull":
                    messages: list[dict[str, Any]] = []
                    try:
                        # 长轮询：消息一到立即返回，消除 Web 端固定 50ms 等待。
                        if "wait=" in (parsed.query or ""):
                            messages.append(bridge._outbound.get(timeout=20.0))
                        while True:
                            messages.append(bridge._outbound.get_nowait())
                    except queue.Empty:
                        pass
                    payload = json.dumps({"messages": messages}, ensure_ascii=False).encode("utf-8")
                    self._send(200, payload, "application/json; charset=utf-8")
                    return
                if path.startswith("/assets/"):
                    rel = path[len("/assets/") :]
                    # /assets/<root>/<file...>
                    parts = rel.split("/", 1)
                    if len(parts) == 2 and parts[0] in bridge.asset_roots:
                        file_path = (bridge.asset_roots[parts[0]] / parts[1]).resolve()
                        root = bridge.asset_roots[parts[0]]
                        if str(file_path).startswith(str(root)) and file_path.is_file():
                            data = file_path.read_bytes()
                            mime = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
                            if file_path.suffix == ".wasm":
                                mime = "application/wasm"
                            self._send(200, data, mime)
                            return
                    self._send(404, b"not found", "text/plain")
                    return
                for mount, root in bridge.extra_roots.items():
                    prefix = f"/{mount}/"
                    if path == f"/{mount}" or path.startswith(prefix):
                        rel = path[len(prefix):] if path.startswith(prefix) else "index.html"
                        file_path = (root / rel).resolve()
                        if str(file_path).startswith(str(root)) and file_path.is_file():
                            data = file_path.read_bytes()
                            mime = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
                            if file_path.suffix == ".js":
                                mime = "application/javascript; charset=utf-8"
                            elif file_path.suffix == ".wasm":
                                mime = "application/wasm"
                            self._send(200, data, mime)
                            return
                        self._send(404, b"not found", "text/plain")
                        return
                rel_path = path.lstrip("/") or "index.html"
                file_path = (bridge.web_root / rel_path).resolve()
                if not str(file_path).startswith(str(bridge.web_root)) or not file_path.is_file():
                    self._send(404, b"not found", "text/plain")
                    return
                data = file_path.read_bytes()
                mime = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
                if file_path.suffix == ".js":
                    mime = "application/javascript; charset=utf-8"
                elif file_path.suffix == ".css":
                    mime = "text/css; charset=utf-8"
                elif file_path.suffix == ".html":
                    mime = "text/html; charset=utf-8"
                elif file_path.suffix == ".wasm":
                    mime = "application/wasm"
                self._send(200, data, mime)

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    message = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    self._send(400, b"bad json", "text/plain")
                    return
                if parsed.path == "/api/push" and bridge.on_message is not None:
                    bridge.on_message(message if isinstance(message, dict) else {"type": "unknown"})
                self._send(200, b'{"ok":true}', "application/json")

        # Bind ephemeral port on localhost only.
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, name="canvas-http", daemon=True)
        self._thread.start()
        return self.base_url

    def post_json(self, message: dict[str, Any]) -> None:
        payload = dict(message)
        with self._lock:
            self._sequence += 1
            payload.setdefault("sequence", self._sequence)
            payload.setdefault("kind", str(payload.get("type") or "message"))
            if "revision" in payload:
                payload.setdefault("document_revision", payload.get("revision"))
        self._outbound.put(payload)

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self._thread = None
