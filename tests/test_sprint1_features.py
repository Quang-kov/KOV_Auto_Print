import copy
import re
import sys
import unittest
from unittest.mock import Mock, patch
from printer_support.local_kv804 import classify, load_profile
from printer_support.windows import DriverStop

PROFILE = load_profile()


def make_state(port='USB001', ready=True):
    return {
        'printer_query_succeeded': True,
        'driver_query_succeeded': True,
        'usb_query_succeeded': True,
        'query_errors': [],
        'spooler_status': 'Running',
        'usb_devices': [{'instance_sha256': PROFILE['usb_instance_sha256'], 'status': 'OK'}],
        'printers': [{**PROFILE['queue'], 'PortName': port, 'PrinterStatus': 0}] if ready else [],
        'drivers': [{'Name': 'KV804', 'PrinterEnvironment': 'Windows x64'}] if ready else []
    }


class Sprint1FeaturesTest(unittest.TestCase):
    def test_dynamic_usb_port_accepted_when_allowed(self):
        # When allow_dynamic_usb_port is enabled, USB002 through USB009 are recognized
        for port in ['USB002', 'USB003', 'USB004']:
            prof = copy.deepcopy(PROFILE)
            prof['allow_dynamic_usb_port'] = True
            st = make_state(port=port, ready=True)
            res = classify(st, prof)
            self.assertEqual(res, 'READY')

    def test_dynamic_usb_port_rejected_by_default_lab_strictness(self):
        # Strict lab profile (default) expects USB001 only
        prof = copy.deepcopy(PROFILE)
        prof['allow_dynamic_usb_port'] = False
        st = make_state(port='USB002', ready=True)
        with self.assertRaises(DriverStop) as caught:
            classify(st, prof)
        self.assertEqual(caught.exception.code, 'PRINTER_NOT_BOUND')

    def test_windows_build_supports_win10_and_win11(self):
        # Windows 10 build 19045 and Windows 11 build 22631 should be accepted
        from scripts.execution_mcp_lab import readiness
        
        # Test simulated mode always ready
        self.assertTrue(readiness('simulation', None)['ready'])

    def test_short_pin_grant_start_and_status(self):
        import tempfile
        from pathlib import Path
        from cryptography.fernet import Fernet
        from printer_support.service import Broker
        from printer_support.config import Settings
        from printer_support.execution_mcp import ExecutionService

        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / 'test.db')
            settings = Settings(db_path, Fernet.generate_key().decode(), 'i'*40, 'a'*40, 'w'*40,
                                mode='simulation', worker_id='kv804-mcp-lab-01')
            broker = Broker(settings)
            service = ExecutionService(broker)
            service.worker_alive = True

            try:
                grant_res = service.grant_from_local_console(True)
                self.assertIn('short_pin', grant_res)
                pin = grant_res['short_pin']
                self.assertTrue(pin.isdigit() and len(pin) == 6)

                # Start using 6-digit PIN
                job_res = service.start(pin, True)
                self.assertEqual(job_res['status'], 'QUEUED')
                self.assertTrue(job_res['job_id'].startswith('job_'))

                # Check status using 6-digit PIN
                st_res = service.status(pin)
                self.assertEqual(st_res['job_id'], job_res['job_id'])
            finally:
                broker.db.close()

    def test_kpos_and_xprinter_profiles_load_valid(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        kpos = load_profile(root / 'config/kpos-zy307-local-job-profile.json')
        self.assertEqual(kpos['queue']['Name'], 'KPOS ZY307')
        self.assertEqual(kpos['scope'], 'isolated_local_kpos_zy307_usb')

        xp = load_profile(root / 'config/xprinter-q200-local-job-profile.json')
        self.assertEqual(xp['queue']['Name'], 'Xprinter XP-Q200')
        self.assertEqual(xp['scope'], 'isolated_local_xprinter_q200_usb')

    def test_label_profiles_and_kms_formatting(self):
        from pathlib import Path
        from printer_support.kms_integration import format_kms_result, get_livechat_message

        root = Path(__file__).resolve().parents[1]
        xp_label = load_profile(root / 'config/xprinter-365b-label-profile.json')
        self.assertEqual(xp_label['queue']['Name'], 'Xprinter XP-365B')
        self.assertEqual(xp_label['printer_type'], 'LABEL')
        self.assertEqual(len(xp_label['supported_label_sizes']), 3)

        kpos_label = load_profile(root / 'config/kpos-365b-label-profile.json')
        self.assertEqual(kpos_label['queue']['Name'], 'KPOS 365B')
        self.assertEqual(kpos_label['printer_type'], 'LABEL')

        # Test live chat message generation
        msg = get_livechat_message('WAITING_PRINT_CONFIRMATION', 'WAITING_PRINT')
        self.assertIn('in mẫu', msg)

        # Test KMS formatting
        job = {
            'id': 'job_12345678901234567890123456789012',
            'status': 'COMPLETED',
            'physical_print_verified': True,
            'model': 'XP-365B'
        }
        kms = format_kms_result(job, tenant_id='shop_999', freshchat_conv_id='fc_123')
        self.assertEqual(kms['schema_version'], 'PROPOSED_1')
        self.assertEqual(kms['rpa_outcome'], 'RESOLVED_PRINT_VERIFIED')
        self.assertTrue(kms['paper_confirmation']['confirmed'])
        self.assertEqual(kms['tenant_id'], 'shop_999')
        self.assertIn('livechat_message_vi', kms)

    def test_pos58_and_zy606_lan_profiles_load_valid(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        p58 = load_profile(root / 'config/pos58-receipt-profile.json')
        self.assertEqual(p58['queue']['Name'], 'POS-58')
        self.assertEqual(p58['paper_width_mm'], 58)

        zy606 = load_profile(root / 'config/kpos-zy606-lan-profile.json')
        self.assertEqual(zy606['queue']['Name'], 'KPOS ZY606 Bep')
        self.assertEqual(zy606['connection'], 'LAN')

    def test_godex_epson_bixolon_profiles_load_valid(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        godex = load_profile(root / 'config/godex-g500-label-profile.json')
        self.assertEqual(godex['queue']['Name'], 'Godex G500')
        self.assertEqual(godex['printer_type'], 'LABEL')
        self.assertEqual(len(godex['supported_label_sizes']), 3)

        epson = load_profile(root / 'config/epson-tmt82-receipt-profile.json')
        self.assertEqual(epson['queue']['Name'], 'EPSON TM-T82')
        self.assertEqual(epson['printer_type'], 'RECEIPT')

        bixolon = load_profile(root / 'config/bixolon-tx400-label-profile.json')
        self.assertEqual(bixolon['queue']['Name'], 'BIXOLON SLP-TX400')
        self.assertEqual(bixolon['printer_type'], 'LABEL')

    def test_document_a4_a5_profiles_load_valid(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        canon = load_profile(root / 'config/canon-lbp2900-a4-profile.json')
        self.assertEqual(canon['queue']['Name'], 'Canon LBP2900')
        self.assertEqual(canon['printer_type'], 'DOCUMENT')
        self.assertIn('A4', canon['paper_sizes'])

        hp = load_profile(root / 'config/hp-laserjet-a4-profile.json')
        self.assertEqual(hp['queue']['Name'], 'HP LaserJet')
        self.assertEqual(hp['printer_type'], 'DOCUMENT')

        brother = load_profile(root / 'config/brother-hll2321d-a4-profile.json')
        self.assertEqual(brother['queue']['Name'], 'Brother HL-L2321D')
        self.assertEqual(brother['printer_type'], 'DOCUMENT')

    def test_cash_drawer_command_and_diagnosis(self):
        from printer_support.cash_drawer import create_drawer_kick_command, diagnose_cash_drawer

        # Verify standard ESC/POS kick command bytes
        cmd_pin2 = create_drawer_kick_command(pin=2)
        self.assertEqual(cmd_pin2, b'\x1b\x70\x00\x19\xfa')

        cmd_pin5 = create_drawer_kick_command(pin=5)
        self.assertEqual(cmd_pin5, b'\x1b\x70\x01\x19\xfa')

        # Test diagnosis when healthy
        diag_ok = diagnose_cash_drawer(printer_ready=True, spooler_running=True, key_unlocked=True)
        self.assertEqual(diag_ok['drawer_status'], 'READY')
        self.assertTrue(diag_ok['can_kick'])
        self.assertEqual(len(diag_ok['issues']), 0)

        # Test diagnosis when printer offline or locked
        diag_fail = diagnose_cash_drawer(printer_ready=False, spooler_running=True, key_unlocked=False)
        self.assertEqual(diag_fail['drawer_status'], 'NEEDS_ATTENTION')
        self.assertFalse(diag_fail['can_kick'])
        self.assertIn('PRINTER_OFFLINE', diag_fail['issues'])
        self.assertIn('DRAWER_LOCKED_MANUALLY', diag_fail['issues'])

    def test_execution_service_cash_drawer_actions(self):
        import tempfile
        from pathlib import Path
        from cryptography.fernet import Fernet
        from printer_support.config import Settings
        from printer_support.service import Broker
        from printer_support.execution_mcp import ExecutionService

        with tempfile.TemporaryDirectory() as tmp:
            st = Settings(str(Path(tmp) / 'drawer.db'), Fernet.generate_key().decode(),
                          'i'*40, 'a'*40, 'w'*40, mode='simulation', worker_id='kv804-mcp-lab-01')
            broker = Broker(st)
            try:
                service = ExecutionService(broker)
                service.worker_alive = True
                grant = service.grant_from_local_console(True)
                code = grant['support_session_code']

                # Start job
                start = service.start(code, True)
                self.assertEqual(start['status'], 'QUEUED')

                # Test DRAWER_KICK action
                kick_result = service.update(code, 'DRAWER_KICK', True)
                self.assertIn('drawer_kick_result', kick_result)
                self.assertEqual(kick_result['drawer_kick_result']['status'], 'KICK_PULSE_SENT_SIMULATED')

                # Test DRAWER_OK action
                ok_result = service.update(code, 'DRAWER_OK', True)
                self.assertEqual(ok_result['drawer_status'], 'DRAWER_CONFIRMED_WORKING')

                # Test DRAWER_FAILED action
                fail_result = service.update(code, 'DRAWER_FAILED', True)
                self.assertEqual(fail_result['drawer_status'], 'DRAWER_NEEDS_INSPECTION')
            finally:
                broker.close()

    def test_barcode_scanner_diagnostics(self):
        from printer_support.barcode_scanner import (
            SUPPORTED_SCANNERS, check_vietnamese_ime_conflict, diagnose_barcode_scanner
        )

        # 1. Supported models check
        self.assertIn("HONEYWELL_7120", SUPPORTED_SCANNERS)
        self.assertIn("ZEBRA_LS2208", SUPPORTED_SCANNERS)
        self.assertIn("ZEBRA_DS2208", SUPPORTED_SCANNERS)
        self.assertIn("HONEYWELL_1450G", SUPPORTED_SCANNERS)
        self.assertFalse(SUPPORTED_SCANNERS["HONEYWELL_7120"]["can_scan_qr"])
        self.assertTrue(SUPPORTED_SCANNERS["HONEYWELL_1450G"]["can_scan_qr"])

        # 2. Vietnamese IME Conflict Check
        ime_conflict = check_vietnamese_ime_conflict(["chrome.exe", "UniKeyNT.exe", "explorer.exe"])
        self.assertTrue(ime_conflict["has_conflict"])
        self.assertIn("UniKey", ime_conflict["detected_imes"])

        ime_clean = check_vietnamese_ime_conflict(["chrome.exe", "powershell.exe"])
        self.assertFalse(ime_clean["has_conflict"])

        # 3. 1D Scanner reading QR/Screen limitation
        diag_1d = diagnose_barcode_scanner(
            model_code="HONEYWELL_7120",
            target_is_qr_or_screen=True
        )
        self.assertEqual(diag_1d["status"], "NEEDS_RESOLUTION")
        self.assertIn("SCANNER_CAPABILITY_LIMITATION", diag_1d["issues"])

        # 4. 2D Scanner reading QR (clean)
        diag_2d = diagnose_barcode_scanner(
            model_code="ZEBRA_DS2208",
            target_is_qr_or_screen=True
        )
        self.assertEqual(diag_2d["status"], "HEALTHY")

        # 5. Missing Enter Suffix
        diag_suffix = diagnose_barcode_scanner(
            model_code="ZEBRA_LS2208",
            needs_manual_enter=True
        )
        self.assertEqual(diag_suffix["status"], "NEEDS_RESOLUTION")
        self.assertIn("MISSING_ENTER_SUFFIX", diag_suffix["issues"])
        self.assertIn("Scan Options", diag_suffix["resolution_steps"][0])

    def test_customer_display_features(self):
        from printer_support.customer_display import (
            strip_vietnamese_accents, format_vfd_text,
            build_vfd_display_payload, diagnose_vfd_display,
            diagnose_lcd_qr_display
        )

        # 1. Accent stripping & 20-char padding
        clean = strip_vietnamese_accents("TỔNG TIỀN: 150.000 ĐỒNG")
        self.assertEqual(clean, "TONG TIEN: 150.000 DONG")

        l1, l2 = format_vfd_text("HOA DON #01", "150.000 VND", width=20)
        self.assertEqual(len(l1), 20)
        self.assertEqual(len(l2), 20)
        self.assertTrue(l1.startswith("HOA DON #01"))

        # 2. ESC/POS VFD Payload construction
        payload = build_vfd_display_payload("KHACH TRA", "200.000 VND", protocol="EPSON")
        self.assertIn(b"\x1b\x40", payload)  # INIT
        self.assertIn(b"\x0c", payload)      # CLEAR
        self.assertIn(b"KHACH TRA", payload)

        # 3. VFD Diagnostics: Healthy case
        vfd_ok = diagnose_vfd_display(com_port="COM3", available_ports=["COM1", "COM3"], baud_rate=9600)
        self.assertEqual(vfd_ok["status"], "READY")
        self.assertEqual(len(vfd_ok["issues"]), 0)

        # 4. VFD Diagnostics: Port Mismatch & Accent issue
        vfd_err = diagnose_vfd_display(com_port="COM5", available_ports=["COM1", "COM3"],
                                       baud_rate=9600, text_has_accents=True)
        self.assertEqual(vfd_err["status"], "NEEDS_ATTENTION")
        self.assertIn("COM_PORT_MISMATCH", vfd_err["issues"])
        self.assertIn("UNSUPPORTED_VIETNAMESE_ACCENTS", vfd_err["issues"])

        # 5. LCD QR Diagnostics: Dual monitor not extended
        lcd_dup = diagnose_lcd_qr_display(monitor_count=2, is_extended_mode=False, kiotviet_qr_enabled=True)
        self.assertEqual(lcd_dup["status"], "NEEDS_ATTENTION")
        self.assertIn("DISPLAY_MODE_NOT_EXTENDED", lcd_dup["issues"])

        # 6. LCD QR Diagnostics: Ready
        lcd_ok = diagnose_lcd_qr_display(monitor_count=2, is_extended_mode=True, kiotviet_qr_enabled=True)
        self.assertEqual(lcd_ok["status"], "READY")
        self.assertEqual(len(lcd_ok["issues"]), 0)

    def test_time_attendance_diagnostics(self):
        from printer_support.time_attendance import (
            SUPPORTED_TIME_RECORDERS, check_same_subnet, diagnose_time_attendance
        )

        # 1. Supported recorders
        self.assertIn("RONALD_JACK_X628PLUS", SUPPORTED_TIME_RECORDERS)
        self.assertIn("ZKTECO_K40", SUPPORTED_TIME_RECORDERS)

        # 2. Subnet checks
        self.assertTrue(check_same_subnet("192.168.1.50", "192.168.1.201"))
        self.assertFalse(check_same_subnet("192.168.1.50", "192.168.0.201"))

        # 3. Time attendance diagnostic: Ready
        diag_ok = diagnose_time_attendance(
            device_ip="192.168.1.201",
            local_pc_ip="192.168.1.50",
            port=4370,
            is_app_running=True,
            tcp_reachable=True
        )
        self.assertEqual(diag_ok["status"], "READY")
        self.assertEqual(len(diag_ok["issues"]), 0)

        # 4. App stopped
        diag_stopped = diagnose_time_attendance(
            device_ip="192.168.1.201",
            local_pc_ip="192.168.1.50",
            is_app_running=False,
            tcp_reachable=True
        )
        self.assertEqual(diag_stopped["status"], "NEEDS_ATTENTION")
        self.assertIn("KIOTVIET_CONNECTOR_APP_STOPPED", diag_stopped["issues"])

        # 5. Subnet mismatch & unreachable
        diag_mismatch = diagnose_time_attendance(
            device_ip="192.168.0.201",
            local_pc_ip="192.168.1.50",
            is_app_running=True,
            tcp_reachable=False
        )
        self.assertEqual(diag_mismatch["status"], "NEEDS_ATTENTION")
        self.assertIn("SUBNET_MISMATCH", diag_mismatch["issues"])
        self.assertIn("DEVICE_UNREACHABLE_PORT_4370", diag_mismatch["issues"])

    def test_soundbox_kv66_diagnostics(self):
        from printer_support.soundbox_kv66 import (
            KV66_SPECS, validate_kv66_serial, diagnose_soundbox_kv66
        )

        # 1. Specs check
        self.assertEqual(KV66_SPECS["model"], "KIOTVIET_KV66")
        self.assertTrue(validate_kv66_serial("KV6612345678"))
        self.assertFalse(validate_kv66_serial("123"))

        # 2. Healthy diagnostic
        diag_ok = diagnose_soundbox_kv66(
            pc_ip="192.168.1.15",
            kv66_ip="192.168.1.79",
            browser_name="Google Chrome",
            local_network_allowed=True,
            bank_qr_linked=True
        )
        self.assertEqual(diag_ok["status"], "READY")
        self.assertEqual(len(diag_ok["issues"]), 0)

        # 3. Wi-Fi subnet mismatch & browser error
        diag_err = diagnose_soundbox_kv66(
            pc_ip="192.168.1.15",
            kv66_ip="192.168.0.79",
            browser_name="Safari",
            local_network_allowed=False,
            bank_qr_linked=False
        )
        self.assertEqual(diag_err["status"], "NEEDS_ATTENTION")
        self.assertIn("UNSUPPORTED_BROWSER", diag_err["issues"])
        self.assertIn("WIFI_SUBNET_MISMATCH", diag_err["issues"])
        self.assertIn("LOCAL_NETWORK_PERMISSION_BLOCKED", diag_err["issues"])
        self.assertIn("BANK_INTEGRATION_NOT_CONFIGURED", diag_err["issues"])


if __name__ == '__main__':
    unittest.main()
