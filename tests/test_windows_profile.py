import json
import hashlib
import tempfile
import unittest
from unittest.mock import Mock
from pathlib import Path
from printer_support.windows import DriverStop, RemoteDriver, contained_file, validate_profile


ROOT = Path(__file__).parents[1]


class WindowsProfileTests(unittest.TestCase):
    def fixture_profile(self, root):
        (root/"marker.png").write_bytes(b"fixture-validator-only")
        return {"enabled":True,"validated":True,"validation":{
            "test_record":"LAB_VALIDATOR_FIXTURE", "windows_version":"lab", "ultraviewer_version":"lab",
            "hardware_manager_version":"lab", "printer_model":"lab", "printer_port":"USB001",
            "print_surface":"lab sales screen",
            "printer_type":"RECEIPT","connection_type":"USB","remote_input_delivery_verified":True,
            "installer_transfer_verified":True}, "connection":{
            "remote_window_title_regex":"Remote {partner_id}","expected_window_size":[1280,800],
            "partner_id_selector":{"auto_id":"fixture-id"}, "password_selector":{"auto_id":"fixture-password"},
            "connect_selector":{"auto_id":"fixture-connect"}},
            "markers":{k:"marker.png" for k in ["app_ready","app_missing","device_bound","print_submitted"]},
            "installer":{"url":"https://example.com/fixture.exe","sha256":"a"*64},
            "actions":{k:[{"op":"wait_image","image":"marker.png"}] for k in ["probe_app","install_app","check_printer","print_test"]}}

    def test_install_requires_verified_local_file_transfer(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = self.fixture_profile(Path(tmp))
            with self.assertRaises(DriverStop):
                validate_profile(profile,tmp,"RECEIPT")

    def test_local_installer_source_must_be_absolute_windows_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = self.fixture_profile(Path(tmp))
            profile["actions"]["install_app"].insert(0,{"op":"local_uia","action":"set_verified_installer_path",
                "window_title_regex":"Fixture Ultra Transfer", "selector":{"auto_id":"fixture-file"}})
            profile["installer"] = {"local_path":"relative/setup.exe","sha256":"a"*64}
            with self.assertRaises(DriverStop):
                validate_profile(profile,tmp,"RECEIPT")
            profile["installer"]["local_path"] = r"C:\\lab\\setup.exe"
            validate_profile(profile,tmp,"RECEIPT")

    def test_exactly_one_installer_source_is_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = self.fixture_profile(Path(tmp))
            profile["actions"]["install_app"].insert(0,{"op":"local_uia","action":"set_verified_installer_path",
                "window_title_regex":"Fixture Ultra Transfer", "selector":{"auto_id":"fixture-file"}})
            profile["installer"]["local_path"] = r"C:\\lab\\setup.exe"
            with self.assertRaises(DriverStop):
                validate_profile(profile,tmp,"RECEIPT")

    def test_local_installer_is_copied_only_after_hash_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/"source.exe"
            source.write_bytes(b"verified fixture")
            driver = RemoteDriver.__new__(RemoteDriver)
            driver.profile = {"installer":{"local_path":str(source),"sha256":hashlib.sha256(source.read_bytes()).hexdigest()}}
            driver.checkpoint = lambda: None
            driver.temp_directory,driver.local_installer = None,None
            driver._prepare_installer()
            self.assertEqual(driver.local_installer.read_bytes(),source.read_bytes())
            driver.temp_directory.cleanup()

    def test_local_installer_hash_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/"source.exe"
            source.write_bytes(b"tampered fixture")
            driver = RemoteDriver.__new__(RemoteDriver)
            driver.profile = {"installer":{"local_path":str(source),"sha256":"0"*64}}
            driver.checkpoint = lambda: None
            driver.temp_directory,driver.local_installer = None,None
            with self.assertRaises(DriverStop) as caught:
                driver._prepare_installer()
            self.assertEqual(caught.exception.code,"PROFILE_NOT_VALIDATED")
            driver.temp_directory.cleanup()

    def test_profile_with_transfer_passes_structure_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = self.fixture_profile(Path(tmp))
            profile["actions"]["install_app"].insert(0,{"op":"local_uia","action":"set_verified_installer_path",
                "window_title_regex":"Fixture Ultra Transfer", "selector":{"auto_id":"fixture-file"}})
            validate_profile(profile,tmp,"RECEIPT")
            # Structural validity is not evidence of working GUI or real print.

    def test_local_uia_not_allowed_in_print_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = self.fixture_profile(Path(tmp))
            profile["actions"]["print_test"] = [{"op":"local_uia","action":"invoke",
                "window_title_regex":"Fixture Ultra Transfer","selector":{"auto_id":"fixture-file"}}]
            with self.assertRaises(DriverStop):
                validate_profile(profile,tmp,"RECEIPT")

    def test_partner_id_must_be_in_remote_window_pattern(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = self.fixture_profile(Path(tmp))
            profile["connection"]["remote_window_title_regex"] = ".*"
            with self.assertRaises(DriverStop):
                validate_profile(profile,tmp,"RECEIPT")

    def test_installer_path_is_set_in_local_uia_control(self):
        driver = RemoteDriver.__new__(RemoteDriver)
        driver.app = Mock()
        driver.local_installer = Path("C:/lab/verified.exe")
        step = {"op":"local_uia","action":"set_verified_installer_path",
                "window_title_regex":"Fixture Ultra Transfer","selector":{"auto_id":"fixture-file"}}
        driver._local_uia(step)
        driver.app.window.assert_called_once_with(title_re="Fixture Ultra Transfer")
        control = driver.app.window.return_value.child_window.return_value
        control.wrapper_object.return_value.set_edit_text.assert_called_once_with(str(driver.local_installer))

    def test_uncertain_connection_close_forces_worker_quarantine(self):
        driver = RemoteDriver.__new__(RemoteDriver)
        driver.connection_uncertain,driver.connect_invoked = True,True
        driver.window,driver.temp_directory = None,None
        with self.assertRaises(DriverStop) as caught:
            driver.close()
        self.assertEqual(caught.exception.code,"WORKER_ERROR")

    def test_unclosed_viewer_is_not_reported_as_safe(self):
        driver = RemoteDriver.__new__(RemoteDriver)
        driver.connection_uncertain,driver.connect_invoked = False,True
        driver.window,driver.temp_directory = Mock(),None
        driver.app = Mock()
        driver.profile = {"connection":{"remote_window_title_regex":"Remote {partner_id}"}}
        driver.job = {"connection":{"partner_id":"123456789"}}
        driver.app.windows.return_value = [Mock()]
        with self.assertRaises(DriverStop):
            driver.close()

    def test_default_profile_cannot_execute(self):
        profile = json.loads((ROOT/"config/windows-profile.example.json").read_text())
        with self.assertRaises(DriverStop) as caught:
            validate_profile(profile, ROOT/"config", "RECEIPT")
        self.assertEqual(caught.exception.code,"PROFILE_NOT_VALIDATED")

    def test_missing_profile_stops_before_any_windows_input(self):
        with self.assertRaises(DriverStop) as caught:
            RemoteDriver({"printer_type":"RECEIPT"},None,lambda:None)
        self.assertEqual(caught.exception.code,"PROFILE_NOT_VALIDATED")

    def test_nonexistent_profile_stops(self):
        with self.assertRaises(DriverStop):
            RemoteDriver({"printer_type":"RECEIPT"},"/not-present/profile.json",lambda:None)

    def test_path_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"assets"
            root.mkdir()
            (Path(tmp)/"outside.png").write_bytes(b"test")
            with self.assertRaises(DriverStop):
                contained_file(root,"../outside.png")

    def test_missing_asset_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(DriverStop):
                contained_file(tmp,"missing.png")

    def test_profile_schema_and_tool_candidates_are_json(self):
        for file in (ROOT/"config").glob("*.json"):
            with self.subTest(file=file.name):
                json.loads(file.read_text())

    def test_tool_candidates_do_not_include_remote_password_parameters(self):
        tools = json.loads((ROOT/"config/elevenlabs_webhook_tools.candidate.json").read_text())
        self.assertEqual(len(tools),5)
        encoded = json.dumps(tools)
        self.assertNotIn("ultraviewer_password",encoded)
        self.assertNotIn("ultraviewer_id",encoded)
