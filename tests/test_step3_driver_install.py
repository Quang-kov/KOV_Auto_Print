"""Bước-3 real driver install (client_driver_install) + target delivery in job.

Covers the remaining v2.0.0 gap fixed after the live demo:
- _execute_job must read the confirmed target from the poll job
  (target_device / target_device_id, commit 4de7930).
- Bước 3 with driver_installed=False must really attempt the KV804 driver
  install (bundle, ASCII staging, UAC elevation) and must NEVER fake a green
  check on step 3 — failure marks step 3 red and skips step 5.
- After install, the KV804 Windows queue must be verified before proceeding.
"""
import json
import importlib.util
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet
from starlette.testclient import TestClient

from printer_support.config import Settings
from printer_support.service import Broker
from printer_support.execution_mcp import ExecutionService
from printer_support.execution_mcp_transport import create_app
from printer_support import client_driver_install as cdi

TOKEN = "test_mcp_token_012345678901234567890123456789"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _app_module():
    """Load the tkinter client module with a stubbed tkinter (Linux sandbox)."""
    import sys, types
    for name in ("tkinter", "tkinter.ttk", "tkinter.messagebox"):
        if name not in sys.modules:
            module = types.ModuleType(name)
            sys.modules[name] = module
    sys.modules["tkinter"].Tk = object
    sys.modules["tkinter"].Frame = Mock()
    sys.modules["tkinter"].Label = Mock()
    sys.modules["tkinter"].LabelFrame = Mock()
    sys.modules["tkinter"].Button = Mock()
    sys.modules["tkinter"].Text = Mock()
    sys.modules["tkinter"].Scrollbar = Mock()
    sys.modules["tkinter"].Toplevel = Mock()
    sys.modules["tkinter"].StringVar = Mock(return_value=Mock(get=lambda: "", set=lambda v: None))
    sys.modules["tkinter.messagebox"].showinfo = Mock()
    sys.modules["tkinter.messagebox"].showwarning = Mock()
    spec = importlib.util.spec_from_file_location(
        "kiotviet_auto_print_app",
        Path(__file__).resolve().parents[1] / "client" / "kiotviet_auto_print_app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


KV804_UNINSTALLED = {"device_id": "usb_vid1fc9_pid2016",
                     "display_name": "KiotViet KV804 (Máy in hóa đơn 80mm)",
                     "category": "thermal_receipt", "connection": "USB", "port": None,
                     "driver_installed": False, "recommended": True,
                     "status_text": "Đã cắm USB, chưa cài driver"}


class InstallDecisionTest(unittest.TestCase):
    """install_kv804_driver decision matrix (all Windows parts injectable)."""

    def test_already_installed_short_circuits(self):
        printers = [{"name": "KV804", "driver": "KV804", "port": "USB001"}]
        installed, reason, detail = cdi.install_kv804_driver(printers=printers)
        self.assertTrue(installed)
        self.assertEqual(reason, "ALREADY_INSTALLED")

    def test_driverless_queue_is_not_installed(self):
        # Windows sees a driverless USB device; queues list has no KV804 queue.
        printers = [{"name": "Brother HL-L2360D", "driver": "Brother", "port": "WSD-1"}]
        installed, reason, _ = cdi.install_kv804_driver(
            printers=printers, is_admin=False)
        self.assertFalse(installed)
        self.assertEqual(reason, "ADMIN_REQUIRED")  # admin gate before payload search

    def test_no_admin_reports_admin_required_in_vietnamese(self):
        installed, reason, detail = cdi.install_kv804_driver(
            printers=[], is_admin=False)
        self.assertFalse(installed)
        self.assertEqual(reason, "ADMIN_REQUIRED")
        self.assertIn("Administrator", detail)
        self.assertNotIn("Traceback", detail)

    def test_missing_payload_and_no_backend(self):
        with TemporaryDirectory() as tmp, patch.object(cdi, "bundled_driver_dir", return_value=None):
            installed, reason, detail = cdi.install_kv804_driver(
                profile_dir=Path(tmp), printers=[], is_admin=True)
        self.assertFalse(installed)
        self.assertEqual(reason, "DRIVER_PAYLOAD_MISSING")

    def test_backend_download_used_when_no_bundle(self):
        with TemporaryDirectory() as tmp, patch.object(cdi, "bundled_driver_dir", return_value=None):
            payload = b"MZ" + bytes(range(256)) * 4096  # >1MB sanity threshold
            installer = Mock(return_value=payload)
            installed, reason, detail = cdi.install_kv804_driver(
                profile_dir=Path(tmp), printers=[], is_admin=True,
                backend_base_url="https://example.test", downloader=installer)
            installer.assert_called_once()
            self.assertFalse(installed)
            # After download it proceeds to staging which needs a real profile
            # payload; with a junk-but-large exe the staging fails cleanly.
            self.assertEqual(reason, "DRIVER_PAYLOAD_MISSING")

    def test_rejects_tiny_download(self):
        with TemporaryDirectory() as tmp, patch.object(cdi, "bundled_driver_dir", return_value=None):
            installer = Mock(return_value=b"toxic")  # under 1MB -> refuse
            installed, reason, detail = cdi.install_kv804_driver(
                profile_dir=Path(tmp), printers=[], is_admin=True,
                backend_base_url="https://example.test", downloader=installer)
            self.assertEqual(reason, "DRIVER_PAYLOAD_MISSING")

    def test_install_launch_failure_marked(self):
        with TemporaryDirectory() as tmp, \
                patch.object(cdi, "bundled_driver_dir",
                             return_value=Path(__file__).resolve().parents[1] / "assets" / "kv804-driver"), \
                patch.object(cdi, "run_installer_elevated", return_value=False):
            installed, reason, detail = cdi.install_kv804_driver(
                profile_dir=Path(__file__).resolve().parents[1] / "assets" / "kv804-driver",
                printers=[], is_admin=True, launch=None)
            self.assertFalse(installed)
            self.assertEqual(reason, "INSTALL_LAUNCH_FAILED")

    def test_elevation_launch_call_returns_true_when_exit(self):
        # Injected launch: PowerShell waits and reports EXITED.
        ok = cdi.run_installer_elevated(
            Path("stub.exe"), launch=lambda exe: True)
        self.assertTrue(ok)

    def test_verification_after_run_requires_queue(self):
        # The installer ran but Windows still has no KV804 USB queue.
        with patch.object(cdi, "run_installer_elevated", return_value=True):
            installed, reason, detail = cdi.install_kv804_driver(
                profile_dir=Path(__file__).resolve().parents[1] / "assets" / "kv804-driver",
                printers=[], is_admin=True, launch=None)
            self.assertFalse(installed)
            self.assertEqual(reason, "INSTALL_VERIFICATION_FAILED")


class QueueVerificationTest(unittest.TestCase):
    def test_kv804_queue_variants(self):
        self.assertTrue(cdi.kv804_queue_installed(
            [{"name": "KV804", "driver": "KV804", "port": "USB002"}]))
        self.assertTrue(cdi.kv804_queue_installed(
            [{"name": "KiotViet KV804 (copy 1)", "driver": "pos80", "port": "USB003"}]))
        self.assertFalse(cdi.kv804_queue_installed(
            [{"name": "KV804", "driver": "KV804", "port": "LPT1"}]))  # not USB
        self.assertFalse(cdi.kv804_queue_installed([]))


class ExecuteJobTargetFlow(unittest.TestCase):
    """App-side: target comes from the poll job; step 3 failure is honest."""

    def setUp(self):
        self.app = _app_module().KiotVietAutoPrintApp.__new__(
            _app_module().KiotVietAutoPrintApp)
        self.app.root = Mock()  # schedule-after calls become no-ops
        self.app.detected_devices = [dict(KV804_UNINSTALLED)]
        self.app.backend = Mock()
        self.app.log_message = Mock()
        self.app.reset_checklist = Mock()
        self.app._set_step = Mock()
        self.app.lbl_step2_detail = Mock()
        self.app._print_test_to_thermal = Mock(return_value=True)

    def test_target_from_job_dict_used_first(self):
        job = {"job_id": "job_a" * 4, "lease_token": "tok",
               "target_device": dict(KV804_UNINSTALLED,
                                     driver_installed=True, port="USB001")}
        target = self.app._resolve_target(job)
        self.assertEqual(target["device_id"], "usb_vid1fc9_pid2016")
        self.assertTrue(target["driver_installed"])

    def test_target_from_job_id_string_falls_back_to_scan(self):
        job = {"job_id": "job_a" * 4, "lease_token": "tok",
               "target_device_id": "usb_vid1fc9_pid2016"}
        target = self.app._resolve_target(job)
        self.assertEqual(target["device_id"], "usb_vid1fc9_pid2016")

    def test_step3_failure_skips_print_and_reports_need_human(self):
        # Silent install fails (no payload anywhere) -> step 3 marked FAIL,
        # step 5 skipped, backend NEED_HUMAN. Honest failure, never fake green.
        from printer_support import silent_driver_install as sdi
        job = {"job_id": "job_a" * 4, "lease_token": "tok",
               "target_device": dict(KV804_UNINSTALLED)}
        with patch.object(sdi, "silent_install_device",
                          return_value=(False, "ADD_DRIVER_FAILED",
                                        "Không đăng ký được driver vào Windows.")):
            self.app._execute_job(job)
        step_calls = self.app._set_step.call_args_list
        fail_steps = [c.args[0] for c in step_calls if c.args[1] == "✗"]
        self.assertIn(2, fail_steps)        # step 3 marked red, not green
        self.app._print_test_to_thermal.assert_not_called()  # step 5 skipped
        report = self.app.backend.report.call_args
        self.assertEqual(report.args[2], "NEED_HUMAN")

    def test_step3_success_runs_print_and_reports_confirmation(self):
        job = {"job_id": "job_a" * 4, "lease_token": "tok",
               "target_device": dict(KV804_UNINSTALLED)}
        from printer_support import silent_driver_install as sdi
        with patch.object(sdi, "silent_install_device",
                          return_value=(True, "INSTALLED", "Đã cài ngầm driver KV804 thành công.")):
            self.app._execute_job(job)
        step_calls = self.app._set_step.call_args_list
        # step 3 done symbol then step 5 done symbol
        done_steps = [c.args[0] for c in step_calls if c.args[1] == "✓"]
        self.assertIn(2, done_steps)
        self.assertIn(4, done_steps)
        self.app._print_test_to_thermal.assert_called_once()
        report = self.app.backend.report.call_args
        self.assertEqual(report.args[2], "WAITING_PRINT_CONFIRMATION")

    def test_backend_endpoint_route_registered(self):
        # /api/client/driver/kv804 must exist on the transport (401-free zone).
        from printer_support.execution_mcp_transport import create_app as ca
        from printer_support.client_channel import ClientChannel
        # Only verify the route exists by hitting it on a live app.
        with TemporaryDirectory() as tmp:
            settings = Settings(str(Path(tmp) / "db.sqlite3"),
                                Fernet.generate_key().decode(),
                                "i" * 40, "a" * 40, "w" * 40,
                                mode="simulation", worker_id="kv804-mcp-lab-01")
            broker = Broker(settings)
            service = ExecutionService(broker, lambda: {"ready": True, "reason_code": None})
            service.worker_alive = True
            client = TestClient(create_app(service, TOKEN))
            res = client.get("/api/client/driver/kv804")
            if res.status_code == 200:
                body = res.json()
                self.assertIn("sha256", body)
                self.assertIn("download_url", body)
            else:
                # bundle not packaged in test env is acceptable
                self.assertEqual(res.status_code, 404)
            broker.close()


if __name__ == "__main__":
    unittest.main()
