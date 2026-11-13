import os
import unittest
from unittest.mock import patch

from scripts.calibrate_kv804_driver_wizard_lab import (
    LAB_CONFIRMATION,
    WORKFLOW_ORDER,
    canonical_button_name,
    expected_sequence_observed,
    observed_workflow_buttons,
    redact_path,
    sanitize_text,
)


class Kv804DriverWizardCalibrationTests(unittest.TestCase):
    def test_confirmation_and_workflow_are_pinned(self):
        self.assertEqual(LAB_CONFIRMATION, "CALIBRATE-KV804-DRIVER-WIZARD-LAB")
        self.assertEqual(WORKFLOW_ORDER, ("NEXT", "INSTALL", "FINISH"))

    def test_button_names_are_normalized_without_guessing_partial_words(self):
        self.assertEqual(canonical_button_name("&Next >"), "NEXT")
        self.assertEqual(canonical_button_name("Install"), "INSTALL")
        self.assertEqual(canonical_button_name("Finish"), "FINISH")
        self.assertEqual(canonical_button_name("Tiếp theo"), "NEXT")
        self.assertEqual(canonical_button_name("Cài đặt"), "INSTALL")
        self.assertIsNone(canonical_button_name("Install later"))

    def test_sequence_requires_next_install_finish_in_order(self):
        valid = [
            {"workflow_buttons": ["BACK", "NEXT"]},
            {"workflow_buttons": ["BACK", "INSTALL"]},
            {"workflow_buttons": ["FINISH"]},
        ]
        self.assertTrue(expected_sequence_observed(valid))
        self.assertEqual(observed_workflow_buttons(valid), ["NEXT", "INSTALL", "FINISH"])
        self.assertFalse(expected_sequence_observed(list(reversed(valid))))

    def test_sensitive_user_path_and_email_are_redacted(self):
        with patch.dict(os.environ, {"USERPROFILE": r"C:\Users\Lab User"}, clear=False):
            self.assertEqual(
                redact_path(r"C:\Users\Lab User\AppData\Local\Temp\driver.exe"),
                r"%USERPROFILE%\AppData\Local\Temp\driver.exe",
            )
            text = sanitize_text(r"C:\Users\Lab User\driver.exe user@example.com")
            self.assertNotIn("Lab User", text)
            self.assertNotIn("user@example.com", text)
            self.assertIn("<redacted-email>", text)

    def test_calibration_source_has_no_wizard_action_methods(self):
        from pathlib import Path
        source = Path(__file__).parents[1].joinpath(
            "scripts", "calibrate_kv804_driver_wizard_lab.py"
        ).read_text(encoding="utf-8")
        for forbidden in ("click_input(", "invoke(", "type_keys(", "set_edit_text("):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
