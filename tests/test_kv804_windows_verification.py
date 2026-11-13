import json
import subprocess
import unittest
from unittest.mock import patch

from scripts.kv804_windows_verification import collect_windows_state, verify_windows_installation
from scripts.calibrate_kv804_driver_wizard_lab import (
    candidate_reason, control_record, enumerate_windows, expected_sequence_observed,
    quick_workflow_buttons,
)


class WindowsVerificationTests(unittest.TestCase):
    def state(self, drivers=None, printers=None):
        return {"driver_query_succeeded": True, "printer_query_succeeded": True,
                "drivers": drivers or [], "printers": printers or []}

    def test_app_success_with_empty_windows_inventory_is_not_verified(self):
        result = verify_windows_installation(self.state(), True)
        self.assertEqual(result["result"], "APP_SUCCESS_NOT_CONFIRMED_BY_WINDOWS")
        self.assertFalse(result["expected_driver_registered"])
        self.assertFalse(result["queue_using_expected_driver_present"])

    def test_query_error_is_unknown_not_absent(self):
        state = self.state()
        state["driver_query_succeeded"] = False
        result = verify_windows_installation(state, True)
        self.assertEqual(result["result"], "WINDOWS_INSTALLATION_UNCONFIRMED")
        self.assertIsNone(result["expected_driver_registered"])

    def test_driver_without_queue_is_not_complete(self):
        result = verify_windows_installation(self.state([{"Name": "KV804"}]), True)
        self.assertEqual(result["result"], "APP_SUCCESS_NOT_CONFIRMED_BY_WINDOWS")
        self.assertTrue(result["expected_driver_registered"])
        self.assertFalse(result["queue_using_expected_driver_present"])

    def test_queue_name_is_not_driver_binding(self):
        result = verify_windows_installation(self.state(
            [{"Name": "KV804"}], [{"Name": "KV804", "DriverName": "Microsoft Print To PDF"}]
        ), True)
        self.assertFalse(result["queue_using_expected_driver_present"])

    def test_real_binding_remains_unprinted(self):
        result = verify_windows_installation(self.state(
            [{"Name": "KV804"}], [{"DriverName": "kv804", "PortName": "USB001"}]
        ), True)
        self.assertEqual(result["result"], "WINDOWS_DRIVER_AND_QUEUE_VERIFIED_UNPRINTED")
        self.assertFalse(result["physical_print_verified"])

    def test_similar_driver_name_is_not_exact_model(self):
        result = verify_windows_installation(self.state(
            [{"Name": "KV804-other"}], [{"DriverName": "KV804-other"}]
        ), True)
        self.assertFalse(result["expected_driver_registered"])

    def test_malformed_inventory_is_unknown(self):
        state = self.state()
        state["printers"] = None
        self.assertIsNone(verify_windows_installation(state, True)["expected_driver_registered"])

    def test_process_failure_does_not_leak_stdout_or_fake_success(self):
        with patch("scripts.kv804_windows_verification.subprocess.run",
                   side_effect=subprocess.CalledProcessError(1, "powershell", output=b"secret")):
            result = collect_windows_state()
        self.assertFalse(result["driver_query_succeeded"])
        self.assertNotIn("secret", str(result))

    def test_subprocess_reads_unicode_json_and_uses_fixed_script(self):
        payload = self.state()
        payload["label"] = "Máy in"
        completed = subprocess.CompletedProcess([], 0, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        with patch("scripts.kv804_windows_verification.subprocess.run", return_value=completed) as run:
            self.assertEqual(collect_windows_state()["label"], "Máy in")
        args = run.call_args.args[0]
        self.assertIn("-NonInteractive", args)
        self.assertTrue(args[-1].endswith("collect_kv804_windows_state.ps1"))


class WizardDiagnosticTests(unittest.TestCase):
    def test_unknown_button_dialog_is_kept_for_diagnosis(self):
        self.assertEqual(candidate_reason({"class_name": "#32770", "title": "",
                                            "workflow_buttons": []}), "new_native_dialog")
        self.assertIsNone(candidate_reason({"class_name": "Chrome", "title": "Chat",
                                            "workflow_buttons": []}))

    def test_sequence_cannot_combine_unrelated_processes_or_backends(self):
        snapshots = [
            {"backend": "uia", "process": {"process_id": 1}, "workflow_buttons": ["NEXT"]},
            {"backend": "win32", "process": {"process_id": 1}, "workflow_buttons": ["INSTALL"]},
            {"backend": "uia", "process": {"process_id": 2}, "workflow_buttons": ["FINISH"]},
        ]
        self.assertFalse(expected_sequence_observed(snapshots))
        for s in snapshots:
            s["backend"] = "win32"
            s["process"]["process_id"] = 1
        self.assertTrue(expected_sequence_observed(snapshots))

    def test_window_enumeration_error_is_retained(self):
        class BrokenDesktop:
            def windows(self):
                raise PermissionError("sensitive path")
        diagnostics = {"error_count": 0, "error_samples": []}
        self.assertEqual(enumerate_windows(BrokenDesktop(), diagnostics, "win32"), [])
        self.assertEqual(diagnostics["error_count"], 1)
        self.assertEqual(diagnostics["error_samples"][0]["error_type"], "PermissionError")
        self.assertNotIn("sensitive path", str(diagnostics))
        with self.assertRaises(PermissionError):
            enumerate_windows(BrokenDesktop(), diagnostics, "win32", True)

    def test_native_button_uses_window_text_and_control_id(self):
        class Info:
            class_name = "Button"
        class Control:
            element_info = Info()
            def friendly_class_name(self): return "Button"
            def window_text(self): return "&Next >"
            def control_id(self): return 1001
            def is_enabled(self): return True
            def is_visible(self): return True
            def rectangle(self): raise ValueError()
        record = control_record(Control(), "win32")
        self.assertEqual(record["canonical_button"], "NEXT")
        self.assertEqual(record["control_id"], 1001)
        class Window:
            def descendants(self): return [Control()]
        self.assertEqual(quick_workflow_buttons(Window(), "win32"), ["NEXT"])


if __name__ == "__main__":
    unittest.main()
