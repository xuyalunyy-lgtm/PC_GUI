"""Deterministic vectors for the session-scoped data arbitration engine."""
from __future__ import annotations

import unittest

from runtime_data import RuntimeDataSession


def project(ownership: str = "external", value_type: str = "number") -> dict:
    default = 0 if value_type == "number" else (False if value_type == "boolean" else "")
    return {
        "framework": "lvgl",
        "screen": {"width": 120, "height": 80},
        "initial_page": "main",
        "data_contract": {
            "version": 1,
            "points": [{
                "id": "device.value", "type": value_type, "access": "read_write",
                "ownership": ownership, "default": default,
            }],
        },
        "pages": [{"name": "main", "widgets": []}],
    }


class RuntimeDataSessionTests(unittest.TestCase):
    def session(self, ownership: str = "external", value_type: str = "number") -> RuntimeDataSession:
        state = RuntimeDataSession(log_capacity=8)
        state.configure(project(ownership, value_type), preserve=False)
        return state

    def test_external_device_value_wins_after_confirm_and_stale_ack_cannot_rewind(self) -> None:
        state = self.session("external")
        state.receive("device.value", 10, sequence=10)
        request = state.request_write("device.value", 20, sequence=11)
        self.assertEqual(state.value_for("device.value", "two_way")[1:], (20, "pending"))
        state.receive("device.value", 30, sequence=12)
        result = state.confirm("device.value", request["request_id"], accepted=True, value=20, sequence=11)
        self.assertTrue(result["ok"])
        self.assertEqual(state.value_for("device.value", "two_way")[1:], (30, "data"))

    def test_ui_override_caches_new_device_value_and_release_reveals_it(self) -> None:
        state = self.session("ui")
        state.receive("device.value", 10, sequence=10)
        request = state.request_write("device.value", 20, sequence=11)
        state.receive("device.value", 30, sequence=12)
        state.confirm("device.value", request["request_id"], accepted=True, value=20, sequence=11)
        self.assertEqual(state.value_for("device.value", "two_way")[1:], (20, "session"))
        state.release("device.value")
        self.assertEqual(state.value_for("device.value", "two_way")[1:], (30, "data"))

    def test_last_write_wins_uses_operation_order_and_discards_old_confirmation(self) -> None:
        state = self.session("last_write_wins")
        state.receive("device.value", 1, sequence=1)
        request = state.request_write("device.value", 2, sequence=2)
        state.receive("device.value", 3, sequence=3)
        state.confirm("device.value", request["request_id"], accepted=True, value=2, sequence=2)
        self.assertEqual(state.value_for("device.value", "two_way")[1:], (3, "data"))
        stale = state.receive("device.value", 1, sequence=1)
        self.assertTrue(stale["stale"])
        self.assertEqual(state.value_for("device.value", "two_way")[1], 3)

    def test_one_pending_write_coalesces_and_rejection_restores_previous_value(self) -> None:
        state = self.session("external")
        state.receive("device.value", 10, sequence=1)
        first = state.request_write("device.value", 20, sequence=2)
        queued = state.request_write("device.value", 30, sequence=3)
        self.assertTrue(queued["queued"])
        confirmed = state.confirm("device.value", first["request_id"], accepted=True, value=20, sequence=2)
        next_request = confirmed["next_write"]
        self.assertIsNotNone(next_request)
        state.confirm("device.value", next_request["request_id"], accepted=False, reason="rejected", sequence=3)
        self.assertEqual(state.value_for("device.value", "two_way")[1:], (20, "data"))
        point = state.projection()["points"][0]
        self.assertEqual(point["failed_value"], 30)
        self.assertEqual(point["failure_reason"], "rejected")

    def test_offline_timeout_and_string_boundary_are_visible_without_touching_design(self) -> None:
        state = self.session("external")
        state.set_connected("device.value", False)
        failed = state.request_write("device.value", 1)
        self.assertFalse(failed["ok"])
        self.assertTrue(failed["offline"])
        state.set_connected("device.value", True)
        request = state.retry("device.value")
        self.assertTrue(request["ok"])
        state.tick(now=10**9)
        self.assertEqual(state.projection()["points"][0]["failure_reason"], "等待设备确认超时")

        text = self.session("external", "string")
        text.receive("device.value", "x" * 255)
        with self.assertRaises(ValueError):
            text.receive("device.value", "x" * 256)


if __name__ == "__main__":
    unittest.main()
