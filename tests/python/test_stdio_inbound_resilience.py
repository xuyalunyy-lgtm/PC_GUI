"""Host input: one reader drains the pipe, one worker runs messages, and a failing message ends neither."""
from __future__ import annotations

import io
import json
import queue
import threading
import types
import unittest
from unittest import mock

from desktop.webview2_embed import WebView2Host


def _line(name: str, request_id: str | None) -> str:
    payload = {} if request_id is None else {"request_id": request_id}
    return json.dumps({"type": "command", "name": name, "payload": payload})


class StdioInboundResilienceTests(unittest.TestCase):
    def _host(self, on_message) -> tuple[WebView2Host, list[dict]]:
        host = WebView2Host.__new__(WebView2Host)
        host._stdio_stop = threading.Event()
        host._http = mock.Mock()
        host.on_message = on_message
        posted: list[dict] = []
        host.post_json = posted.append
        return host, posted

    def _run(self, host: WebView2Host, lines: list[str]) -> None:
        """Read everything, then dispatch it, on this thread (deterministic)."""
        inbound: queue.Queue = queue.Queue()
        proc = types.SimpleNamespace(stdout=io.BytesIO(("\n".join(lines) + "\n").encode("utf-8")))
        host._stdio_inbound_loop(proc, inbound)
        host._inbound_dispatch_loop(inbound)

    def test_raw_pipe_reads_chunks_across_utf8_and_message_boundaries(self) -> None:
        class RawPipe(io.RawIOBase):
            def __init__(self, chunks):
                self.chunks = list(chunks)
                self.reads = 0

            def readable(self):
                return True

            def readinto(self, buffer):
                self.reads += 1
                if not self.chunks:
                    return 0
                chunk = self.chunks[0]
                size = min(len(buffer), len(chunk))
                buffer[:size] = chunk[:size]
                if size == len(chunk):
                    self.chunks.pop(0)
                else:
                    self.chunks[0] = chunk[size:]
                return size

        first = json.dumps({"name": "选中", "type": "command"}, ensure_ascii=False).encode() + b"\n"
        second = _line("select", "x" * (io.DEFAULT_BUFFER_SIZE * 2)).encode() + b"\n"
        third = _line("undo", "r3").encode() + b"\n"
        split = first.index("选".encode()) + 1
        pipe = RawPipe([first[:split], first[split:] + second[:5], second[5:] + third])
        self.addCleanup(pipe.close)
        proc = types.SimpleNamespace(stdout=pipe)
        host, _ = self._host(lambda _: None)
        host._stdio_inbound_loop(proc)
        self.assertIs(proc.stdout, pipe)
        for line in (first, second, third):
            message, size = host._stdio_inbound.get_nowait()
            self.assertEqual(message, json.loads(line))
            self.assertEqual(size, len(line))
        self.assertIsNone(host._stdio_inbound.get_nowait())
        self.assertLessEqual(pipe.reads, 7)

    def test_dispatcher_survives_a_failing_handler_and_answers_the_failed_command(self) -> None:
        handled: list[str] = []

        def on_message(raw: str) -> None:
            name = json.loads(raw)["name"]
            handled.append(name)
            if name == "boom":
                raise KeyError("unexpected state")

        host, posted = self._host(on_message)
        with self.assertLogs("ui_productivity_gui", level="WARNING") as logs:
            self._run(host, [_line("boom", "r1"), "{not json", _line("after", "r2")])

        self.assertEqual(handled, ["boom", "after"], "messages after the failure must still be delivered")
        self.assertEqual(len(posted), 1)
        result = posted[0]["result"]
        self.assertEqual(posted[0]["type"], "command_result")
        self.assertEqual((result["ok"], result["request_id"], result["command"]), (False, "r1", "boom"))
        text = "\n".join(logs.output)
        self.assertIn("KeyError", text)
        self.assertIn("unparsable", text)

    def test_failure_without_a_request_id_is_logged_but_not_answered(self) -> None:
        def on_message(raw: str) -> None:
            raise RuntimeError("projection failed")

        host, posted = self._host(on_message)
        with self.assertLogs("ui_productivity_gui", level="ERROR"):
            self._run(host, [json.dumps({"type": "ready"}), _line("select", None)])
        self.assertEqual(posted, [])

    def test_a_failing_reply_does_not_end_the_dispatcher_either(self) -> None:
        handled: list[str] = []

        def on_message(raw: str) -> None:
            handled.append(json.loads(raw)["name"])
            raise ValueError("handler bug")

        host, _posted = self._host(on_message)
        host.post_json = mock.Mock(side_effect=OSError("pipe closed"))
        with self.assertLogs("ui_productivity_gui", level="ERROR"):
            self._run(host, [_line("first", "r1"), _line("second", "r2")])
        self.assertEqual(handled, ["first", "second"])

    def test_reader_keeps_draining_while_a_command_is_running(self) -> None:
        """A slow command must not stop the pipe being read, or the host's writes would block."""
        release = threading.Event()
        started = threading.Event()
        handled: list[str] = []

        def on_message(raw: str) -> None:
            name = json.loads(raw)["name"]
            if name == "slow":
                started.set()
                self.assertTrue(release.wait(10))
            handled.append(name)

        host, _posted = self._host(on_message)
        inbound: queue.Queue = queue.Queue()
        worker = threading.Thread(target=host._inbound_dispatch_loop, args=(inbound,), daemon=True)
        worker.start()
        lines = [_line("slow", "r0")] + [_line(f"m{i}", f"r{i + 1}") for i in range(200)]
        proc = types.SimpleNamespace(stdout=io.BytesIO(("\n".join(lines) + "\n").encode("utf-8")))
        host._stdio_inbound_loop(proc, inbound)  # returns only after reading every line
        self.assertTrue(started.wait(10))
        self.assertEqual(handled, [], "the slow command is still running")
        release.set()
        worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(handled, ["slow"] + [f"m{i}" for i in range(200)], "arrival order is preserved")


if __name__ == "__main__":
    unittest.main()
