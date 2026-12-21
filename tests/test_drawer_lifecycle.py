"""Drawer support case lifecycle (BACKEND_HANDOFF.md acceptance criteria).

Acceptance targets:
- Drawer confirmation persists durably, not only in one update response.
- Later status reads still show the result and a proper terminal state.
- Replay keeps the same job, never fires the solenoid twice, no new task.
- Errors/cancel/revocation keep the normal job lifecycle.
- Simulation stays distinct; drawer confirmation is never print evidence and
  physical_print_verified never flips true for a simulated case.
"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet

from printer_support.config import Settings
from printer_support.service import Broker, Problem
from printer_support.execution_mcp import ExecutionService


class DrawerLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.settings = Settings(str(Path(self.tmp.name) / "drawer.db"),
                                 Fernet.generate_key().decode(),
                                 "i" * 40, "a" * 40, "w" * 40,
                                 mode="simulation", worker_id="kv804-mcp-lab-01")
        self.broker = Broker(self.settings)
        self.service = ExecutionService(self.broker)
        self.service.worker_alive = True
        self.code = self.service.grant_from_local_console(True)["support_session_code"]
        self.service.start(self.code, True)

    def tearDown(self):
        self.broker.close()
        self.tmp.cleanup()

    def _job_row(self):
        row = self.broker.db.execute("SELECT * FROM jobs").fetchone()
        return dict(row)

    def test_01_kick_is_persisted_during_job(self):
        result = self.service.update(self.code, "DRAWER_KICK", True)
        self.assertEqual(result["drawer_kick_result"]["status"], "KICK_PULSE_SENT_SIMULATED")
        job = self._job_row()
        self.assertEqual(job["drawer_status"], "KICK_PULSE_SENT_SIMULATED")
        self.assertIsNotNone(job["drawer_kick_at"])

    def test_02_kick_replay_does_not_fire_solenoid_twice(self):
        first = self.service.update(self.code, "DRAWER_KICK", True)
        second = self.service.update(self.code, "DRAWER_KICK", True)
        self.assertTrue(second["drawer_kick_result"]["replayed"])
        self.assertEqual(first["drawer_kick_result"]["status"],
                         second["drawer_kick_result"]["status"])
        # Exactly one kick event in the durable event log.
        events = self.broker.db.execute(
            "SELECT COUNT(*) FROM events WHERE job=? AND status='DRAWER_KICK'",
            (first["job_id"],)).fetchone()[0]
        self.assertEqual(events, 1)

    def test_03_drawer_ok_closes_job_terminal_with_persisted_verdict(self):
        self.service.update(self.code, "DRAWER_KICK", True)
        result = self.service.update(self.code, "DRAWER_OK", True)
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["drawer_status"], "DRAWER_CONFIRMED_WORKING")
        self.assertEqual(result["resolution"], "DRAWER_CONFIRMED")
        job = self._job_row()
        self.assertEqual(job["status"], "COMPLETED")
        self.assertEqual(job["drawer_status"], "DRAWER_CONFIRMED_WORKING")

    def test_04_status_read_after_close_still_shows_drawer_result(self):
        self.service.update(self.code, "DRAWER_KICK", True)
        self.service.update(self.code, "DRAWER_OK", True)
        later = self.service.status(self.code)
        self.assertEqual(later["status"], "COMPLETED")
        self.assertEqual(later["drawer_status"], "DRAWER_CONFIRMED_WORKING")

    def test_05_drawer_failed_becomes_need_human_not_completed(self):
        self.service.update(self.code, "DRAWER_KICK", True)
        result = self.service.update(self.code, "DRAWER_FAILED", True)
        self.assertEqual(result["status"], "NEED_HUMAN")
        self.assertEqual(result["reason_code"], "DRAWER_NOT_CONFIRMED")
        self.assertEqual(result["drawer_status"], "DRAWER_NEEDS_INSPECTION")

    def test_06_drawer_confirmation_is_never_print_evidence(self):
        self.service.update(self.code, "DRAWER_KICK", True)
        result = self.service.update(self.code, "DRAWER_OK", True)
        self.assertFalse(result["physical_print_verified"])
        job = self._job_row()
        self.assertFalse(bool(job["print_attempted"]))

    def test_07_stale_kick_data_cannot_omit_terminal_state(self):
        # The salon QA case: kick then DRAWER_OK must NOT leave the job in
        # WAITING_PRINT_CONFIRMATION with only an ephemeral drawer_status.
        self.service.update(self.code, "DRAWER_KICK", True)
        result = self.service.update(self.code, "DRAWER_OK", True)
        self.assertNotEqual(result["status"], "WAITING_PRINT_CONFIRMATION")

    def test_08_drawer_ok_without_kick_and_without_print_rejected(self):
        # No kick sent, job still QUEUED: there is nothing to confirm yet.
        with self.assertRaises(Problem) as caught:
            self.service.update(self.code, "DRAWER_OK", True)
        self.assertEqual(caught.exception.code, "DRAWER_CONFIRMATION_NOT_READY")
        job = self._job_row()
        self.assertEqual(job["status"], "QUEUED")

    def test_09_drawer_close_requires_fresh_confirmation(self):
        with self.assertRaises(Problem) as caught:
            self.service.update(self.code, "DRAWER_OK", False)
        self.assertEqual(caught.exception.code, "FRESH_CUSTOMER_CONFIRMATION_REQUIRED")

    def test_10_print_ok_cannot_retroactively_claim_a_drawer_case(self):
        self.service.update(self.code, "DRAWER_KICK", True)
        result = self.service.update(self.code, "DRAWER_OK", True)
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["resolution"], "DRAWER_CONFIRMED")
        # PRINT_OK on the closed drawer-only case must not fabricate print evidence.
        with self.assertRaises(Problem) as caught:
            self.service.update(self.code, "PRINT_OK", True)
        self.assertEqual(caught.exception.code, "PRINT_CONFIRMATION_NOT_READY")
        later = self.service.status(self.code)
        self.assertEqual(later["resolution"], "DRAWER_CONFIRMED")
        self.assertFalse(later["physical_print_verified"])
        # The completed drawer case keeps exactly one job; no new task possible.
        self.assertEqual(self.broker.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)

    def test_11_webhook_rest_tools_drawer_flow_shape(self):
        from starlette.testclient import TestClient
        from printer_support.execution_mcp_transport import create_app
        token = "test_mcp_token_012345678901234567890123456789"
        client = TestClient(create_app(self.service, token))
        headers = {"Authorization": f"Bearer {token}"}
        for action, expected_key in [("DRAWER_KICK", "drawer_kick_result"),
                                     ("DRAWER_OK", "drawer_status")]:
            res = client.post("/api/tools/update_printer_installation",
                              json={"support_session_code": self.code,
                                    "action": action, "customer_confirmed": True},
                              headers=headers)
            self.assertEqual(res.status_code, 200)
            self.assertIn(expected_key, res.json())
        final = client.post("/api/tools/get_printer_installation_status",
                            json={"support_session_code": self.code}, headers=headers)
        body = final.json()
        self.assertEqual(body["status"], "COMPLETED")
        self.assertEqual(body["drawer_status"], "DRAWER_CONFIRMED_WORKING")

    def test_12_windows_local_resolution_is_drawer_confirmed_not_simulated(self):
        # Same flow under windows_local naming: resolution must be DRAWER_CONFIRMED,
        # distinct from print-success resolutions.
        self.service.broker.db.execute("UPDATE jobs SET mode='windows_local'")
        self.service.update(self.code, "DRAWER_KICK", True)
        result = self.service.update(self.code, "DRAWER_OK", True)
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["resolution"], "DRAWER_CONFIRMED")
        self.assertFalse(result["physical_print_verified"])


if __name__ == "__main__":
    unittest.main()
