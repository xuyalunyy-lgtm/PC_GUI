"""Deterministic vectors for the session-scoped data arbitration engine."""
from __future__ import annotations

import unittest

from application.runtime_data import RuntimeDataSession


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
    def test_static_document_drops_previous_subscription_snapshot(self) -> None:
        state = self.session()
        self.assertIsNotNone(state._project)
        static = project()
        del static["data_contract"]
        state.configure(static, preserve=False)
        state.set_active_page(None, "main")
        self.assertIsNone(state._project)
        self.assertEqual(state._active_subscriptions, set())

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
        self.assertEqual(state.value_for("device.value", "two_way")[1:], (3, "data"))
        state.confirm("device.value", request["request_id"], accepted=True, value=2, sequence=2)
        self.assertEqual(state.value_for("device.value", "two_way")[1:], (3, "data"))
        stale = state.receive("device.value", 1, sequence=1)
        self.assertTrue(stale["stale"])
        self.assertEqual(state.value_for("device.value", "two_way")[1], 3)

    def test_unsequenced_late_confirmation_cannot_replace_new_device_value(self) -> None:
        state = self.session("last_write_wins")
        state.receive("device.value", 10, sequence=1)
        request = state.request_write("device.value", 20)
        state.receive("device.value", 30, sequence=2)
        state.confirm("device.value", request["write_request_id"], accepted=True, value=20)
        self.assertEqual(state.value_for("device.value", "two_way")[1:], (30, "data"))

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

    def test_ui_rejection_restores_previous_valid_override(self) -> None:
        state = self.session("ui")
        state.receive("device.value", 10, sequence=1)
        accepted = state.request_write("device.value", 20)
        state.confirm("device.value", accepted["write_request_id"], accepted=True)
        state.receive("device.value", 30, sequence=2)
        rejected = state.request_write("device.value", 40)
        state.confirm("device.value", rejected["write_request_id"], accepted=False, reason="拒绝")
        self.assertEqual(state.value_for("device.value", "two_way")[1:], (20, "session"))

    def test_old_session_and_duplicate_device_callbacks_are_discarded(self) -> None:
        state = self.session("external")
        old_session = state.session_id
        state.receive("device.value", 10, sequence=5, session_id=old_session)
        duplicate = state.receive("device.value", 11, sequence=5, session_id=old_session)
        self.assertTrue(duplicate["stale"])
        state.reset()
        state.configure(project("external"), preserve=False)
        late = state.receive("device.value", 99, sequence=6, session_id=old_session)
        self.assertTrue(late["old_session"])

    def test_binding_direction_changes_visible_value(self) -> None:
        state = self.session("ui")
        state.receive("device.value", 10, sequence=1)
        request = state.request_write("device.value", 20)
        self.assertEqual(state.value_for("device.value", "read")[1:], (10, "data"))
        self.assertEqual(state.value_for("device.value", "write")[1:], (20, "session"))
        state.confirm("device.value", request["write_request_id"], accepted=True)
        state.receive("device.value", 30, sequence=2)
        self.assertEqual(state.value_for("device.value", "write")[1], 20)

    def test_disconnect_sample_keeps_last_valid_device_value(self) -> None:
        state = self.session("external")
        state.receive("device.value", 10, sequence=1)
        result = state.receive("device.value", 99, sequence=2, connected=False)
        self.assertTrue(result["offline"])
        self.assertFalse(result["updated"])
        self.assertEqual(state.value_for("device.value", "read")[1:], (10, "data"))
        point = state.projection()["points"][0]
        self.assertFalse(point["connected"])
        self.assertEqual(point["quality"], "offline")

    def test_disconnect_without_value_is_metadata_only(self) -> None:
        state = self.session("external")
        state.receive("device.value", 12, sequence=1)
        result = state.receive("device.value", None, connected=False, quality="offline")
        self.assertTrue(result["ok"])
        self.assertTrue(result["offline"])
        self.assertEqual(state.value_for("device.value", "read")[1:], (12, "data"))

    def test_offline_only_batch_does_not_claim_a_value_update(self) -> None:
        state = self.session("external")
        state.receive("device.value", 12, sequence=1)
        result = state.receive_batch([{
            "point": "device.value", "value": None, "sequence": 2,
            "connected": False, "quality": "offline",
        }])
        self.assertTrue(result["ok"])
        self.assertFalse(result["updated"])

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
