import unittest
from starlette.testclient import TestClient
from printer_support.config import Settings
from printer_support.service import Broker
from printer_support.execution_mcp import ExecutionService
from printer_support.execution_mcp_transport import create_app

class TestRestEndpoints(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(
            database=":memory:",
            fernet_key="MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
            intake_token="test_intake_token_01234567890123456789",
            agent_token="test_agent_token_01234567890123456789",
            worker_token="test_worker_token_01234567890123456789",
            mode="simulation",
            worker_id="test_worker"
        )
        self.broker = Broker(self.settings)
        self.service = ExecutionService(self.broker, lambda: {"ready": True, "reason_code": None})
        self.service.worker_alive = True
        self.token = "test_mcp_token_012345678901234567890123456789"
        self.app = create_app(self.service, self.token)
        self.client = TestClient(self.app)
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self):
        self.broker.close()

    def test_health_check(self):
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["service"], "kiotviet-printer-executor-mcp")

    def test_rest_tools_flow_with_pin(self):
        # 1. Local console creates grant with PIN
        grant = self.service.grant_from_local_console(True)
        pin = grant["short_pin"]
        self.assertEqual(len(pin), 6)

        # 2. ElevenLabs calls REST /api/tools/start_printer_installation
        res_start = self.client.post(
            "/api/tools/start_printer_installation",
            json={"support_session_code": pin, "customer_consent": True},
            headers=self.headers
        )
        self.assertEqual(res_start.status_code, 200)
        data_start = res_start.json()
        self.assertEqual(data_start["status"], "QUEUED")

        # 3. ElevenLabs calls REST /api/tools/get_printer_installation_status
        res_status = self.client.post(
            "/api/tools/get_printer_installation_status",
            json={"support_session_code": pin},
            headers=self.headers
        )
        self.assertEqual(res_status.status_code, 200)
        self.assertEqual(res_status.json()["status"], "QUEUED")

        # 4. Update action CANCEL
        res_update = self.client.post(
            "/api/tools/update_printer_installation",
            json={"support_session_code": pin, "action": "CANCEL", "customer_confirmed": False},
            headers=self.headers
        )
        self.assertEqual(res_update.status_code, 200)
        self.assertEqual(res_update.json()["status"], "CANCELLED")

if __name__ == "__main__":
    unittest.main()
