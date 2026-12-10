"""The stdio reader is the only path for host input: one failing message must not end it."""
from __future__ import annotations

import io
import json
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
        proc = types.SimpleNamespace(stdout=io.BytesIO(("\n".join(lines) + "\n").encode("utf-8")))
        host._stdio_inbound_loop(proc)

    def test_reader_survives_a_failing_handler_and_answers_the_failed_command(self) -> None:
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

    def test_a_failing_reply_does_not_end_the_reader_either(self) -> None:
        handled: list[str] = []

        def on_message(raw: str) -> None:
            handled.append(json.loads(raw)["name"])
            raise ValueError("handler bug")

        host, _posted = self._host(on_message)
        host.post_json = mock.Mock(side_effect=OSError("pipe closed"))
        with self.assertLogs("ui_productivity_gui", level="ERROR"):
            self._run(host, [_line("first", "r1"), _line("second", "r2")])
        self.assertEqual(handled, ["first", "second"])


if __name__ == "__main__":
    unittest.main()
