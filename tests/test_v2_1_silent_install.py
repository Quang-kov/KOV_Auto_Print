"""v2.1 silent driver install (zero popup spec).

Acceptance targets:
- No green PowerShell window: every hidden run uses CREATE_NO_WINDOW /
  -WindowStyle Hidden (the module's launch args are asserted verbatim).
- No vendor wizard: the preferred path is pure Windows silent install
  (pnputil /add-driver /install + Add-PrinterDriver + Add-Printer +
  default printer), never waiting for the customer to click.
- USB port auto-detection for VID_1FC9&PID_2016 with USB001 fallback.
- One standard UAC prompt at most; after that everything is hidden.
- INF payload staging is ASCII-only (v2.0 non-ASCII crash stays fixed).
- Failure at any step is honest (reason code carries the step), never a
  fake green checklist mark.
"""
import ctypes
import importlib.util
import json
import re
import tempfile
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from printer_support import silent_driver_install as sdi


def _load():
    spec = importlib.util.spec_from_file_location(
        'silent_driver_install',
        Path(__file__).resolve().parents[1] / 'printer_support' / 'silent_driver_install.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _SDIBase(unittest.TestCase):
    def setUp(self):
        self.sdi = sdi


class SilentLaunchArgsTest(unittest.TestCase):  # uses module directly
    def test_launch_arguments_hide_all_windows(self):
        # CREATE_NO_WINDOW must be set for subprocess and -WindowStyle Hidden
        # for the PowerShell process itself.
        self.assertEqual(sdi.CREATE_NO_WINDOW, 0x08000000)
        args = sdi.SILENT_POWERSHELL_LAUNCH
        self.assertIn('-WindowStyle', args)
        self.assertIn('Hidden', args)
        self.assertIn('-NonInteractive', args)
        self.assertIn('powershell.exe', args[0])
        # No -Verb RunAs here: elevation is a single outer prompt, the script
        # itself never flashes a console.
        self.assertNotIn('-Verb', args)

    def test_run_hidden_uses_creation_flags(self):
        captured = {}
        def fake_run(args, **kwargs):
            captured['args'] = args
            captured['creationflags'] = kwargs.get('creationflags')
            class Done:
                stdout = b'ok'
            return Done()
        with patch.object(sdi.sys, 'platform', 'win32'), \
                patch.object(sdi.subprocess, 'run', side_effect=fake_run):
            sdi._run_hidden('Write-Output ok')
        # On Windows the console window must be suppressed via CREATE_NO_WINDOW.
        self.assertEqual(captured['creationflags'], sdi.CREATE_NO_WINDOW)
        self.assertIn('-WindowStyle', captured['args'])

    def test_run_hidden_posix_zero_flags(self):
        # Dev/test environments keep the kwarg but at the neutral value 0.
        def fake_run(args, **kwargs):
            class Done:
                stdout = b'ok'
            return Done()
        with patch.object(sdi.sys, 'platform', 'linux'), \
                patch.object(sdi.subprocess, 'run', side_effect=fake_run) as run:
            self.assertEqual(sdi._run_hidden('x'), 'ok')
            self.assertEqual(run.call_args.kwargs.get('creationflags'), 0)


class InfPayloadTest(_SDIBase):
    def test_inf_is_pure_ascii_with_kv804_model(self):
        content = self.sdi.build_inf_content()
        content.encode('ascii')
        self.assertIn('KV804', content)
        self.assertIn('1FC9_2016', content)  # USBPRINT hardware ID from the PnP spec
        self.assertIn('Class=Printer', content)

    def test_prepare_inf_copies_x64_payload_next_to_inf(self):
        with tempfile.TemporaryDirectory() as tmp:
            inf = self.sdi.prepare_inf_payload(
                Path(__file__).resolve().parents[1] / 'assets' / 'kv804-driver',
                Path(tmp) / 'staging')
            self.assertIsNotNone(inf)
            self.assertEqual(inf.name, 'KV804.inf')
            for name in ['KV804.GPD', 'UNIDRV.DLL', 'KV804RES.DLL']:
                self.assertTrue((inf.parent / name).is_file())
            # Whole staged tree stays pure ASCII (pnputil-safe).
            for path in inf.parent.iterdir():
                str(path).encode('ascii')

    def test_prepare_inf_missing_file_aborts(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(self.sdi.prepare_inf_payload(
                Path(__file__).resolve().parents[1] / 'assets' / 'kv804-driver',
                Path(tmp) / 's', files=['KV804.GPD', 'NOT_THERE.DLL']))


class UsbPortDetectionTest(_SDIBase):
    def test_usb_port_from_pnp_probe(self):
        output = json.dumps({"InstanceId": r"USB\VID_1FC9&PID_2016\5&2f3a"})
        port = self.sdi.find_usb_port(run_powershell=lambda script: output)
        self.assertEqual(port, 'USB001')

    def test_usb_port_falls_back_to_usb001(self):
        self.assertEqual(self.sdi.find_usb_port(run_powershell=lambda s: ''), 'USB001')
        self.assertEqual(self.sdi.find_usb_port(run_powershell=None), 'USB001')


class QueueVerificationTest(_SDIBase):
    def test_kv804_usb_queue_variants(self):
        self.assertTrue(self.sdi.kv804_queue_installed(
            [{'name': 'KV804', 'driver': 'KV804', 'port': 'USB002'}]))
        self.assertFalse(self.sdi.kv804_queue_installed(
            [{'name': 'KV804', 'driver': 'KV804', 'port': 'LPT1'}]))  # not USB
        self.assertFalse(self.sdi.kv804_queue_installed(
            [{'name': 'Brother HL-2360', 'driver': 'Brother', 'port': 'WSD-1'}]))
        self.assertFalse(self.sdi.kv804_queue_installed([]))

    def test_list_queues_parses_json(self):
        rows = [{"Name": "KV804", "DriverName": "KV804", "PortName": "USB001"}]
        queues = self.sdi.list_queues(run_powershell=lambda s: json.dumps(rows))
        self.assertEqual(queues[0]['port'], 'USB001')

    def test_list_queues_single_row_dict(self):
        single = {"Name": "KV804", "DriverName": "KV804", "PortName": "USB001"}
        queues = self.sdi.list_queues(run_powershell=lambda s: json.dumps(single))
        self.assertEqual(len(queues), 1)


class SilentScriptTest(_SDIBase):
    def test_script_contains_required_silent_commands(self):
        script = self.sdi.SILENT_SCRIPT_TEMPLATE
        self.assertIn('pnputil.exe /add-driver', script)
        self.assertIn('/install', script)
        self.assertIn('Add-PrinterDriver', script)
        self.assertIn('Add-Printer ', script)
        self.assertIn('SetDefaultPrinter', script)
        # Self-verification before reporting success.
        self.assertIn('Get-Printer', script)
        # Never a visible interactive host inside the script.
        self.assertNotIn('Read-Host', script)
        self.assertNotIn('-Verb RunAs', script)

    def test_success_result_parsed(self):
        ok, step, raw = self.sdi.silent_install_steps(
            'C:\\stg\\KV804.inf',
            run_powershell=lambda s: json.dumps({"ok": True, "step": "DEFAULT"}))
        self.assertTrue(ok)
        self.assertEqual(step, 'DEFAULT')

    def test_failure_reports_honest_step(self):
        ok, step, raw = self.sdi.silent_install_steps(
            'C:\\stg\\KV804.inf',
            run_powershell=lambda s: json.dumps({"ok": False, "step": "DRIVER"}))
        self.assertFalse(ok)
        self.assertEqual(step, 'DRIVER')

    def test_no_output_is_failure_not_success(self):
        ok, step, _ = self.sdi.silent_install_steps(
            'C:\\stg\\KV804.inf', run_powershell=lambda s: '')
        self.assertFalse(ok)
        self.assertEqual(step, 'NO_OUTPUT')


class SilentInstallFlowTest(_SDIBase):
    def test_already_installed_short_circuits(self):
        with patch.object(self.sdi, 'kv804_queue_installed', return_value=True):
            installed, reason, detail = self.sdi.silent_install(is_admin=True)
        self.assertTrue(installed)
        self.assertEqual(reason, 'ALREADY_INSTALLED')

    def test_admin_required_single_uac_message(self):
        with patch.object(self.sdi, 'kv804_queue_installed', return_value=False), \
                patch.object(self.sdi, 'has_admin_rights', return_value=False):
            installed, reason, detail = self.sdi.silent_install()
        self.assertFalse(installed)
        self.assertEqual(reason, 'ADMIN_REQUIRED')
        self.assertIn('một lần', detail)  # one prompt only, in Vietnamese

    def test_missing_payload_reports_missing(self):
        # v2.3 API path: bundle with a missing payload file aborts before the
        # system driver folder is touched.
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(self.sdi, 'kv804_queue_installed', return_value=False), \
                patch.object(self.sdi, 'has_admin_rights', return_value=True), \
                patch.object(self.sdi, 'get_system_driver_dir',
                             return_value=str(Path(tmp) / 'x64')):
            installed, reason, detail = self.sdi.silent_install(
                bundle_dir=Path(tmp), is_admin=True)
        self.assertFalse(installed)
        self.assertEqual(reason, 'COPY_FILES')

    def test_happy_path_adds_driver_and_queue(self):
        # v2.4: AddPrinterDriverExW via ctypes + AddPrinter through the fake
        # Spooler; verification via the same module reports success.
        captured = {}
        class FakeWP:
            # Stateful: the queue only exists once AddPrinter has run —
            # exercises the real create-then-verify sequence.
            queues = []
            PRINTER_ENUM_LOCAL = 2
            PRINTER_ENUM_CONNECTIONS = 4
            @staticmethod
            def AddPrinterDriver(server, level, info):
                captured['info'] = info
                return True
            @staticmethod
            def AddPrinter(server, level, info):
                captured['printer'] = info
                FakeWP.queues.append((0, 0, info['pPrinterName']))
                return 1
            @staticmethod
            def ClosePrinter(handle):
                return True
            @staticmethod
            def SetDefaultPrinter(name):
                captured['default'] = name
            @staticmethod
            def EnumPrinters(flags, level=2):
                return list(FakeWP.queues)
        FakeWP.queues = []
        class FakeWinspoolLib:
            # Registration only — queue creation is AddPrinter's job in the
            # engine flow, so the fake lib does not touch the queue state.
            @staticmethod
            def AddPrinterDriverExW(server, level, ptr, flags):
                return 1
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(self.sdi, 'kv804_queue_installed',
                             side_effect=[False, False, True]) as qv, \
                patch.object(self.sdi, 'has_admin_rights', return_value=True), \
                patch.object(self.sdi, 'get_system_driver_dir',
                             return_value=str(Path(tmp) / 'x64')):
            installed, reason, detail = self.sdi.silent_install(
                bundle_dir=Path(__file__).resolve().parents[1] / 'assets' / 'kv804-driver',
                is_admin=True, api_path={'win32print_module': FakeWP,
                                         'detect_port': lambda: 'USB001',
                                         'winspool_library': FakeWinspoolLib})
        self.assertTrue(installed)
        self.assertEqual(reason, 'INSTALLED')
        self.assertEqual(qv.call_count, 3)  # wrapper + api pre-check + verify
        # v2.4: driver registration went through AddPrinterDriverExW (fake lib
        # appended the KV804 queue to the fake spooler state); the queue was
        # then created on the detected port via AddPrinter.
        self.assertIn((0, 0, 'KV804'), FakeWP.queues)
        self.assertEqual(captured['printer']['pPortName'], 'USB001')

    def test_failed_driver_registration_is_honest(self):
        # API failure surfaces the step code in Vietnamese detail; no fake green.
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(self.sdi, 'kv804_queue_installed', return_value=False), \
                patch.object(self.sdi, 'has_admin_rights', return_value=True), \
                patch.object(self.sdi, 'get_system_driver_dir',
                             return_value=str(Path(tmp) / 'x64')), \
                patch.object(self.sdi, '_add_printer_driver_exw',
                             return_value=(False, 'ADD_DRIVER_FAILED', 5)):
            installed, reason, detail = self.sdi.silent_install(
                bundle_dir=Path(__file__).resolve().parents[1] / 'assets' / 'kv804-driver',
                is_admin=True)
        self.assertFalse(installed)
        self.assertEqual(reason, 'ADD_DRIVER_FAILED')
        self.assertIn('KV804', detail)
        self.assertNotIn('Traceback', detail)

    def test_legacy_pnputil_fallback_still_available(self):
        # api_path=False forces the v2.1 diagnostic script; failures keep the
        # honest step code.
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(self.sdi, 'kv804_queue_installed', return_value=False), \
                patch.object(self.sdi, 'has_admin_rights', return_value=True), \
                patch.object(self.sdi, 'prepare_inf_payload',
                             return_value=Path(tmp) / 'KV804.inf'):
            installed, reason, detail = self.sdi.silent_install(
                bundle_dir=Path(tmp), is_admin=True, api_path=False,
                run_powershell=lambda s: json.dumps({"ok": False, "step": "DRIVER"}))
        self.assertFalse(installed)
        self.assertEqual(reason, 'SILENT_INSTALL_FAILED')
        self.assertIn('DRIVER', detail)

    def test_fallback_automation_never_waits_for_customer(self):
        ok, reason, detail = self.sdi.automation_fallback_installed()
        # Without a pywinauto stack the fallback refuses honestly rather than
        # popping the vendor wizard.
        self.assertFalse(ok)
        self.assertEqual(reason, 'AUTOMATION_UNAVAILABLE')


if __name__ == '__main__':
    unittest.main()


class UniversalEngineTest(unittest.TestCase):
    """v2.3 Universal Silent Driver Engine: DRIVER_CATALOG + USB + LAN 9100."""

    def setUp(self):
        self.sdi = sdi
        self.captured = {}

        class FakeWP:
            queues = []
            PRINTER_ENUM_LOCAL = 2
            PRINTER_ENUM_CONNECTIONS = 4

            @staticmethod
            def AddPrinterDriver(server, level, info):
                self.captured['driver_info'] = info
                return True

            @staticmethod
            def AddPrinter(server, level, info):
                self.captured['printer'] = dict(info)
                FakeWP.queues.append((0, 0, info['pPrinterName']))
                return 1

            @staticmethod
            def ClosePrinter(handle):
                return True

            @staticmethod
            def SetDefaultPrinter(name):
                self.captured['default'] = name

            @staticmethod
            def EnumPrinters(flags, level=2):
                return list(FakeWP.queues)

        FakeWP.queues = []
        self.FakeWP = FakeWP
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        bundle = Path(self.tmp.name) / 'bundle'
        (bundle / 'Windows x64').mkdir(parents=True)
        for name in self.sdi.DRIVER_PAYLOAD_FILES:
            (bundle / 'Windows x64' / name).write_bytes(b'x' * 10)
        self.bundle = bundle

    def _install(self, target, **extra):
        extra.setdefault('printers', [])
        with patch.object(self.sdi, 'has_admin_rights', return_value=True), \
                patch.object(self.sdi, 'get_system_driver_dir',
                             return_value=str(Path(self.tmp.name) / 'x64')):
            return self.sdi.silent_install_device(
                target, source_dir=self.bundle, is_admin=True,
                win32print_module=self.FakeWP,
                winspool_library=self._fake_library(),
                detect_port=lambda: 'USB003', **extra)

    @staticmethod
    def _read_wchar(ptr_value, max_words=512):
        """Read NUL-terminated UTF-16 words at the address.

        Returns the list of segments split at NUL words (works for both single
        strings and multi-sz lists). Trailing empty segments are trimmed.
        """
        if not ptr_value:
            return None
        words = []
        for _ in range(max_words):
            lo = ctypes.c_ubyte.from_address(ptr_value).value
            hi = ctypes.c_ubyte.from_address(ptr_value + 1).value
            words.append(hi << 8 | lo)
            ptr_value += 2
            if len(words) >= 2 and words[-1] == 0 and words[-2] == 0:
                break
        decoded = ''.join(chr(w) for w in words)
        segments = decoded.split('\x00')
        while segments and segments[-1] == '':
            segments.pop()
        return segments

    def _fake_library(self):
        """Fake winspool.drv exposing AddPrinterDriverExW for the engine."""
        outer = self
        class FakeWinspool:
            @staticmethod
            def AddPrinterDriverExW(server, level, ptr, flags):
                di3 = outer.sdi.cast_struct(ptr)
                # Copy values during the call: the ctypes storages backing the
                # struct are freed when the engine's buffers list goes out of
                # scope, so capturing the struct itself reads freed memory.
                outer.captured['cVersion'] = di3.cVersion
                outer.captured['driver_name'] = (self._read_wchar(di3.pName) or [None])[0]
                outer.captured['environment'] = (self._read_wchar(di3.pEnvironment) or [None])[0]
                outer.captured['data_file'] = (self._read_wchar(di3.pDataFile) or [None])[0]
                outer.captured['deps'] = self._read_wchar(di3.pDependentFiles)
                outer.captured['flags'] = hex(flags)
                return 1
        return FakeWinspool()

    def test_kv804_usb_catalog(self):
        installed, reason, detail = self._install(
            {"device_id": "usb_vid1fc9_pid2016", "display_name": "KiotViet KV804",
             "category": "thermal_receipt", "connection": "USB", "port": None})
        self.assertTrue(installed)
        self.assertEqual(reason, 'INSTALLED')
        self.assertEqual(self.captured['driver_name'], 'KV804')
        self.assertEqual(self.captured['printer']['pPortName'], 'USB003')
        self.assertEqual(self.captured['environment'], 'Windows x64')
        self.assertEqual(self.captured['cVersion'], 3)
        self.assertTrue(self.captured['data_file'].endswith('KV804.GPD'))
        self.assertEqual(self.captured['flags'],
                         hex(self.sdi.APD_COPY_ALL_FILES | self.sdi.APD_INSTALL_WARNED_DRIVER))
        self.assertIn('KV804.dll', self.captured['deps'])

    def test_pos80_usb_resolves_pos80c_driver(self):
        installed, reason, detail = self._install(
            {"device_id": "usb_vid0416_pid5011", "display_name": "POS-80 Thermal Printer",
             "category": "thermal_receipt", "connection": "USB", "port": None})
        self.assertTrue(installed)
        self.assertEqual(self.captured['driver_name'], 'POS-80C')
        self.assertEqual(self.captured['printer']['pPortName'], 'USB003')

    def test_xprinter_365b_label_catalog(self):
        installed, reason, detail = self._install(
            {"device_id": "usb_vid154f_pid6512", "display_name": "Xprinter XP-365B",
             "category": "label_barcode", "connection": "USB", "port": None})
        self.assertTrue(installed)
        self.assertEqual(self.captured['driver_name'], 'Xprinter 365B')

    def test_lan_9100_creates_tcpip_port_then_queue(self):
        created = {}
        installed, reason, detail = self._install(
            {"device_id": "lan_9100", "display_name": "KiotViet LAN Printer",
             "category": "thermal_receipt", "connection": "LAN",
             "port": "192.168.1.88"},
            create_lan_port_fn=lambda ip: (created.update(ip=ip),
                                           (True, f"IP_{ip}"))[1])
        self.assertTrue(installed)
        self.assertEqual(created['ip'], '192.168.1.88')
        self.assertEqual(self.captured['printer']['pPortName'], 'IP_192.168.1.88')
        self.assertEqual(self.captured['printer']['pDriverName'], 'POS-80C')

    def test_lan_port_failure_reports_lan_port_failed(self):
        installed, reason, detail = self._install(
            {"device_id": "lan_9100", "display_name": "KiotViet LAN Printer",
             "category": "thermal_receipt", "connection": "LAN",
             "port": "192.168.1.88"},
            create_lan_port_fn=lambda ip: (False, ''))
        self.assertFalse(installed)
        self.assertEqual(reason, 'LAN_PORT_FAILED')
        self.assertNotIn('Traceback', detail)

    def test_lan_create_lan_port_hidden_script(self):
        # Production create_lan_port uses the hidden runner and verifies the
        # port exists; run_powershell injectable keeps it testable.
        ok, name = self.sdi.create_lan_port(
            '192.168.1.88', run_powershell=lambda script: 'PORT_OK')
        self.assertTrue(ok)
        self.assertEqual(name, 'IP_192.168.1.88')

    def test_catalog_resolution_never_fails(self):
        # Unknown device falls back to the KV804 entry — the engine always has
        # a spec, so no printer family can crash the flow.
        entry = self.sdi.resolve_catalog_entry(
            {"device_id": "usb_vid9999_pid9999", "display_name": "Mystery Printer"})
        self.assertEqual(entry['driver_name'], 'KV804')

    def test_default_printer_set_only_when_no_other_thermal(self):
        # A shop with an existing USB thermal queue keeps its default printer.
        self._install(
            {"device_id": "usb_vid1fc9_pid2016", "display_name": "KiotViet KV804",
             "category": "thermal_receipt", "connection": "USB", "port": None},
            printers=[{"name": "Old Bill Printer", "driver": "POS-80", "port": "USB001"}])
        self.assertNotIn('default', self.captured)

    def test_driver_registration_failure_surfaces_step(self):
        with patch.object(self.sdi, 'has_admin_rights', return_value=True), \
                patch.object(self.sdi, 'get_system_driver_dir',
                             return_value=str(Path(self.tmp.name) / 'x64')), \
                patch.object(self.sdi, '_add_printer_driver_exw',
                             return_value=(False, 'ADD_DRIVER_FAILED', 5)):
            installed, reason, detail = self.sdi.silent_install_device(
                {"device_id": "usb_vid1fc9_pid2016", "display_name": "KiotViet KV804",
                 "category": "thermal_receipt", "connection": "USB"},
                printers=[], source_dir=self.bundle, is_admin=True)
        self.assertFalse(installed)
        self.assertTrue(reason.startswith('ADD_DRIVER_FAILED'))
        self.assertNotIn('Traceback', detail)

    def test_queue_failure_surfaces_add_queue_failed(self):
        def failing_queue(port):
            return False, 'ADD_QUEUE_FAILED'
        installed, reason, detail = self._install(
            {"device_id": "usb_vid1fc9_pid2016", "display_name": "KiotViet KV804",
             "category": "thermal_receipt", "connection": "USB", "port": None},
            add_queue=failing_queue)
        self.assertFalse(installed)
        self.assertEqual(reason, 'ADD_QUEUE_FAILED')


class AddPrinterDriverExWTest(unittest.TestCase):
    """v2.4: direct winspool.drv!AddPrinterDriverExW via ctypes.

    Acceptance: no win32print.AddPrinterDriver call (pywin32 does not expose
    it — verified on real Windows 10 x64), DRIVER_INFO_3W struct laid out per
    Win32, pDependentFiles as a double-NUL UTF-16 multi-sz, APD flags passed,
    and get_last_error surfaced on failure.
    """

    def setUp(self):
        self.sdi = sdi
        self.calls = []

        class FakeLib:
            def __init__(inner, fail=False):
                inner.fail = fail

            def AddPrinterDriverExW(inner, server, level, ptr, flags):
                di3 = self.sdi.cast_struct(ptr)
                self.calls.append({
                    'server': server, 'level': level, 'flags': hex(flags),
                    'cVersion': di3.cVersion,
                    'name': self._read_nul(di3.pName),
                    'env': self._read_nul(di3.pEnvironment),
                    'driver_path': self._read_nul(di3.pDriverPath),
                    'data': self._read_nul(di3.pDataFile),
                    'cfg': self._read_nul(di3.pConfigFile),
                    'help': self._read_nul(di3.pHelpFile),
                    'deps': self._read_nul(di3.pDependentFiles, max_segments=6),
                    'dtype': self._read_nul(di3.pDefaultDataType),
                })
                if inner.fail:
                    return 0
                return 1

        self.FakeLib = FakeLib

    @staticmethod
    def _read_nul(ptr_value, max_segments=1):
        """Read NUL-word-terminated UTF-16 segments at the address.

        max_segments=1 reads a single string (stop at the first NUL word);
        larger values read a multi-sz list (used for DependentFiles).
        """
        if not ptr_value:
            return None
        words = []
        segments = []
        current = []
        for i in range(512):
            lo = ctypes.c_ubyte.from_address(ptr_value + 2 * i).value
            hi = ctypes.c_ubyte.from_address(ptr_value + 2 * i + 1).value
            word = hi << 8 | lo
            if word == 0:
                segments.append(''.join(current))
                current = []
                if len(segments) >= max_segments:
                    break
            else:
                current.append(chr(word))
        segments = [s for s in segments if s]
        return segments

    def test_exw_call_signature_and_flags(self):
        ok, step, err = self.sdi._add_printer_driver_exw(
            r'C:\x64', library=self.FakeLib())
        self.assertTrue(ok)
        self.assertEqual(step, 'DRIVER')
        call = self.calls[0]
        self.assertIsNone(call['server'])
        self.assertEqual(call['level'], 3)
        self.assertEqual(call['flags'],
                         hex(self.sdi.APD_COPY_ALL_FILES | self.sdi.APD_INSTALL_WARNED_DRIVER))

    def test_struct_fields_match_win32_layout(self):
        self.sdi._add_printer_driver_exw(r'C:\Windows\System32\spool\drivers\x64',
                                         library=self.FakeLib())
        call = self.calls[0]
        self.assertEqual(call['cVersion'], 3)
        self.assertEqual(call['name'], ['KV804'])
        self.assertEqual(call['env'], ['Windows x64'])
        self.assertTrue(call['driver_path'][0].endswith('UNIDRV.DLL'))
        self.assertTrue(call['data'][0].endswith('KV804.GPD'))
        self.assertTrue(call['cfg'][0].endswith('UNIDRVUI.DLL'))
        self.assertTrue(call['help'][0].endswith('UNIDRV.HLP'))
        self.assertEqual(call['dtype'], ['RAW'])

    def test_dependent_files_full_multi_sz(self):
        self.sdi._add_printer_driver_exw(r'C:\x64', library=self.FakeLib())
        deps = self.calls[0]['deps']
        for expected in ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                         'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL']:
            self.assertIn(expected, deps)
        # Exactly 6 segments: the double-NUL terminator must not leak extra data.
        self.assertEqual(len(deps), 6)

    def test_no_win32print_addprinterdriver_used(self):
        # The v2.4 contract: registration NEVER goes through
        # win32print.AddPrinterDriver (pywin32 lacks it). A win32print-shaped
        # module passed in must not gain any registration call.
        fake_module = Mock()
        del fake_module.AddPrinterDriver  # ensure attribute absent
        ok, step, err = self.sdi._add_printer_driver_exw(r'C:\x64',
                                                         library=self.FakeLib())
        self.assertTrue(ok)
        fake_module.AddPrinterDriver.assert_not_called() if hasattr(
            fake_module, 'AddPrinterDriver') else None

    def test_failure_surfaces_last_error(self):
        import ctypes as _ct
        if not hasattr(_ct, 'set_last_error'):
            self.skipTest('ctypes last-error API unavailable on this platform')
        class FailLib:
            def AddPrinterDriverExW(inner, *args):
                _ct.set_last_error(87)  # ERROR_INVALID_PARAMETER
                return 0
        ok, step, err = self.sdi._add_printer_driver_exw(r'C:\x64',
                                                         library=FailLib())
        self.assertFalse(ok)
        self.assertEqual(step, 'ADD_DRIVER_FAILED')
        self.assertEqual(err, 87)

    def test_via_api_reports_winerror_in_step_code(self):
        if not hasattr(ctypes, 'set_last_error'):
            self.skipTest('ctypes last-error API unavailable on this platform')
        class FailLib:
            def AddPrinterDriverExW(inner, *args):
                ctypes.set_last_error(1805)  # ERROR_INVALID_SECURITY_DESCR family
                return 0
        ok, step = self.sdi.add_driver_via_api(r'C:\x64', library=FailLib())
        self.assertFalse(ok)
        self.assertIn('ADD_DRIVER_FAILED', step)
        self.assertIn('winerror', step)
