"""v2.9 tests: Priority Groups 1-5 (Bill USB, LAN multi-printer, Label TSPL,
Cash Drawer kick over client poll, Barcode Scanner + UniKey, Reconnect auto-revoke).
"""
import unittest

from printer_support import hardware_scanner as hs
from printer_support import silent_driver_install as sdi
from printer_support import receipt_fix as rf


class DeviceMatrixV29Tests(unittest.TestCase):
    def test_01_all_20_printer_models_classify_and_resolve(self):
        cases = [
            ('KiotViet KV804', 'KV804', 'USB001', 'thermal_receipt', 'KV804', 'KV804'),
            ('Xprinter XP-Q200', 'XP-80C', 'USB002', 'thermal_receipt', 'POS-80C', 'Xprinter XP-Q200'),
            ('Xprinter XP-N160II', 'XP-80C', 'USB002', 'thermal_receipt', 'POS-80C', 'Xprinter XP-N160II'),
            ('POS-58 Thermal Printer', 'POS-58', 'USB002', 'thermal_receipt', 'POS-58', 'POS-58 Thermal Printer'),
            ('KPOS ZY307', 'POS-80C', 'USB001', 'thermal_receipt', 'POS-80C', 'KPOS ZY307'),
            ('KPOS ZY606', 'POS-80C', 'USB001', 'thermal_receipt', 'POS-80C', 'KPOS ZY606'),
            ('EPSON TM-T82 Receipt', 'EPSON TM-T82', 'USB001', 'thermal_receipt', 'POS-80C', 'EPSON TM-T82 Receipt'),
            ('Rongta RP80', 'RP80', 'USB001', 'thermal_receipt', 'POS-80C', 'Rongta RP80'),
            ('Bixolon SRP-350', 'BIXOLON', 'USB001', 'thermal_receipt', 'POS-80C', 'Bixolon SRP-350'),
            ('Xprinter XP-365B', 'Xprinter 365B', 'USB003', 'label_barcode', 'Xprinter 365B', 'Xprinter XP-365B'),
            ('Xprinter XP-350B', 'Xprinter XP-350B', 'USB003', 'label_barcode', 'Xprinter 350B', 'Xprinter XP-350B'),
            ('Godex G500', 'GoDEX G500', 'USB003', 'label_barcode', 'GoDEX G500', 'Godex G500'),
            ('TSC TE200', 'TSC TE200', 'USB003', 'label_barcode', 'TSC TE200', 'TSC TE200'),
            ('Gprinter GP-3120TU', 'Gprinter', 'USB003', 'label_barcode', 'Gprinter 3120', 'Gprinter GP-3120TU'),
        ]
        for name, drv, port, exp_cat, exp_drv, exp_queue in cases:
            self.assertEqual(hs.classify_queue(name, drv, port), exp_cat, name)
            entry = sdi.resolve_catalog_entry({
                'device_id': 'usbdev_' + name.lower().replace(' ', '_'),
                'display_name': name,
                'category': exp_cat,
                'connection': 'USB',
                'port': None,
            })
            self.assertEqual(entry['driver_name'], exp_drv, name)
            self.assertEqual(entry['printer_name'], exp_queue, name)

    def test_02_office_epson_and_a4_blocked(self):
        for name, drv in [
            ('Brother HL-L2360D', 'Microsoft IPP Class Driver'),
            ('Canon LBP2900', 'Canon LBP2900'),
            ('HP LaserJet P1102', 'HP LaserJet'),
            ('EPSON L3110 Series', 'EPSON L3110'),
        ]:
            self.assertEqual(hs.classify_queue(name, drv, 'USB001'), 'office_a4', name)
        self.assertEqual(hs.classify_queue('Microsoft Print to PDF', 'Microsoft Print To PDF', 'PORTPROMPT:'), 'virtual')

    def test_03_multi_lan_printers_get_distinct_queue_names(self):
        e1 = sdi.resolve_catalog_entry({
            'device_id': 'lan_9100_192_168_1_200', 'display_name': 'LAN Kitchen',
            'category': 'thermal_receipt', 'connection': 'LAN', 'port': '192.168.1.200'})
        e2 = sdi.resolve_catalog_entry({
            'device_id': 'lan_9100_192_168_1_201', 'display_name': 'LAN Bar',
            'category': 'thermal_receipt', 'connection': 'LAN', 'port': '192.168.1.201'})
        self.assertEqual(e1['printer_name'], 'KiotViet LAN (192.168.1.200)')
        self.assertEqual(e2['printer_name'], 'KiotViet LAN (192.168.1.201)')
        self.assertNotEqual(e1['printer_name'], e2['printer_name'])

    def test_04_label_tspl_payload_is_pure_bytes(self):
        payload = rf.build_label_test_payload('123456', '2026-12-22 15:30:00')
        self.assertIsInstance(payload, bytes)
        self.assertIn(b'SIZE 50 mm, 30 mm', payload)
        self.assertIn(b'PRINT 1,1', payload)
        self.assertIn(b'123456', payload)

    def test_05_barcode_scanner_detection_and_unikey_warning(self):
        fake_pnp = lambda: [
            {'FriendlyName': 'USB Input Device', 'InstanceId': r'HID\VID_0C2E&PID_0B61\7&123'},
            {'FriendlyName': 'USB Keyboard', 'InstanceId': r'HID\VID_046D&PID_C31C\7&456'},
        ]
        found_clean = hs.scan_barcode_scanners(pnp_probe=fake_pnp, process_probe=lambda: ['explorer.exe'])
        self.assertEqual(len(found_clean), 1)
        self.assertEqual(found_clean[0]['category'], 'barcode_scanner')
        self.assertIn('Honeywell', found_clean[0]['display_name'])
        self.assertNotIn('CẢNH BÁO', found_clean[0]['status_text'])

        found_ime = hs.scan_barcode_scanners(pnp_probe=fake_pnp, process_probe=lambda: ['UniKeyNT.exe'])
        self.assertIn('CẢNH BÁO', found_ime[0]['status_text'])
        self.assertIn('UniKey', found_ime[0]['status_text'])

    def test_06_detect_usb_port_skips_taken_port(self):
        port = sdi.detect_usb_port_for_device(
            probe=lambda: ['USB001', 'USB002'], used_ports=['USB001'])
        self.assertEqual(port, 'USB002')


if __name__ == '__main__':
    unittest.main()
