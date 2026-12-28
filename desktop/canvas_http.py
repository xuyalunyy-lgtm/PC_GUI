#!/usr/bin/env python3
"""Local offline HTTP bridge for the instant Web canvas (stdlib only)."""
from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import select
import socket
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from infrastructure.project_assets import ProjectAssets


MessageHandler = Callable[[dict[str, Any]], None]
MAX_POST_BYTES = 8 * 1024 * 1024
LATEST_WINS_TYPES = frozenset({"preview_program", "options"})


def _selection_ack(message: dict[str, Any]) -> bool:
    result = message.get("result")
    return message.get("type") == "command_result" and isinstance(result, dict) and result.get("command") == "select"


@dataclass(slots=True)
class _OutboundMessage:
    payload: dict[str, Any]
    wire: bytes

    @classmethod
    def encode(cls, payload: dict[str, Any]) -> _OutboundMessage:
        return cls(payload, json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _apply_widgets_patch_py(rows: list[dict[str, Any]], patch: dict[str, Any]) -> list[dict[str, Any]]:
    removed = set(patch.get("removed") or ())
    by_id = {str(w["id"]): w for w in rows if isinstance(w, dict) and w.get("id") and str(w["id"]) not in removed}
    order = [str(w["id"]) for w in rows if isinstance(w, dict) and w.get("id") and str(w["id"]) not in removed]
    for w in patch.get("upserted") or ():
        wid = str(w["id"])
        if wid not in by_id:
            order.append(wid)
        by_id[wid] = w
    if isinstance(patch.get("order"), list):
        order = [str(wid) for wid in patch["order"] if str(wid) in by_id]
    return [by_id[wid] for wid in order if wid in by_id]


def _merge_transient_message(older: dict[str, Any], newer: dict[str, Any]) -> dict[str, Any]:
    """Merge coalescible messages without dropping independent fields."""
    kind = str(newer.get("type") or "")
    if kind == "ui_delta":
        merged = dict(newer)
        older_changes = dict(older.get("changes") or {})
        newer_changes = dict(newer.get("changes") or {})
        merged_changes = dict(older_changes)
        merged_changes.update(newer_changes)
        if "widgets" in newer_changes:
            merged_changes.pop("widgets_patch", None)
        elif "widgets_patch" in newer_changes:
            if isinstance(older_changes.get("widgets"), list):
                merged_changes["widgets"] = _apply_widgets_patch_py(
                    older_changes["widgets"], newer_changes["widgets_patch"]
                )
                merged_changes.pop("widgets_patch", None)
            elif isinstance(older_changes.get("widgets_patch"), dict):
                old_p = older_changes["widgets_patch"]
                new_p = newer_changes["widgets_patch"]
                upserted = {str(w["id"]): w for w in (old_p.get("upserted") or ()) if isinstance(w, dict) and w.get("id")}
                removed = set(old_p.get("removed") or ())
                for wid in (new_p.get("removed") or ()):
                    upserted.pop(str(wid), None)
                    removed.add(str(wid))
                for w in (new_p.get("upserted") or ()):
                    if isinstance(w, dict) and w.get("id"):
                        wid = str(w["id"])
                        removed.discard(wid)
                        upserted[wid] = w
                combined: dict[str, Any] = {"upserted": list(upserted.values()), "removed": sorted(removed)}
                if "order" in new_p:
                    combined["order"] = list(new_p["order"])
                elif "order" in old_p:
                    combined["order"] = [wid for wid in old_p["order"] if wid not in removed]
                merged_changes["widgets_patch"] = combined
        merged["changes"] = merged_changes
        merged["base_revision"] = older.get("base_revision")
        merged["base_projection_sequence"] = older.get("base_projection_sequence")
        return merged
    if kind == "options":
        merged = dict(newer)
        options = dict(older.get("options") or {})
        options.update(newer.get("options") or {})
        merged["options"] = options
        return merged
    return newer


def _is_within(root: Path, candidate: Path) -> bool:
    """Return whether a resolved path is inside (or equal to) a root."""
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


DEFAULT_PREFERRED_PORT = 18765


class _ExclusiveLocalHTTPServer(ThreadingHTTPServer):
    """Localhost HTTP server that prevents silent dual-bind on Windows."""

    allow_reuse_address = False

    def server_bind(self) -> None:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


class CanvasHttpBridge:
    """Serve the canvas and its active project assets and relay JSON messages."""

    def __init__(
        self,
        web_root: Path,
        *,
        on_message: MessageHandler | None = None,
        extra_roots: dict[str, Path] | None = None,
        preferred_port: int | None = None,
    ) -> None:
        self.web_root = Path(web_root).resolve()
        self.on_message = on_message
        self._project_assets: ProjectAssets | None = None
        self._preview_font_root: Path | None = None
        self._previous_font_roots: deque[Path] = deque(maxlen=2)
        self.preview_fetch = False
        self._preview_frames: deque[tuple[str, bytes]] = deque(maxlen=2)
        self.extra_roots: dict[str, Path] = {
            key: Path(value).resolve() for key, value in (extra_roots or {}).items()
        }
        # A deque + condition lets us coalesce transient messages without
        # touching queue.Queue's private internals.  load/patch/command_result
        # remain ordered; only messages explicitly marked latest-wins collapse.
        self._outbound: deque[_OutboundMessage] = deque()
        self._page_batch: deque[_OutboundMessage] = deque()
        self._page_depth = 0
        self._outbound_condition = threading.Condition()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._preferred_port = int(preferred_port) if preferred_port and int(preferred_port) > 0 else None
        self.port = 0
        self._control_token = secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._sequence = 0
        self._telemetry: dict[str, Any] = {
            "inbound_messages": 0,
            "inbound_bytes": 0,
            "outbound_messages": 0,
            "outbound_bytes": 0,
            "inbound_by_type": {},
            "outbound_by_type": {},
        }

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    @property
    def control_token(self) -> str:
        return self._control_token

    def control_headers(self) -> dict[str, str]:
        return {"X-Bridge-Token": self._control_token}

    def _record_telemetry(self, direction: str, message: dict[str, Any], size: int) -> None:
        prefix = "inbound" if direction == "in" else "outbound"
        kind = str(message.get("type") or message.get("name") or "message")
        with self._lock:
            self._telemetry[prefix + "_messages"] += 1
            self._telemetry[prefix + "_bytes"] += max(0, int(size))
            counts = self._telemetry[prefix + "_by_type"]
            counts[kind] = int(counts.get(kind, 0)) + 1

    @property
    def telemetry(self) -> dict[str, Any]:
        with self._lock:
            return {
                "inbound_messages": int(self._telemetry["inbound_messages"]),
                "inbound_bytes": int(self._telemetry["inbound_bytes"]),
                "outbound_messages": int(self._telemetry["outbound_messages"]),
                "outbound_bytes": int(self._telemetry["outbound_bytes"]),
                "inbound_by_type": dict(self._telemetry["inbound_by_type"]),
                "outbound_by_type": dict(self._telemetry["outbound_by_type"]),
            }

    def set_project_assets(self, resources: ProjectAssets) -> None:
        with self._lock:
            if self._project_assets is None or self._project_assets.token != resources.token:
                self._previous_font_roots.clear()
                self._preview_frames.clear()
            self._project_assets = resources

    def set_preview_font_root(self, folder: Path) -> None:
        root = Path(folder).resolve()
        with self._lock:
            if root == self._preview_font_root:
                return
            if root in self._previous_font_roots:
                self._previous_font_roots.remove(root)
            if self._preview_font_root is not None:
                self._previous_font_roots.appendleft(self._preview_font_root)
            self._preview_font_root = root

    def _preview_font_bytes(self, name: str, digest: str | None) -> bytes | None:
        # A new compilation may remount a different subset with the same
        # filename while WebView is still fetching the preceding frame.
        if digest is not None and not re.fullmatch(r"[0-9a-f]{64}", digest):
            return None
        with self._lock:
            current = self._preview_font_root
            if current is None:
                return None
            roots = (current, *self._previous_font_roots) if digest else (current,)
        for root in roots:
            try:
                path = (root / name).resolve()
                if not _is_within(root, path) or not path.is_file():
                    continue
                data = path.read_bytes()
            except (OSError, ValueError, RuntimeError):
                continue
            if digest is None or hashlib.sha256(data).hexdigest() == digest:
                return data
        return None

    def set_extra_root(self, mount: str, folder: Path) -> None:
        self.extra_roots[mount.strip("/")] = Path(folder).resolve()

    def start(self) -> str:
        if self._server is not None:
            return self.base_url
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            # Reuse connections for frequent local commands and polls. Closing
            # each one (the HTTP/1.0 default) can exhaust Windows TCP endpoints.
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
                return

            def _host_ok(self) -> bool:
                return self.headers.get_all("Host") == [authority]

            def _origin_ok(self) -> bool:
                origins = self.headers.get_all("Origin")
                return origins is None or origins == [origin]

            def _token_ok(self) -> bool:
                tokens = self.headers.get_all("X-Bridge-Token")
                return (tokens is not None and len(tokens) == 1 and tokens[0].isascii()
                        and hmac.compare_digest(tokens[0], bridge._control_token))

            def _client_gone(self) -> bool:
                """True when the peer closed its side while this request waited."""
                try:
                    readable, _, _ = select.select([self.connection], [], [], 0)
                    return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
                except OSError:
                    return True

            def _reject(self, code: int, body: bytes) -> None:
                self.close_connection = True
                self._send(code, body, "text/plain")
                if self.command == "POST":
                    # Send EOF before closing a socket with unread request data.
                    # Otherwise Windows can reset it before the client sees the status.
                    try:
                        self.connection.shutdown(socket.SHUT_WR)
                        deadline = time.monotonic() + 0.25
                        remaining = 64 * 1024
                        while remaining and (timeout := deadline - time.monotonic()) > 0:
                            self.connection.settimeout(timeout)
                            chunk = self.rfile.read1(min(8192, remaining))
                            if not chunk:
                                break
                            remaining -= len(chunk)
                    except OSError:
                        pass  # Disconnected or timed out; rejection is complete.

            def _send(
                self,
                code: int,
                body: bytes,
                content_type: str,
                *,
                cache_control: str = "no-store",
                etag: str | None = None,
            ) -> None:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", cache_control)
                if etag:
                    self.send_header("ETag", etag)
                if self.close_connection:
                    self.send_header("Connection", "close")
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _send_static_file(self, file_path: Path, mime: str, query: str) -> None:
                st = file_path.stat()
                etag = f'W/"{st.st_size:x}-{st.st_mtime_ns:x}"'
                cache_control = "public, max-age=31536000, immutable" if "v=" in query else "no-cache"
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.send_header("Cache-Control", cache_control)
                    if self.close_connection:
                        self.send_header("Connection", "close")
                    self.end_headers()
                    return
                self._send(200, file_path.read_bytes(), mime, cache_control=cache_control, etag=etag)

            def do_OPTIONS(self) -> None:  # noqa: N802
                self._reject(403, b"cross-origin requests are not allowed")

            def _send_project_asset(self, ref: str) -> None:
                token, _, name = ref.partition("/")
                with bridge._lock:
                    resources = bridge._project_assets
                if resources is None or token != resources.token or not name:
                    self._send(404, b"not found", "text/plain")
                    return
                try:
                    file_path = resources.resolve(unquote(name, errors="strict"))
                    data = file_path.read_bytes() if file_path is not None else None
                except (OSError, ValueError):
                    file_path, data = None, None
                if data is None or file_path is None:
                    self._send(404, b"not found", "text/plain")
                    return

                code = 200
                mime = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
                if file_path.suffix.lower() == ".gif":
                    from infrastructure.lvgl_assets import prepare_gif_for_lvgl
                    try:
                        data = prepare_gif_for_lvgl(data)
                    except (OSError, ValueError, RuntimeError):
                        code, data, mime = 422, b"GIF conversion failed", "text/plain"
                elif file_path.suffix == ".wasm":
                    mime = "application/wasm"

                # File I/O and conversion run without the context lock, so a slow
                # image cannot block an activation or another image request.
                with bridge._lock:
                    active = bridge._project_assets is resources
                if active:
                    self._send(code, data, mime)
                else:
                    self._send(404, b"not found", "text/plain")

            def do_GET(self) -> None:  # noqa: N802
                if not self._host_ok():
                    self._reject(403, b"invalid host")
                    return
                parsed = urlparse(self.path)
                project_prefix = "/assets/project/"
                if parsed.path.startswith(project_prefix):
                    self.close_connection = True
                    self._send_project_asset(parsed.path[len(project_prefix):])
                    return
                path = unquote(parsed.path)
                if path == "/api/preview":
                    # WebView receives a capability for one frame only. Never
                    # put the ticket in URLs or expose the bridge control token.
                    tickets = self.headers.get_all("X-Preview-Ticket") or []
                    if not self._origin_ok() or len(tickets) != 1 or not tickets[0].isascii():
                        self._reject(403, b"invalid preview request")
                        return
                    with bridge._lock:
                        data = next((raw for key, raw in bridge._preview_frames
                                     if hmac.compare_digest(tickets[0], key)), None)
                    # Reuse the local HTTP/1.1 connection when switching pages.
                    # Authorize each GET separately, including on a reused socket.
                    if "Transfer-Encoding" in self.headers or "Content-Length" in self.headers:
                        self.close_connection = True
                    try:
                        if data is None:
                            self._send(404, b"expired", "text/plain")
                        else:
                            self._send(200, data, "application/json")
                    except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                        # Superseded requests can disconnect even after ticket expiry.
                        self.close_connection = True
                    return
                if path == "/api/pull":
                    if not self._origin_ok():
                        self._reject(403, b"invalid origin")
                        return
                    if not self._token_ok():
                        self._reject(401, b"missing bridge token")
                        return
                    messages: list[_OutboundMessage] = []
                    # 长轮询：消息一到立即返回，消除 Web 端固定 50ms 等待。
                    with bridge._outbound_condition:
                        if "wait=" in (parsed.query or "") and not bridge._outbound:
                            bridge._outbound_condition.wait(timeout=20.0)
                        if self._client_gone():
                            # The page that asked was closed or reloaded while this
                            # poll waited. Leave the messages for the poll of the
                            # page that replaced it, and wake that poll.
                            bridge._outbound_condition.notify()
                            self.close_connection = True
                            return
                        while bridge._outbound:
                            messages.append(bridge._outbound.popleft())
                    sizes = b",".join(str(len(message.wire)).encode("ascii") for message in messages)
                    parts = [b'{"messages":[']
                    for index, message in enumerate(messages):
                        if index:
                            parts.append(b",")
                        parts.append(message.wire)
                    parts.extend((b'],"message_bytes":[', sizes, b']}'))
                    payload = b"".join(parts)
                    try:
                        self._send(200, payload, "application/json; charset=utf-8")
                    except OSError:
                        # The peer vanished between the check and the write: the
                        # messages were not delivered, so put them back in order.
                        with bridge._outbound_condition:
                            bridge._outbound.extendleft(reversed(messages))
                            bridge._outbound_condition.notify()
                        self.close_connection = True
                    return
                # Asset fetches may be cancelled on page changes. They do not
                # share the native host's long-lived control connections.
                self.close_connection = True
                if path.startswith("/assets/"):
                    if path.startswith("/assets/preview_fonts/"):
                        name = path[len("/assets/preview_fonts/"):]
                        versions = parse_qs(parsed.query, keep_blank_values=True).get("v", [None])
                        digest = versions[0] if len(versions) == 1 else ""
                        data = bridge._preview_font_bytes(name, digest)
                        if data is not None:
                            cache = "public, max-age=31536000, immutable" if digest else "no-cache"
                            self._send(200, data, "application/octet-stream", cache_control=cache)
                            return
                    self._send(404, b"not found", "text/plain")
                    return
                for mount, root in bridge.extra_roots.items():
                    prefix = f"/{mount}/"
                    if path == f"/{mount}" or path.startswith(prefix):
                        rel = path[len(prefix):] if path.startswith(prefix) else "index.html"
                        file_path = (root / rel).resolve()
                        if _is_within(root, file_path) and file_path.is_file():
                            mime = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
                            if file_path.suffix == ".js":
                                mime = "application/javascript; charset=utf-8"
                            elif file_path.suffix == ".wasm":
                                mime = "application/wasm"
                            self._send_static_file(file_path, mime, parsed.query or "")
                            return
                        self._send(404, b"not found", "text/plain")
                        return
                rel_path = path.lstrip("/") or "index.html"
                file_path = (bridge.web_root / rel_path).resolve()
                if not _is_within(bridge.web_root, file_path) or not file_path.is_file():
                    self._send(404, b"not found", "text/plain")
                    return
                mime = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
                if file_path.suffix == ".js":
                    self._send_static_file(file_path, "application/javascript; charset=utf-8", parsed.query or "")
                    return
                if file_path.suffix == ".css":
                    self._send_static_file(file_path, "text/css; charset=utf-8", parsed.query or "")
                    return
                if file_path.suffix == ".wasm":
                    self._send_static_file(file_path, "application/wasm", parsed.query or "")
                    return
                data = file_path.read_bytes()
                if file_path.suffix == ".html":
                    mime = "text/html; charset=utf-8"
                    if file_path.name == "index.html":
                        html_text = data.decode("utf-8")
                        query = parsed.query or ""
                        if "automation=1" in query or os.environ.get("AGENT_GUI_AUTOMATION") == "1":
                            inject = '  <script src="automation_selection.js"></script>\n  <script src="automation.js"></script>\n</body>'
                            if "automation.js" not in html_text and "</body>" in html_text:
                                html_text = html_text.replace("</body>", inject, 1)
                        def _stamp(match: re.Match[str]) -> str:
                            attr, url = match.group(1), match.group(2)
                            if "?" in url or url.startswith(("http://", "https://", "data:")):
                                return match.group(0)
                            target = None
                            if url.startswith("/"):
                                parts = url.lstrip("/").split("/", 1)
                                if len(parts) == 2 and parts[0] in bridge.extra_roots:
                                    cand = (bridge.extra_roots[parts[0]] / parts[1]).resolve()
                                    if _is_within(bridge.extra_roots[parts[0]], cand) and cand.is_file():
                                        target = cand
                            else:
                                cand = (bridge.web_root / url).resolve()
                                if _is_within(bridge.web_root, cand) and cand.is_file():
                                    target = cand
                            if target is None:
                                return match.group(0)
                            st = target.stat()
                            return f'{attr}="{url}?v={st.st_size:x}-{st.st_mtime_ns:x}"'
                        html_text = re.sub(r'(src|href)="([^"]+\.(?:js|css))"', _stamp, html_text)
                        data = html_text.encode("utf-8")
                self._send(200, data, mime)

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path != "/api/push":
                    self.close_connection = True
                    self._send(404, b"not found", "text/plain")
                    return
                if not self._host_ok():
                    self._reject(403, b"invalid host")
                    return
                if not self._origin_ok():
                    self._reject(403, b"invalid origin")
                    return
                if not self._token_ok():
                    self._reject(401, b"missing bridge token")
                    return
                types = self.headers.get_all("Content-Type", [])
                if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
                    self._reject(415, b"application/json required")
                    return
                try:
                    lengths = self.headers.get_all("Content-Length", [])
                    length = int(lengths[0]) if len(lengths) == 1 else -1
                except ValueError:
                    length = -1
                if length < 0 or self.headers.get("Transfer-Encoding") is not None:
                    self.close_connection = True
                    self._send(400, b"invalid content length", "text/plain")
                    return
                if length > MAX_POST_BYTES:
                    self.close_connection = True
                    self._send(413, b"request too large", "text/plain")
                    return
                raw = self.rfile.read(length) if length else b"{}"
                if length and len(raw) != length:
                    self.close_connection = True
                    self._send(400, b"incomplete message body", "text/plain")
                    return
                try:
                    message = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send(400, b"bad json", "text/plain")
                    return
                if isinstance(message, dict):
                    bridge._record_telemetry("in", message, len(raw))
                if bridge.on_message is not None:
                    try:
                        bridge.on_message(message if isinstance(message, dict) else {"type": "unknown"})
                    except Exception:  # noqa: BLE001
                        self._send(500, b"message handler failed", "text/plain")
                        return
                self._send(200, b'{"ok":true}', "application/json")

        # Prefer fixed localhost port when configured so persistent WebView2 cache
        # hits across launches; fall back cleanly to an ephemeral port if occupied.
        server: ThreadingHTTPServer | None = None
        if self._preferred_port is not None:
            try:
                server = _ExclusiveLocalHTTPServer(("127.0.0.1", self._preferred_port), Handler)
            except OSError:
                server = None
        if server is None:
            server = _ExclusiveLocalHTTPServer(("127.0.0.1", 0), Handler)
        self._server = server
        self.port = int(self._server.server_address[1])
        authority = f"127.0.0.1:{self.port}"
        origin = f"http://{authority}"
        self._thread = threading.Thread(target=self._server.serve_forever, name="canvas-http", daemon=True)
        self._thread.start()
        return self.base_url

    @contextmanager
    def page_response(self):
        # Don't hold the transport lock during scene construction or while
        # starting the compiler. Its replies must not overtake the scene.
        with self._outbound_condition:
            self._page_depth += 1
        try:
            yield
        finally:
            with self._outbound_condition:
                self._page_depth -= 1
                if not self._page_depth:
                    while self._page_batch:
                        self._enqueue_locked(self._page_batch.popleft())
                    self._outbound_condition.notify()

    def post_json(self, message: dict[str, Any]) -> None:
        payload = dict(message)
        with self._lock:
            self._sequence += 1
            payload.setdefault("sequence", self._sequence)
            payload.setdefault("kind", str(payload.get("type") or "message"))
            if "revision" in payload:
                payload.setdefault("document_revision", payload.get("revision"))
        queued = _OutboundMessage.encode(payload)
        self._record_telemetry("out", payload, len(queued.wire))
        message_type = str(payload.get("type") or "")
        if (self.preview_fetch and message_type == "preview_program" and payload.get("page_preview")
                and not payload.get("preview_delta")
                and payload.get("program") and len(queued.wire) >= 65536):
            # Keep large programs out of the ordered control pipe. Selection
            # responses can be delivered while Chromium decodes the frame.
            # Keep hot edits in order so that the next indexed edit has a base.
            ticket = secrets.token_urlsafe(32)
            with self._lock:
                self._preview_frames.append((ticket, queued.wire))
            queued = _OutboundMessage.encode({
                "type": message_type, "ticket": ticket, "bytes": len(queued.wire),
                "document_revision": payload.get("document_revision"), "sequence": payload["sequence"],
                "page": payload.get("page"), "lvgl_release": payload.get("lvgl_release"),
                "resource_scope": payload["program"].get("resource_scope"),
                "runtime_revision": payload.get("runtime_revision"),
            })
        with self._outbound_condition:
            if self._page_depth:
                self._page_batch.append(queued)
                return
            self._enqueue_locked(queued)
            self._outbound_condition.notify()

    def _enqueue_locked(self, queued: _OutboundMessage) -> None:
        payload = queued.payload
        message_type = str(payload.get("type") or "")
        if message_type == "ui_delta":
            # The inspector and canvas options for a confirmed selection
            # must both reach the client before its acknowledgement.
            for offset, item in enumerate(reversed(self._outbound), 1):
                previous = item.payload
                if previous.get("type") == "ui_state" or _selection_ack(previous):
                    break
                if previous.get("type") == "ui_delta":
                    if (previous.get("projection_sequence") == payload.get("base_projection_sequence")
                            and previous.get("revision") == payload.get("base_revision")):
                        queued = _OutboundMessage.encode(_merge_transient_message(previous, payload))
                        del self._outbound[-offset]
                    break
        elif message_type in LATEST_WINS_TYPES:
            for offset, item in enumerate(reversed(self._outbound), 1):
                if message_type == "options" and _selection_ack(item.payload):
                    break
                if item.payload.get("type") != message_type:
                    continue
                if message_type == "options":
                    queued = _OutboundMessage.encode(_merge_transient_message(item.payload, payload))
                del self._outbound[-offset]
                break
        self._outbound.append(queued)

    def record_inbound_message(self, message: dict[str, Any], byte_len: int) -> None:
        self._record_telemetry("in", message, byte_len)

    def drain_outbound_envelope(self, timeout: float = 0.5) -> bytes | None:
        """Wait for queued outbound messages and return a single-line UTF-8 JSON envelope."""
        messages: list[_OutboundMessage] = []
        with self._outbound_condition:
            if not self._outbound and not getattr(self, "_stopped", False):
                self._outbound_condition.wait(timeout=max(0.01, float(timeout)))
            while self._outbound:
                messages.append(self._outbound.popleft())
        if not messages:
            return None
        sizes = b",".join(str(len(message.wire)).encode("ascii") for message in messages)
        parts = [b'{"messages":[']
        for index, message in enumerate(messages):
            if index:
                parts.append(b",")
            parts.append(message.wire)
        parts.extend((b'],"message_bytes":[', sizes, b']}'))
        return b"".join(parts)

    def stop(self) -> None:
        self._stopped = True
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        with self._outbound_condition:
            self._outbound_condition.notify_all()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
