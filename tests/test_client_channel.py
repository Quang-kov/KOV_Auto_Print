"""Client-app channel: register, poll, claim, report end-to-end (simulation DB).

Covers the KiotViet_Auto_Print.exe v1.1.0 contract:
  POST /api/client/register  -> real 6-digit PIN bound to an execution grant
  POST /api/client/poll      -> claims an agent-created job with a lease
  POST /api/client/report    -> WAITING_PRINT_CONFIRMATION / NEED_HUMAN
  POST /api/client/heartbeat -> lease renewal
The three /api/tools/* webhook routes stay byte-compatible for ElevenLabs.
"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet
from starlette.testclient import TestClient

from printer_support.config import Settings
from printer_support.service import Broker
from printer_support.execution_mcp import ExecutionService
from printer_support.execution_mcp_transport import create_app
from printer_support.client import ApiClient
from printer_support.worker import Runner
from printer_support.server import make_server

TOKEN = "test_mcp_token_012345678901234567890123456789"


class ClientChannelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.settings = Settings(
            database=str(Path(self.tmp.name) / "db.sqlite3"),
            fernet_key=Fernet.generate_key().decode(),
            intake_token="i" * 40, agent_token="a" * 40, worker_token="w" * 40,
            mode="simulation", worker_id="kv804-mcp-lab-01")
        self.broker = Broker(self.settings)
        self.service = ExecutionService(self.broker, lambda: {"ready": True, "reason_code": None})
        self.service.worker_alive = True
        self.app = create_app(self.service, TOKEN)
        self.client = TestClient(self.app)
        self.headers = {"Authorization": f"Bearer {TOKEN}"}

    def tearDown(self):
        self.broker.close()
        self.tmp.cleanup()

    def register(self):
        res = self.client.post("/api/client/register",
                               json={"customer_consent": True, "machine": "QUAY-01"},
                               headers=self.headers)
        self.assertEqual(res.status_code, 200)
        return res.json()

    def test_01_register_returns_six_digit_pin_and_client_id(self):
        data = self.register()
        self.assertTrue(data["pin"].isdigit() and len(data["pin"]) == 6)
        self.assertTrue(data["client_id"].startswith("cli_"))
        # The PIN must resolve through the same alias table as the lab console PIN.
        self.assertEqual(self.service.status(data["pin"])["status"], "AUTHORIZED_NOT_STARTED")

    def test_02_register_requires_consent(self):
        res = self.client.post("/api/client/register", json={"customer_consent": False},
                               headers=self.headers)
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()["error"], "CUSTOMER_CONSENT_REQUIRED")

    def test_03_elevenlabs_start_with_client_pin_creates_job(self):
        data = self.register()
        res = self.client.post("/api/tools/start_printer_installation",
                               json={"support_session_code": data["pin"], "customer_consent": True},
                               headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "QUEUED")

    def test_04_lab_worker_never_claims_client_job(self):
        data = self.register()
        self.client.post("/api/tools/start_printer_installation",
                         json={"support_session_code": data["pin"], "customer_consent": True},
                         headers=self.headers)
        api = make_server(self.broker, "127.0.0.1", 0)
        api_thread = __import__("threading").Thread(target=api.serve_forever, daemon=True)
        api_thread.start()
        try:
            runner = Runner(ApiClient(f"http://127.0.0.1:{api.server_port}", "w" * 40),
                            self.settings.worker_id)
            self.assertIsNone(runner.once())  # Lab worker must skip the client job.
        finally:
            api.shutdown()
            api.server_close()
            api_thread.join(timeout=3)

    def test_05_client_poll_claims_job_and_reports_print_confirmation(self):
        data = self.register()
        self.client.post("/api/tools/start_printer_installation",
                         json={"support_session_code": data["pin"], "customer_consent": True},
                         headers=self.headers)
        poll = self.client.post("/api/client/poll",
                                json={"client_id": data["client_id"], "client_pin": data["pin"]},
                                headers=self.headers)
        self.assertEqual(poll.status_code, 200)
        job = poll.json()["job"]
        self.assertIsNotNone(job)
        self.assertEqual(job["status"], "CONNECTING")

        # Wrong PIN cannot touch the claim.
        bad = self.client.post("/api/client/report",
                               json={"client_id": data["client_id"], "client_pin": "000000",
                                     "job_id": job["job_id"], "lease_token": job["lease_token"],
                                     "status": "WAITING_PRINT_CONFIRMATION"},
                               headers=self.headers)
        self.assertEqual(bad.status_code, 403)

        # Heartbeat renews the lease.
        beat = self.client.post("/api/client/heartbeat",
                                json={"client_id": data["client_id"], "client_pin": data["pin"],
                                      "job_id": job["job_id"], "lease_token": job["lease_token"]},
                                headers=self.headers)
        self.assertEqual(beat.status_code, 200)
        self.assertTrue(beat.json()["lease_renewed"])

        # App prints a test page locally and reports success.
        report = self.client.post("/api/client/report",
                                  json={"client_id": data["client_id"], "client_pin": data["pin"],
                                        "job_id": job["job_id"], "lease_token": job["lease_token"],
                                        "status": "WAITING_PRINT_CONFIRMATION"},
                                  headers=self.headers)
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.json()["status"], "WAITING_PRINT_CONFIRMATION")

        # Customer confirms through the livechat webhook (unchanged contract).
        confirm = self.client.post("/api/tools/update_printer_installation",
                                   json={"support_session_code": data["pin"],
                                         "action": "PRINT_OK", "customer_confirmed": True},
                                   headers=self.headers)
        self.assertEqual(confirm.status_code, 200)
        self.assertEqual(confirm.json()["status"], "COMPLETED")
        self.assertEqual(confirm.json()["execution_mode"], "simulation")

    def test_06_client_reports_failure_becomes_need_human(self):
        data = self.register()
        self.client.post("/api/tools/start_printer_installation",
                         json={"support_session_code": data["pin"], "customer_consent": True},
                         headers=self.headers)
        job = self.client.post("/api/client/poll",
                               json={"client_id": data["client_id"], "client_pin": data["pin"]},
                               headers=self.headers).json()["job"]
        report = self.client.post("/api/client/report",
                                  json={"client_id": data["client_id"], "client_pin": data["pin"],
                                        "job_id": job["job_id"], "lease_token": job["lease_token"],
                                        "status": "NEED_HUMAN", "reason_code": "WORKER_ERROR"},
                                  headers=self.headers)
        self.assertEqual(report.status_code, 200)
        status = self.client.post("/api/tools/get_printer_installation_status",
                                  json={"support_session_code": data["pin"]},
                                  headers=self.headers)
        self.assertEqual(status.json()["status"], "NEED_HUMAN")

    def test_07_invalid_registration_is_rejected(self):
        res = self.client.post("/api/client/poll",
                               json={"client_id": "cli_missing", "client_pin": "123456"},
                               headers=self.headers)
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()["error"], "CLIENT_REGISTRATION_INVALID")

    def test_08_replayed_poll_after_terminal_job_has_no_job(self):
        data = self.register()
        self.client.post("/api/tools/start_printer_installation",
                         json={"support_session_code": data["pin"], "customer_consent": True},
                         headers=self.headers)
        poll = self.client.post("/api/client/poll",
                                json={"client_id": data["client_id"], "client_pin": data["pin"]},
                                headers=self.headers)
        job = poll.json()["job"]
        self.client.post("/api/client/report",
                         json={"client_id": data["client_id"], "client_pin": data["pin"],
                               "job_id": job["job_id"], "lease_token": job["lease_token"],
                               "status": "WAITING_PRINT_CONFIRMATION"},
                         headers=self.headers)
        second = self.client.post("/api/client/poll",
                                  json={"client_id": data["client_id"], "client_pin": data["pin"]},
                                  headers=self.headers)
        self.assertIsNone(second.json()["job"])
        self.assertEqual(second.json()["session"]["status"], "WAITING_PRINT_CONFIRMATION")

    def test_09_webhook_tools_contract_unchanged(self):
        # Same request/response shape GPT already operates on ElevenLabs.
        data = self.register()
        for path, body in [
            ("/api/tools/start_printer_installation",
             {"support_session_code": data["pin"], "customer_consent": True}),
            ("/api/tools/get_printer_installation_status",
             {"support_session_code": data["pin"]}),
        ]:
            res = self.client.post(path, json=body, headers=self.headers)
            self.assertEqual(res.status_code, 200)
            self.assertIn("status", res.json())


if __name__ == "__main__":
    unittest.main()
