import copy
import datetime as dt
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts import kv804_inner_driver_lab as lab

PROFILE = json.loads((lab.ROOT / 'config/kv804-inner-driver-profile.json').read_text())


def baseline():
    return {'printer_query_succeeded': True, 'driver_query_succeeded': True,
            'printers': [], 'drivers': [], 'spooler_status': 'Running',
            'usb_query_succeeded': True,
            'usb_devices': [{'instance_sha256': 'a' * 64, 'status': 'OK'}]}


def installed(port='USB001', driver='KV804'):
    state = baseline()
    state['drivers'] = [{'Name': 'KV804'}]
    state['printers'] = [{'Name': 'POS', 'DriverName': driver, 'PortName': port}]
    return state


def snapshot():
    controls = []
    for key, expected in PROFILE['controls'].items():
        c = {'id': expected['id'], 'kind': expected['kind'], 'label': expected['labels'][0],
             'enabled': True, 'visible': True}
        if expected['kind'] in ('RadioButton', 'CheckBox'):
            c['checked'] = 1 if key == 'default_printer' else 0
        controls.append(c)
    return {'window_class': '#32770', 'title': 'Install Configuration',
            'visible': True, 'enabled': True, 'controls': controls}


def probe():
    return json.loads((lab.ROOT / 'tests/fixtures/kv804-usb-probe-observed.json').read_text())


class FakeUI:
    def __init__(self):
        self.view = snapshot()
        self.current_dialogs = []
        self.clicks = []
        self.admin = True
        self.probe = probe()
        self.integrity_ok = True
        self.fail_install = False
        self.install_dialog = None
        self.process = {'pid': 123, 'creation_filetime': 999, 'window_handle': 42,
                        'exe_sha256': PROFILE['exe_sha256']}

    def identity(self): return self.process.copy()
    def is_elevated(self): return self.admin
    def verify_integrity(self): lab.require(self.integrity_ok, 'INNER_EXE_HASH_MISMATCH')
    def snapshot(self): return copy.deepcopy(self.view)
    def dialogs(self): return copy.deepcopy(self.current_dialogs)

    def click_control(self, control_id):
        self.clicks.append(control_id)
        for c in self.view['controls']:
            if c['id'] == control_id and 'checked' in c:
                c['checked'] = 1 - c['checked']
        if control_id == 1027:
            self.current_dialogs = [copy.deepcopy(self.probe)]
        if control_id == 1019:
            if self.fail_install:
                raise OSError('native timeout after uncertain dispatch')
            if self.install_dialog:
                self.current_dialogs = [self.install_dialog]

    def close_preinstall(self):
        self.closed = True

    def acknowledge_probe(self, dialog, port):
        lab.require(lab.parse_probe_dialog(self.current_dialogs[0], PROFILE) == port, 'PORT_CHANGED')
        self.current_dialogs = []


def inspection(ui):
    return {'result': 'INNER_INSPECTION_READY', 'collected_at_utc': lab.utc_now(),
            'profile_sha256': lab.sha256_file(lab.ROOT / 'config/kv804-inner-driver-profile.json'),
            'exe_sha256': PROFILE['exe_sha256'], 'identity': ui.identity(), 'snapshot': ui.snapshot()}


class InnerDriverGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.journal = lab.AttemptJournal(Path(self.temp.name) / 'attempt.json')
        self.ui = FakeUI()
        self.evidence = inspection(self.ui)
        self.report = {'actions': [], 'install_click_planned': False, 'install_click_returned': False}

    def run_install(self, states=None, **kwargs):
        iterator = iter(states or [baseline(), baseline(), installed()])
        lab.execute_install(self.ui, PROFILE, self.evidence, self.journal, self.report,
                            state_reader=lambda: next(iterator), pause=lambda _: None, **kwargs)

    def assert_blocked_before_input(self, reason, states=None):
        with self.assertRaisesRegex(lab.LabBlocked, reason):
            self.run_install(states)
        self.assertEqual(self.ui.clicks, [])
        self.assertFalse(self.journal.path.exists())

    def test_happy_path_selects_model_usb_and_os_unchecks_default_installs_once(self):
        self.run_install()
        self.assertEqual(self.ui.clicks, [1021, 1034, 1011, 1018, 1027, 1019])
        self.assertEqual(self.report['result'], 'WINDOWS_KV804_DRIVER_AND_USB_QUEUE_VERIFIED_UNPRINTED')
        self.assertFalse(self.report['windows_verification']['physical_print_verified'])
        self.assertEqual(json.loads(self.journal.path.read_text())['stage'], 'WINDOWS_VERIFIED_UNPRINTED')

    def test_matching_checked_radios_and_unchecked_default_are_not_clicked(self):
        for c in self.ui.view['controls']:
            if 'checked' in c:
                c['checked'] = 0 if c['id'] == 1018 else 1
        self.run_install()
        self.assertEqual(self.ui.clicks, [1027, 1019])

    def test_nonadmin_installer_blocks_before_any_input(self):
        self.ui.admin = False
        self.assert_blocked_before_input('ADMIN_REQUIRED')

    def test_different_process_creation_time_blocks_reused_pid(self):
        self.ui.process['creation_filetime'] = 1000
        self.assert_blocked_before_input('PROCESS_CHANGED')

    def test_corrupted_payload_blocks_before_any_input(self):
        self.ui.integrity_ok = False
        self.assert_blocked_before_input('HASH_MISMATCH')

    def test_stale_and_future_inspection_are_rejected(self):
        for minutes in (-31, 1):
            with self.subTest(minutes=minutes):
                self.evidence['collected_at_utc'] = (dt.datetime.now(dt.timezone.utc) +
                    dt.timedelta(minutes=minutes)).isoformat()
                self.assert_blocked_before_input('STALE_OR_FUTURE')

    def test_inspection_must_have_passed_and_match_profile(self):
        self.evidence['result'] = 'INNER_LAB_BLOCKED'
        self.assert_blocked_before_input('NOT_READY')
        self.evidence['result'] = 'INNER_INSPECTION_READY'
        self.evidence['profile_sha256'] = 'b' * 64
        self.assert_blocked_before_input('PROFILE_MISMATCH')

    def test_pending_dialog_blocks_before_any_input(self):
        self.ui.current_dialogs = [probe()]
        self.assert_blocked_before_input('UNEXPECTED_DIALOG')

    def test_missing_ambiguous_mislabeled_hidden_wrongtype_disabled_control_blocks(self):
        original = copy.deepcopy(self.ui.view)
        changes = [lambda v: v['controls'].pop(),
                   lambda v: v['controls'].append(copy.deepcopy(v['controls'][0])),
                   lambda v: v['controls'][0].update(label='Windows 10'),
                   lambda v: v['controls'][0].update(kind='Button'),
                   lambda v: v['controls'][0].update(enabled=False),
                   lambda v: v['controls'][0].update(visible=False),
                   lambda v: v['controls'][0].update(checked=2),
                   lambda v: v.update(title='Unknown Installer'),
                   lambda v: v.update(window_class='OtherClass')]
        for change in changes:
            self.ui.view = copy.deepcopy(original)
            change(self.ui.view)
            with self.assertRaises(lab.LabBlocked):
                self.run_install()
            self.assertEqual(self.ui.clicks, [])

    def test_failed_or_partial_windows_query_does_not_mean_driver_absent(self):
        for key, value in [('printer_query_succeeded', False), ('driver_query_succeeded', False),
                           ('drivers', None), ('printers', None), ('spooler_status', 'Stopped')]:
            state = baseline()
            state[key] = value
            with self.subTest(key=key):
                self.assert_blocked_before_input('WINDOWS_QUERY|SPOOLER', [state])

    def test_existing_driver_or_name_only_queue_prevents_install(self):
        for state in [installed(), dict(baseline(), drivers=[{'Name': 'KV804'}]),
                      dict(baseline(), printers=[{'Name': 'KV804', 'DriverName': 'Other'}])]:
            self.assert_blocked_before_input('EXISTING_KV804', [state])

    def test_missing_multiple_or_failed_usb_query_blocks(self):
        for state in [dict(baseline(), usb_query_succeeded=False),
                      dict(baseline(), usb_devices=[]),
                      dict(baseline(), usb_devices=baseline()['usb_devices'] * 2),
                      dict(baseline(), usb_devices=[{'status': 'Error', 'instance_sha256': 'a'*64}])]:
            self.assert_blocked_before_input('USB_', [state])

    def test_unknown_foreign_failure_or_multiport_probe_never_installs(self):
        bad_dialogs = [dict(probe(), owned=False),
                       dict(probe(), texts=['Have not found a USB printer device !']),
                       dict(probe(), texts=['Your USB printer Port: USB001 USB002']),
                       dict(probe(), texts=['Unknown request USB001']),
                       dict(probe(), buttons=[{'id': 1, 'label': 'Yes', 'enabled': True}])]
        for dialog in bad_dialogs:
            with tempfile.TemporaryDirectory() as folder:
                self.journal = lab.AttemptJournal(Path(folder) / 'attempt.json')
                self.ui = FakeUI()
                self.ui.probe = dialog
                self.evidence = inspection(self.ui)
                with self.assertRaises(lab.LabBlocked):
                    self.run_install()
                self.assertNotIn(1019, self.ui.clicks)
                self.assertTrue(self.journal.path.exists())

    def test_usb_changed_after_probe_blocks_install_and_keeps_claim(self):
        second = baseline()
        second['usb_devices'][0]['instance_sha256'] = 'b'*64
        with self.assertRaisesRegex(lab.LabBlocked, 'USB_DEVICE_CHANGED'):
            self.run_install([baseline(), second])
        self.assertNotIn(1019, self.ui.clicks)
        self.assertTrue(self.journal.path.exists())

    def test_timeout_keeps_attempt_and_never_reclicks_install(self):
        with self.assertRaisesRegex(lab.LabBlocked, 'NO_RETRY'):
            self.run_install([baseline(), baseline(), baseline()], timeout=0)
        self.assertEqual(self.ui.clicks.count(1019), 1)
        original = self.ui.clicks.copy()
        with self.assertRaisesRegex(lab.LabBlocked, 'PREVIOUS_INNER_ATTEMPT'):
            self.run_install()
        self.assertEqual(self.ui.clicks, original)

    def test_exception_during_install_records_uncertain_dispatch_no_retry(self):
        self.ui.fail_install = True
        with self.assertRaises(OSError):
            self.run_install()
        self.assertTrue(self.report['install_click_planned'])
        self.assertFalse(self.report['install_click_returned'])
        stored = json.loads(self.journal.path.read_text())
        self.assertTrue(stored['install_click_planned'])
        self.assertEqual(stored['stage'], 'REVIEW_REQUIRED')
        self.assertEqual(self.ui.clicks.count(1019), 1)

    def test_install_modal_is_recorded_without_generic_acknowledgement(self):
        self.ui.install_dialog = {'title': 'Configure printer?', 'owned': True}
        with self.assertRaisesRegex(lab.LabBlocked, 'DIALOG_REQUIRES_REVIEW'):
            self.run_install([baseline(), baseline(), baseline()])
        self.assertEqual(self.report['pending_dialogs'], [self.ui.install_dialog])
        self.assertEqual(self.ui.clicks.count(1019), 1)

    def test_valid_windows_registration_remains_unprinted_with_pending_modal(self):
        self.ui.install_dialog = {'title': 'Configure printer?', 'owned': True}
        self.run_install()
        self.assertFalse(self.report['windows_verification']['physical_print_verified'])
        self.assertTrue(self.report['pending_dialogs'])

    def test_device_disconnect_after_install_never_reports_success(self):
        after = installed()
        after['usb_devices'] = []
        with self.assertRaisesRegex(lab.LabBlocked, 'USB_DEVICE_CHANGED_AFTER_INSTALL'):
            self.run_install([baseline(), baseline(), after])
        self.assertNotIn('result', self.report)

    def test_usb_verification_requires_real_driver_and_exact_one_expected_queue(self):
        for state in [installed('USB002'), installed(driver='Other'),
                      dict(installed(), drivers=[]),
                      dict(installed(), printers=installed()['printers']*2),
                      dict(installed(), spooler_status='Stopped'),
                      dict(installed(), driver_query_succeeded=False)]:
            result = lab.verify_usb_install(state, 'USB001')
            self.assertNotEqual(result['result'], 'WINDOWS_KV804_DRIVER_AND_USB_QUEUE_VERIFIED_UNPRINTED')
            self.assertFalse(result['physical_print_verified'])

    def test_exclusive_journal_survives_new_instance_and_crash(self):
        self.journal.claim(self.ui.identity())
        other = lab.AttemptJournal(self.journal.path)
        with self.assertRaisesRegex(lab.LabBlocked, 'PREVIOUS_INNER_ATTEMPT'):
            other.claim(self.ui.identity())
        self.assertEqual(json.loads(self.journal.path.read_text())['stage'], 'CLAIMED_BEFORE_UI_ACTIONS')

    def test_payload_verification_rejects_tamper_missing_file_and_path_escape(self):
        exe = Path(self.temp.name) / PROFILE['exe_name']
        exe.write_bytes(b'fixture executable')
        payload = exe.parent / 'driver.dll'
        payload.write_bytes(b'fixture driver')
        p = {'exe_name': exe.name, 'exe_sha256': lab.sha256_file(exe), 'payload_files':
             [{'relative_path': 'driver.dll', 'sha256_allowed': [lab.sha256_file(payload)]}]}
        self.assertEqual(lab.verify_payload(exe, p)['exe_sha256'], p['exe_sha256'])
        exe.write_bytes(b'tampered')
        with self.assertRaisesRegex(lab.LabBlocked, 'EXE_HASH'):
            lab.verify_payload(exe, p)
        exe.write_bytes(b'fixture executable')
        payload.write_bytes(b'tampered')
        with self.assertRaisesRegex(lab.LabBlocked, 'PAYLOAD_HASH'):
            lab.verify_payload(exe, p)
        payload.unlink()
        with self.assertRaises(FileNotFoundError):
            lab.verify_payload(exe, p)
        p['payload_files'][0]['relative_path'] = '../elsewhere.dll'
        with self.assertRaisesRegex(lab.LabBlocked, 'PATH_INVALID'):
            lab.verify_payload(exe, p)

    def test_profile_control_ids_are_distinct_and_no_exe_is_packaged(self):
        ids = [c['id'] for c in PROFILE['controls'].values()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertFalse(PROFILE['runtime_selectors_validated'])
        self.assertEqual(PROFILE['exe_sha256'], '738e4cd0d030b0e1b75c36738d94aa4f8d0ee0ee440626656ab92f1888ac1b08')


if __name__ == '__main__': unittest.main()
