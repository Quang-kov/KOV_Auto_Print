"""v3.0 tests: Groups 6-8 (Customer Display LCD/VFD, Soundbox KV66, Time Attendance TCP 4370)."""
import unittest

from printer_support import hardware_scanner as hs
from printer_support import customer_display as cd


class PeripheralsGroups678Tests(unittest.TestCase):
    def test_01_customer_display_lcd_and_vfd_detection(self):
        devs = hs.scan_customer_displays(
            monitor_probe=lambda: 2,
            com_probe=lambda: [
                {'device': 'COM3', 'description': 'Prolific USB-to-Serial Comm Port (PL2303)'},
                {'device': 'COM1', 'description': 'Communications Port'},
            ])
        cats = [d['category'] for d in devs]
        self.assertEqual(cats, ['customer_display', 'customer_display'])
        self.assertIn('LCD / QR', devs[0]['display_name'])
        self.assertEqual(devs[1]['port'], 'COM3')
        self.assertIn('PL2303', devs[1]['status_text'])

    def test_02_vfd_payload_strips_vietnamese_accents(self):
        payload = cd.build_vfd_display_payload('Tổng tiền: 150.000đ', 'Cảm ơn quý khách')
        self.assertIsInstance(payload, bytes)
        self.assertIn(b'Tong tien: 150.000d', payload)
        self.assertIn(b'Cam on quy khach', payload)

    def test_03_soundbox_kv66_env_chrome_vs_no_chrome(self):
        with_chrome = hs.scan_soundbox_kv66(
            ip_probe=lambda: '192.168.1.50', process_probe=lambda: ['chrome.exe'])
        self.assertEqual(len(with_chrome), 1)
        self.assertEqual(with_chrome[0]['category'], 'soundbox_kv66')
        self.assertIn('Google Chrome đang chạy', with_chrome[0]['status_text'])

        no_chrome = hs.scan_soundbox_kv66(
            ip_probe=lambda: '192.168.1.50', process_probe=lambda: ['msedge.exe'])
        self.assertIn('Khuyến nghị mở KiotViet trên Google Chrome', no_chrome[0]['status_text'])

    def test_04_time_attendance_tcp4370_and_ketnoi_app(self):
        found_warn = hs.scan_time_attendance(
            ip_probe=lambda: '192.168.1.50',
            tcp_probe=lambda ip, port: {'reachable': ip == '192.168.1.201' and port == 4370},
            process_probe=lambda: ['explorer.exe'])
        self.assertEqual(len(found_warn), 1)
        self.assertEqual(found_warn[0]['category'], 'time_attendance')
        self.assertIn('CẢNH BÁO', found_warn[0]['status_text'])
        self.assertFalse(found_warn[0]['driver_installed'])

        found_ok = hs.scan_time_attendance(
            ip_probe=lambda: '192.168.1.50',
            tcp_probe=lambda ip, port: {'reachable': ip == '192.168.1.201' and port == 4370},
            process_probe=lambda: ['KiotViet_Ketnoi.exe'])
        self.assertTrue(found_ok[0]['driver_installed'])
        self.assertIn('đang chạy', found_ok[0]['status_text'])

    def test_05_non_printer_peripherals_never_override_printer_recommendation(self):
        devices = [
            {'device_id': 'display_lcd', 'display_name': 'LCD QR', 'category': 'customer_display',
             'connection': 'OTHER', 'port': None, 'driver_installed': True, 'recommended': False},
            {'device_id': 'soundbox_kv66', 'display_name': 'KV66', 'category': 'soundbox_kv66',
             'connection': 'LAN', 'port': '192.168.1.50', 'driver_installed': True, 'recommended': False},
            {'device_id': 'usbdev_kv804', 'display_name': 'KiotViet KV804', 'category': 'thermal_receipt',
             'connection': 'USB', 'port': None, 'driver_installed': False, 'recommended': False},
        ]
        rec = hs.pick_recommended(devices)
        self.assertEqual(rec, 'usbdev_kv804')


if __name__ == '__main__':
    unittest.main()
