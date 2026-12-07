from __future__ import annotations

import unittest

from application.runtime_commands import RuntimeCommandSession


class RuntimeCommandSessionTests(unittest.TestCase):
    def test_command_request_ids_are_independent_and_not_coalesced(self) -> None:
        session = RuntimeCommandSession()
        session.configure({"data_contract": {"commands": [{
            "id": "device.start", "payload_type": "boolean", "requires_confirmation": True,
        }]}} , preserve=False)
        first = session.invoke("device.start", True)
        second = session.invoke("device.start", False)
        self.assertNotEqual(first["command_request_id"], second["command_request_id"])
        self.assertEqual(len(session.projection()["pending"]), 2)
        stale = session.confirm(first["command_request_id"], accepted=True, session_id="other")
        self.assertTrue(stale["old_session"])
        self.assertEqual(len(session.projection()["pending"]), 2)
        self.assertTrue(session.confirm(first["command_request_id"], accepted=True)["accepted"])
        self.assertTrue(session.confirm(second["command_request_id"], accepted=False)["accepted"] is False)
        self.assertEqual(session.projection()["pending"], [])

    def test_command_rejects_wrong_payload_and_unknown_command(self) -> None:
        session = RuntimeCommandSession()
        session.configure({"data_contract": {"commands": [{
            "id": "device.start", "payload_type": "boolean", "requires_confirmation": True,
        }]}}, preserve=False)
        self.assertEqual(session.invoke("device.start", 1)["error"], "payload_type")
        self.assertEqual(session.invoke("missing", True)["error"], "unknown_command")

    def test_request_ids_do_not_reuse_after_log_rollover(self) -> None:
        session = RuntimeCommandSession()
        session.configure({"data_contract": {"commands": [{"id": "device.start", "payload_type": "boolean"}]}}, preserve=False)
        ids = [session.invoke("device.start", bool(index % 2))["command_request_id"] for index in range(250)]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(ids[-1].endswith("-250"))

    def test_command_rejects_non_finite_numbers_and_invalid_colors(self) -> None:
        session = RuntimeCommandSession()
        session.configure({"data_contract": {"commands": [
            {"id": "device.level", "payload_type": "number"},
            {"id": "device.color", "payload_type": "color"},
        ]}}, preserve=False)
        self.assertEqual(session.invoke("device.level", float("nan"))["error"], "payload_type")
        self.assertEqual(session.invoke("device.level", float("inf"))["error"], "payload_type")
        self.assertEqual(session.invoke("device.color", "#GGGGGG")["error"], "payload_type")

    def test_command_without_confirmation_never_enters_pending_or_times_out(self) -> None:
        session = RuntimeCommandSession()
        session.configure({"data_contract": {"commands": [{
            "id": "device.ping", "payload_type": "none", "requires_confirmation": False,
        }]}}, preserve=False)
        result = session.invoke("device.ping")
        self.assertTrue(result["ok"])
        self.assertFalse(result["pending"])
        self.assertEqual(session.projection()["pending"], [])
        self.assertEqual(session.tick(now=10**9), [])

    def test_huge_integer_payload_is_rejected_instead_of_raising(self) -> None:
        session = RuntimeCommandSession()
        session.configure({"data_contract": {"commands": [{
            "id": "device.level", "payload_type": "number",
        }]}}, preserve=False)
        self.assertEqual(session.invoke("device.level", 10**10000)["error"], "payload_type")


if __name__ == "__main__":
    unittest.main()
