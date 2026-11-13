import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]


class WindowsLabScriptTests(unittest.TestCase):
    def setUp(self):
        self.script = (ROOT/"scripts/windows_installer_lab.ps1").read_text(encoding="utf-8")
        self.kv804_script = (ROOT/"scripts/run_kv804_driver_lab.ps1").read_text(encoding="utf-8")

    def test_registry_entries_do_not_assume_display_name_exists(self):
        self.assertNotIn("$_.DisplayName", self.script)
        self.assertIn('Get-OptionalPropertyValue -InputObject $entry -Name "DisplayName"', self.script)
        self.assertIn('$InputObject.PSObject.Properties[$Name]', self.script)

    def test_interactive_install_still_requires_explicit_switch_and_phrase(self):
        self.assertIn("[switch]$RunInteractiveInstaller", self.script)
        self.assertIn('if ($RunInteractiveInstaller)', self.script)
        self.assertIn('RUN-KIOTVIET-LAB', self.script)

    def test_reviewed_installer_hash_is_pinned(self):
        self.assertIn("7700a317c81d740c1f662fe75044259efb57e5bad120b3e502173e0e0d99e102", self.script)

    def test_kv804_wrapper_resolves_project_from_its_own_location(self):
        self.assertIn("Split-Path -Parent $PSScriptRoot", self.kv804_script)
        self.assertIn('requirements-windows.txt', self.kv804_script)
        self.assertIn('.venv\\Scripts\\python.exe', self.kv804_script)

    def test_kv804_wrapper_keeps_scan_and_install_separate(self):
        self.assertIn('[ValidateSet("SCAN", "INSTALL", "CALIBRATE", "DIAGNOSE")]', self.kv804_script)
        self.assertIn('if ($Action -eq "SCAN")', self.kv804_script)
        self.assertIn('INSTALL-KV804-DRIVER-LAB', self.kv804_script)
        self.assertIn('Chạy -Action SCAN trước', self.kv804_script)
        self.assertIn('CALIBRATE-KV804-DRIVER-WIZARD-LAB', self.kv804_script)
        self.assertEqual(self.kv804_script.count("scripts.calibrate_kv804_driver_wizard_lab"), 1)

    def test_kv804_wrapper_does_not_control_uac_or_retry(self):
        self.assertNotIn("Start-Process", self.kv804_script)
        self.assertNotIn("Stop-Process", self.kv804_script)
        self.assertEqual(self.kv804_script.count("scripts.install_kv804_driver_lab"), 1)
