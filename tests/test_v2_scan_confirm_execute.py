"""v2.0.0 spec tests: hardware scan, READY_TO_START, target_device_id lock,
ESC/POS payload bytes, ASCII driver staging (V2_SPEC_SCAN_CONFIRM_EXECUTE.md)."""
import json
import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography.fernet import Fernet
from starlette.testclient import TestClient

from printer_support.config import Settings
from printer_support.service import Broker
from printer_support.execution_mcp import ExecutionService
from printer_support.execution_mcp_transport import create_app

TOKEN = "test_mcp_token_012345678901234567890123456789"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _scanner_module():
    spec = importlib.util.spec_from_file_location(
        'hardware_scanner', Path(__file__).resolve().parents[1] /
        'printer_support/hardware_scanner.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _receipt_fix_module():
    spec = importlib.util.spec_from_file_location(
        'receipt_fix', Path(__file__).resolve().parents[1] /
        'printer_support/receipt_fix.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _staging_module():
    spec = importlib.util.spec_from_file_location(
        'ascii_staging', Path(__file__).resolve().parents[1] /
        'printer_support/ascii_staging.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Harness(unittest.TestCase):
    """Backend harness with the client channel; scan injected per-test."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        settings = Settings(str(Path(self.tmp.name) / "db.sqlite3"),
                            Fernet.generate_key().decode(),
                            "i" * 40, "a" * 40, "w" * 40,
                            mode="simulation", worker_id="kv804-mcp-lab-01")
        self.broker = Broker(settings)
        self.service = ExecutionService(self.broker,
                                        lambda: {"ready": True, "reason_code": None})
        self.service.worker_alive = True
        self.client = TestClient(create_app(self.service, TOKEN))

    def tearDown(self):
        self.broker.close()
        self.tmp.cleanup()

    def register_with(self, devices):
        res = self.client.post("/api/client/register", headers=HEADERS,
                               json={"customer_consent": True,
                                     "detected_devices": devices})
        self.assertEqual(res.status_code, 200)
        return res.json()


KV804 = {"device_id": "usb_vid1fc9_pid2016",
         "display_name": "KiotViet KV804",
         "category": "thermal_receipt", "connection": "USB", "port": None,
         "driver_installed": False, "recommended": True,
         "status_text": "Đã cắm USB, chưa cài driver"}
BROTHER = {"device_id": "win_brother_hl_l2360d",
           "display_name": "Brother HL-L2360D series Printer",
           "category": "office_a4", "connection": "WSD", "port": "WSD-1234",
           "driver_installed": True, "recommended": False,
           "status_text": "Máy in văn phòng A4"}
PDF_QUEUE = {"device_id": "win_microsoft_print_to_pdf",
             "display_name": "Microsoft Print to PDF",
             "category": "virtual", "connection": "OTHER", "port": "PORTPROMPT:",
             "driver_installed": True, "recommended": False,
             "status_text": "Máy in ảo"}


class ScannerClassificationTest(unittest.TestCase):
    def setUp(self):
        self.scanner = _scanner_module()

    def test_office_brands_are_office_a4(self):
        for name, driver in [("Brother HL-L2360D series Printer", ""),
                             ("Canon LBP2900", ""), ("HP LaserJet 1020", "")]:
            self.assertEqual(self.scanner.classify_queue(name, driver), "office_a4")

    def test_virtual_queues_never_receipt(self):
        for name in ["Microsoft Print to PDF", "Microsoft XPS Document Writer",
                     "Fax", "OneNote for Windows 10"]:
            self.assertEqual(self.scanner.classify_queue(name), "virtual")

    def test_thermal_and_label(self):
        self.assertEqual(self.scanner.classify_queue("KiotViet KV804"), "thermal_receipt")
        self.assertEqual(self.scanner.classify_queue("XP-80C", "POS-80C"), "thermal_receipt")
        self.assertEqual(self.scanner.classify_queue("Xprinter XP-365B"), "label_barcode")
        self.assertEqual(self.scanner.classify_queue("Godex G500"), "label_barcode")

    def test_office_brand_with_label_hint_is_label(self):
        self.assertEqual(self.scanner.classify_queue("Brother QL-800 Label"), "label_barcode")

    def test_kv804_usb_id_stable(self):
        self.assertEqual(self.scanner.usb_device_id("1FC9", "2016"), "usb_vid1fc9_pid2016")

    def test_device_id_ascii_safe(self):
        ident = self.scanner.build_device_id("win", "Brother HL-L2360D")
        self.assertTrue(ident.isascii())

    def test_recommendation_never_office_or_virtual(self):
        devices = [dict(BROTHER), dict(PDF_QUEUE)]
        self.assertIsNone(self.scanner.pick_recommended(devices))

    def test_recommendation_prefers_driverless_usb_thermal(self):
        devices = [dict(BROTHER),
                   {"device_id": "usb_vid1fc9_pid2016", "display_name": "KiotViet KV804",
                    "category": "thermal_receipt", "connection": "USB", "port": None,
                    "driver_installed": False, "recommended": False, "status_text": ""}]
        self.assertEqual(self.scanner.pick_recommended(devices), "usb_vid1fc9_pid2016")


class ReadyToStartScanTest(Harness):
    def test_status_before_start_returns_ready_to_start_with_devices(self):
        data = self.register_with([dict(BROTHER), dict(KV804)])
        res = self.client.post("/api/tools/get_printer_installation_status",
                               headers=HEADERS,
                               json={"support_session_code": data["pin"]})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["status"], "READY_TO_START")
        self.assertEqual(len(body["detected_devices"]), 2)
        self.assertEqual(body["recommended_device_id"], "usb_vid1fc9_pid2016")
        self.assertIn("KV804", body["recommended_plan"])

    def test_no_thermal_scan_reports_plan_without_devices(self):
        data = self.register_with([dict(BROTHER), dict(PDF_QUEUE)])
        res = self.client.post("/api/tools/get_printer_installation_status",
                               headers=HEADERS,
                               json={"support_session_code": data["pin"]})
        body = res.json()
        self.assertEqual(body["status"], "AUTHORIZED_NOT_STARTED")
        self.assertIsNone(body["recommended_device_id"])
        self.assertIn("Không tìm thấy máy in hóa đơn", body["recommended_plan"])

    def test_no_scan_at_all_keeps_legacy_status(self):
        data = self.register_with(None)
        res = self.client.post("/api/tools/get_printer_installation_status",
                               headers=HEADERS,
                               json={"support_session_code": data["pin"]})
        body = res.json()
        self.assertEqual(body["status"], "AUTHORIZED_NOT_STARTED")
        self.assertEqual(body["detected_devices"], [])

    def test_poll_session_carries_scan_view(self):
        data = self.register_with([dict(KV804)])
        res = self.client.post("/api/client/poll", headers=HEADERS,
                               json={"client_id": data["client_id"],
                                     "client_pin": data["pin"]})
        scan = res.json()["session"]["scan"]
        self.assertEqual(scan["status"], "READY_TO_START")
        self.assertEqual(scan["recommended_device_id"], "usb_vid1fc9_pid2016")

    def test_malformed_scan_rejected(self):
        res = self.client.post("/api/client/register", headers=HEADERS,
                               json={"customer_consent": True,
                                     "detected_devices": "not-a-list"})
        self.assertEqual(res.status_code, 400)
        res = self.client.post("/api/client/register", headers=HEADERS,
                               json={"customer_consent": True,
                                     "detected_devices": [{"nope": 1}]})
        self.assertEqual(res.status_code, 400)


class TargetDeviceLockTest(Harness):
    def _start(self, pin, target=None):
        body = {"support_session_code": pin, "customer_consent": True}
        if target is not None:
            body["target_device_id"] = target
        return self.client.post("/api/tools/start_printer_installation",
                                headers=HEADERS, json=body)

    def test_explicit_thermal_target_accepted(self):
        data = self.register_with([dict(BROTHER), dict(KV804)])
        res = self._start(data["pin"], "usb_vid1fc9_pid2016")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "QUEUED")

    def test_office_a4_target_hard_locked(self):
        data = self.register_with([dict(BROTHER), dict(KV804)])
        res = self._start(data["pin"], "win_brother_hl_l2360d")
        # Webhook contract: validation problems surface as status=ERROR +
        # reason_code in a 200 body (agent-readable), never a raw HTTP error.
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "ERROR")
        self.assertEqual(res.json()["reason_code"], "OFFICE_PRINTER_NOT_SUPPORTED")
        self.assertEqual(self.broker.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)

    def test_virtual_target_hard_locked(self):
        data = self.register_with([dict(PDF_QUEUE), dict(KV804)])
        res = self._start(data["pin"], "win_microsoft_print_to_pdf")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "ERROR")
        self.assertEqual(res.json()["reason_code"], "OFFICE_PRINTER_NOT_SUPPORTED")

    def test_unknown_target_rejected(self):
        data = self.register_with([dict(KV804)])
        res = self._start(data["pin"], "usb_vidffff_pidffff")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "ERROR")
        self.assertEqual(res.json()["reason_code"], "TARGET_DEVICE_NOT_FOUND")

    def test_no_thermal_in_scan_returns_need_human_code(self):
        data = self.register_with([dict(BROTHER), dict(PDF_QUEUE)])
        res = self._start(data["pin"])
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "ERROR")
        self.assertEqual(res.json()["reason_code"], "NO_THERMAL_PRINTER_FOUND")
        self.assertEqual(self.broker.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)

    def test_auto_pick_avoids_office_even_when_listed_first(self):
        # Brother first in scan: auto-selection must still choose KV804.
        data = self.register_with([dict(BROTHER), dict(KV804)])
        res = self._start(data["pin"])
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "QUEUED")
        target = self.broker.db.execute(
            "SELECT device_id FROM job_targets").fetchone()
        self.assertIsNotNone(target)
        self.assertEqual(target[0], "usb_vid1fc9_pid2016")

    def test_no_scan_at_all_allows_legacy_start(self):
        data = self.register_with(None)
        res = self._start(data["pin"])
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "QUEUED")

    def test_oversized_target_rejected(self):
        data = self.register_with([dict(KV804)])
        res = self._start(data["pin"], "x" * 81)
        self.assertEqual(res.status_code, 400)


class EscPosPayloadTest(unittest.TestCase):
    def setUp(self):
        self.rf = _receipt_fix_module()

    def _builder(self):
        return self.rf.build_test_print_payload

    def test_payload_is_pure_bytes(self):
        builder = self._builder()
        payload = builder("123456", "2026-12-21 12:00:00")
        self.assertIsInstance(payload, (bytes, bytearray))

    def test_payload_structure_80mm_kiotviet(self):
        builder = self._builder()
        payload = builder("123456", "2026-12-21 12:00:00")
        self.assertTrue(payload.startswith(b"\x1b\x40"))       # init
        self.assertTrue(payload.endswith(b"\x1d\x56\x00"))     # full cut
        self.assertIn(b"KIOTVIET AUTO PRINT", payload)
        self.assertIn(b"Ma PIN ket noi: 123456", payload)

    def test_vietnamese_pin_never_raises_concat_error(self):
        builder = self._builder()
        # The v1.1.0 bug: non-ascii text mixed into the byte stream.
        payload = builder("Dự án", "2026")
        self.assertIsInstance(payload, (bytes, bytearray))
        self.assertNotIn("Dự".encode("utf-8"), payload)  # ascii-ignored

    def test_send_raw_print_requires_bytes(self):
        # Non-bytes payload is refused before any printer API call regardless
        # of platform or WIN32 availability (str/None/int are not ESC/POS).
        self.assertFalse(self.rf.send_raw_print("KV804", "KHÔNG PHẢI BYTES"))
        self.assertFalse(self.rf.send_raw_print("KV804", None))
        self.assertFalse(self.rf.send_raw_print("KV804", 12345))


class AsciiStagingTest(unittest.TestCase):
    def setUp(self):
        self.staging = _staging_module()

    def _make_viet_payload(self, root):
        exe_dir = root / "Dự án _RPA" / "driver"
        exe_dir.mkdir(parents=True)
        exe = exe_dir / "POS Printer Driver V8.204.exe"
        exe.write_bytes(b"MZ" + bytes(range(256)) * 4)
        profile = {"exe_name": exe.name,
                   "exe_sha256": hashlib.sha256(exe.read_bytes()).hexdigest(),
                   "payload_files": []}
        for rel in ["Windows x64/KV804.GPD", "Windows x64/KV804.dll"]:
            target = exe_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(rel.encode() * 30)
            profile["payload_files"].append(
                {"relative_path": rel,
                 "sha256_allowed": [hashlib.sha256(target.read_bytes()).hexdigest()]})
        return exe, profile

    def test_vietnamese_path_needs_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe, _ = self._make_viet_payload(Path(tmp))
            self.assertTrue(self.staging.needs_ascii_staging(exe))

    def test_staged_copy_byte_identical_and_ascii(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe, profile = self._make_viet_payload(Path(tmp))
            staged = self.staging.stage_driver_payload(exe, profile, temp_dir=tmp)
            str(staged).encode("ascii")  # raises if not pure ASCII
            self.assertEqual(staged.read_bytes(), exe.read_bytes())
            for item in profile["payload_files"]:
                source = exe.parent / item["relative_path"]
                copy = staged.parent / item["relative_path"]
                self.assertEqual(source.read_bytes(), copy.read_bytes())

    def test_staging_uses_kov_driver_install_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe, profile = self._make_viet_payload(Path(tmp))
            staged = self.staging.stage_driver_payload(exe, profile, temp_dir=tmp)
            self.assertIn(self.staging.ASCII_ROOT_NAME, str(staged))

    def test_missing_payload_aborts_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe, profile = self._make_viet_payload(Path(tmp))
            profile["payload_files"].append(
                {"relative_path": "Windows x64/GHOST.DLL", "sha256_allowed": ["x"]})
            with self.assertRaises(OSError):
                self.staging.stage_driver_payload(exe, profile, temp_dir=tmp)


class BackwardCompatibilityTest(Harness):
    def test_three_tools_unchanged_discovery(self):
        # The webhook contract GPT operates: same paths, same required fields.
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["tool_count"], 3)

    def test_start_without_target_still_matches_old_shape(self):
        data = self.register_with([dict(KV804)])
        res = self.client.post("/api/tools/start_printer_installation",
                               headers=HEADERS,
                               json={"support_session_code": data["pin"],
                                     "customer_consent": True})
        self.assertEqual(res.status_code, 200)
        self.assertIn("status", res.json())
        self.assertIn("job_id", res.json())


if __name__ == "__main__":
    unittest.main()
