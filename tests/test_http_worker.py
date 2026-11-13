import json
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
from cryptography.fernet import Fernet
from printer_support.config import Settings
from printer_support.service import Broker
from printer_support.server import make_server
from printer_support.client import ApiClient, ApiError
from printer_support.worker import Runner
from printer_support.simulation import SimulatedDriver
from printer_support.windows import DriverStop


class HttpWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.now = 1000
        self.settings = Settings(str(Path(self.temp.name)/"test.db"), Fernet.generate_key().decode(),
                                 "i"*40,"a"*40,"w"*40, lease_seconds=30, session_ttl_seconds=60)
        self.broker = Broker(self.settings, lambda:self.now)
        self.server = make_server(self.broker, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval":0.05}, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.intake, self.agent, self.worker = [ApiClient(self.url,getattr(self.settings,role+"_token")) for role in ["intake","agent","worker"]]
        self.runner = Runner(self.worker,self.settings.worker_id)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.broker.close()
        self.temp.cleanup()

    def rejected(self, code, fn, *args, **kwargs):
        with self.assertRaises(ApiError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code,code)

    def start(self, scenario="normal", kind="RECEIPT"):
        ref = self.intake.request("POST","/v1/sessions", {"conversation_id":"chat","ultraviewer_id":"123456789",
            "ultraviewer_password":"LAB_ONLY", "customer_consent":True,"simulation_scenario":scenario})["remote_session_ref"]
        self.job = self.agent.request("POST","/v1/jobs", {"conversation_id":"chat","remote_session_ref":ref,
            "idempotency_key":"once","printer_type":kind})
        return self.job

    def status(self):
        return self.agent.request("GET",f"/v1/jobs/{self.job['job_id']}?"+urlencode({"conversation_id":"chat"}))

    def action(self, action, **fields):
        return self.agent.request("POST",f"/v1/jobs/{self.job['job_id']}/{action}", {"conversation_id":"chat",**fields})

    def test_health_declares_unvalidated_hardware(self):
        self.assertFalse(self.agent.request("GET","/health")["hardware_automation_validated"])

    def test_agent_token_cannot_receive_credentials(self):
        self.rejected("UNAUTHORIZED",self.agent.request,"POST","/v1/worker/claim",{"worker_id":self.settings.worker_id})
        self.rejected("UNAUTHORIZED",self.agent.request,"POST","/v1/sessions",{})

    def test_worker_token_cannot_confirm_print(self):
        self.start()
        self.rejected("UNAUTHORIZED",self.worker.request,"POST",f"/v1/jobs/{self.job['job_id']}/confirm-print",{})

    def test_intake_token_cannot_start_job(self):
        self.rejected("UNAUTHORIZED",self.intake.request,"POST","/v1/jobs",{})

    def test_prepare_is_agent_only(self):
        for client in [self.intake, self.worker]:
            self.rejected('UNAUTHORIZED', client.request, 'POST', '/v1/rpa/prepare', {})

    def test_prepare_rejects_simulation_as_remote_and_clears_refs(self):
        result = self.agent.request('POST', '/v1/rpa/prepare', {
            'conversation_id': 'synthetic', 'remote_session_ref': '', 'printer_type': 'RECEIPT',
            'printer_model': 'KV804', 'connection_type': 'USB', 'platform': 'WINDOWS',
            'windows_version': 'WINDOWS_11_X64', 'customer_consent': True})
        self.assertIs(result['rpa_remote_ready'], False)
        self.assertEqual(result['rpa_request_key'], '')
        self.assertEqual(result['execution_scope'], 'simulation')

    def test_missing_or_wrong_auth_rejected(self):
        self.rejected("UNAUTHORIZED",ApiClient(self.url,"wrong").request,"POST","/v1/jobs",{})

    def test_openapi_intake_only(self):
        result = self.intake.request("GET","/openapi.json")
        self.assertEqual(result["openapi"],"3.0.3")
        self.rejected("UNAUTHORIZED",self.agent.request,"GET","/openapi.json")

    def test_missing_conversation_query_rejected(self):
        self.start()
        self.rejected("CONVERSATION_ID_REQUIRED",self.agent.request,"GET",f"/v1/jobs/{self.job['job_id']}")

    def test_normal_http_flow_requires_customer_confirmation(self):
        self.start()
        self.runner.once()
        waiting = self.status()
        self.assertEqual(waiting["status"],"WAITING_PRINT_CONFIRMATION")
        self.assertFalse(waiting["customer_confirmed"])
        result = self.action("confirm-print",printed_correctly=True)
        self.assertEqual(result["status"],"COMPLETED")
        self.assertFalse(result["physical_print_verified"])

    def test_label_flow_uses_explicit_kind(self):
        self.start(kind="LABEL")
        self.runner.once()
        self.assertEqual(self.status()["status"],"WAITING_PRINT_CONFIRMATION")

    def test_missing_app_uses_install_branch(self):
        self.start("missing_app")
        self.runner.once()
        phases = [row[0] for row in self.broker.db.execute("SELECT status FROM events")]
        self.assertIn("INSTALLING_APP",phases)
        self.assertEqual(self.status()["status"],"WAITING_PRINT_CONFIRMATION")

    def test_reconnect_usb_pauses_until_explicit_resume(self):
        self.start("reconnect_usb")
        self.runner.once()
        self.assertEqual(self.status()["customer_action"]["code"],"RECONNECT_USB")
        self.assertIsNone(self.runner.once())
        self.action("resume",action_code="RECONNECT_USB",customer_done=True)
        self.runner.once()
        self.assertEqual(self.status()["status"],"WAITING_PRINT_CONFIRMATION")

    def test_admin_required_pauses(self):
        self.start("admin_required")
        self.runner.once()
        self.assertEqual(self.status()["customer_action"]["code"],"ADMIN_APPROVAL")
        self.action("resume",action_code="ADMIN_APPROVAL",customer_done=True)
        self.runner.once()
        self.assertEqual(self.status()["status"],"WAITING_PRINT_CONFIRMATION")

    def test_unknown_device_escalates(self):
        self.start("unknown_device")
        self.runner.once()
        self.assertEqual(self.status()["reason_code"],"UNKNOWN_DEVICE")

    def test_connection_failure_escalates(self):
        self.start("connection_failure")
        self.runner.once()
        self.assertEqual(self.status()["reason_code"],"CONNECTION_FAILED")

    def test_driver_failure_escalates(self):
        self.start("driver_failure")
        self.runner.once()
        self.assertEqual(self.status()["reason_code"],"DRIVER_FAILED")

    def test_worker_disconnect_failure_retains_lease_and_stops(self):
        class BrokenClose(SimulatedDriver):
            def close(self):
                raise RuntimeError("DO_NOT_LEAK")
        self.start()
        with patch("printer_support.worker.SimulatedDriver",BrokenClose):
            with self.assertRaises(DriverStop):
                self.runner.once()
        self.assertTrue(self.runner.desktop_unsafe)
        self.assertEqual(self.status()["status"],"PRINTING")
        self.now += 31
        self.assertEqual(self.status()["reason_code"],"WORKER_LEASE_EXPIRED")
        with self.assertRaises(DriverStop):
            self.runner.once()

    def test_install_is_not_repeated_after_admin_pause(self):
        class PausedInstall(SimulatedDriver):
            def install_app(self):
                from printer_support.windows import CustomerAction
                raise CustomerAction("ADMIN_APPROVAL")
        self.start("missing_app")
        with patch("printer_support.worker.SimulatedDriver",PausedInstall):
            self.runner.once()
        self.action("resume",action_code="ADMIN_APPROVAL",customer_done=True)
        self.runner.once()
        self.assertEqual(self.status()["reason_code"],"DRIVER_FAILED")
        attempts = self.broker.db.execute("SELECT COUNT(*) FROM events WHERE status='INSTALLING_APP'").fetchone()[0]
        self.assertEqual(attempts,1)

    def test_windows_mode_missing_profile_stops_before_connect(self):
        self.start()
        self.broker.db.execute("UPDATE jobs SET mode='windows_remote'")
        self.broker.settings = replace(self.settings, mode='windows_remote', rpa_remote_enabled=True)
        with patch('printer_support.worker.RemoteDriver') as driver:
            self.runner.once()
            driver.assert_not_called()
        self.assertEqual(self.status()["reason_code"],"REMOTE_PROFILE_REQUIRED")

    def test_boolean_string_rejected_over_http(self):
        self.start()
        self.runner.once()
        self.rejected("BOOLEAN_REQUIRED",self.action,"confirm-print",printed_correctly="true")

    def test_client_rejects_remote_http_and_url_credentials(self):
        for url in ["http://example.com", "https://user:pass@example.com", "https://example.com/path"]:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    ApiClient(url,"token")
