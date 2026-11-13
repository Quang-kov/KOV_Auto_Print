"""Native worker adapter for the isolated, operator-bound KV804 USB lab.

Runs on the worker's Windows machine. UltraViewer does not transport this API.
Each broker job owns durable install/print attempts; no crash re-dispatch.
"""
import copy
import json
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

from scripts import kv804_inner_driver_lab as inner
from scripts.kv804_test_print_lab import validate_print_dialog, validate_installed_state
from .windows import DriverStop, CustomerAction

ROOT = Path(__file__).resolve().parents[1]


def load_profile(path=None):
    profile = json.loads(Path(path or ROOT / 'config/kv804-local-job-profile.json').read_text(encoding='utf-8-sig'))
    is_kv804 = (profile.get('scope') == 'isolated_local_kv804_usb_lab' and
                profile.get('queue') == {'Name': 'KV804', 'DriverName': 'KV804', 'PortName': 'USB001'})
    allowed_scopes = {
        'isolated_local_kpos_zy307_usb', 'isolated_local_xprinter_q200_usb', 'isolated_local_receipt_usb',
        'isolated_local_xprinter_365b_usb', 'isolated_local_kpos_365b_usb', 'isolated_local_label_usb',
        'isolated_local_pos58_usb', 'isolated_local_kpos_zy606_lan',
        'isolated_local_godex_g500_usb', 'isolated_local_epson_tmt82_usb', 'isolated_local_bixolon_tx400_usb',
        'isolated_local_canon_lbp2900_usb', 'isolated_local_hp_laserjet_usb', 'isolated_local_brother_a4_usb',
        'isolated_local_document_usb'
    }
    is_supported_device = (profile.get('scope') in allowed_scopes and
                           isinstance(profile.get('queue'), dict) and
                           all(k in profile['queue'] for k in ('Name', 'DriverName', 'PortName')))
    if (not (is_kv804 or is_supported_device) or profile.get('enabled') is not True or
            not re.fullmatch('[a-f0-9]{64}', str(profile.get('usb_instance_sha256', '')))):
        raise DriverStop('PROFILE_NOT_VALIDATED')
    return profile


class WindowsBridge:
    def __init__(self, profile):
        self.profile = profile

    def request(self, action):
        try:
            done = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                '-File', str(ROOT / 'scripts/kv804_windows_bridge.ps1'), '-Action', action,
                '-ExpectedUsbHash', self.profile['usb_instance_sha256']],
                capture_output=True, check=True, timeout=100)
            result = json.loads(done.stdout.decode('utf-8-sig'))
            if not isinstance(result, dict): raise ValueError()
            return result
        except (OSError, ValueError, subprocess.SubprocessError):
            raise DriverStop('PRINT_DISPATCH_UNCERTAIN' if action == 'PRINT' else 'WORKER_ERROR') from None


def classify(state, profile):
    if (state.get('printer_query_succeeded') is not True or state.get('driver_query_succeeded') is not True or
            state.get('usb_query_succeeded') is not True or state.get('query_errors') or
            not isinstance(state.get('printers'), list) or not isinstance(state.get('drivers'), list)):
        raise DriverStop('WORKER_ERROR')
    devices = state.get('usb_devices')
    if devices == []: raise CustomerAction('RECONNECT_USB')
    if devices != [{'instance_sha256': profile['usb_instance_sha256'], 'status': 'OK'}]:
        raise DriverStop('PRINTER_NOT_BOUND')
    if state.get('spooler_status') != 'Running': raise DriverStop('WORKER_ERROR')
    if not state['printers'] and not state['drivers']: return 'MISSING'
    if not state['printers'] or not state['drivers']: raise DriverStop('PARTIAL_INSTALLATION')
    expected_port = profile.get('expected_port') or profile['queue'].get('PortName', 'USB001')
    if profile.get('allow_dynamic_usb_port', False):
        if state.get('printers') and isinstance(state['printers'], list) and len(state['printers']) > 0:
            p_port = str(state['printers'][0].get('PortName', '')).strip().upper()
            if re.fullmatch(r'USB[0-9]{3}', p_port):
                expected_port = p_port
    expected_queue = dict(profile['queue'], PortName=expected_port)
    expected = {'queue': expected_queue, 'expected_port': expected_port, 'usb_devices': devices}
    try:
        validate_installed_state(state, expected)
        if len([d for d in state['drivers'] if d.get('Name') == 'KV804' and
                d.get('PrinterEnvironment') == 'Windows x64']) != 1:
            raise inner.LabBlocked('DRIVER_ENVIRONMENT_CHANGED')
    except (inner.LabBlocked, KeyError, TypeError):
        raise DriverStop('PRINTER_NOT_BOUND') from None
    return 'READY'


def close_native_installer(ui, print_template, checkpoint):
    """Decline the vendor's test page, then close this owned installer only."""
    exe = ui.exe
    if not inner.same_image_processes(exe): return
    identity = ui.identity()
    deadline = time.monotonic() + 3
    dialogs = ui.dialogs()
    while not dialogs and time.monotonic() < deadline:
        checkpoint(allow_cancel=False)
        time.sleep(0.1)
        dialogs = ui.dialogs()
    if dialogs:
        if len(dialogs) != 1: raise DriverStop('UI_NOT_RECOGNIZED')
        template = copy.deepcopy(print_template)
        template['observed_dialog_handle'] = dialogs[0]['handle']
        try: validate_print_dialog(dialogs[0], template)
        except inner.LabBlocked: raise DriverStop('UI_NOT_RECOGNIZED') from None
        ui.verify_integrity()
        if ui.identity() != identity: raise DriverStop('UI_NOT_RECOGNIZED')
        window = ui.desktop.window(handle=dialogs[0]['handle']).wrapper_object()
        if window.process_id() != ui.pid or not ui.owned_by_main(window.handle):
            raise DriverStop('UI_NOT_RECOGNIZED')
        records = [ui.control_record(c) for c in window.children()]
        fresh = dict(dialogs[0], texts=[c['label'] for c in records if c['kind'] == 'Static' and c['label']],
                     buttons=[c for c in records if c['kind'] == 'Button' and c['visible']])
        try: validate_print_dialog(fresh, template)
        except inner.LabBlocked: raise DriverStop('UI_NOT_RECOGNIZED') from None
        buttons = [c for c in window.children() if c.control_id() == 7]
        if len(buttons) != 1: raise DriverStop('UI_NOT_RECOGNIZED')
        checkpoint(allow_cancel=False)
        ui.verify_integrity()
        if ui.identity() != identity or not ui.owned_by_main(window.handle):
            raise DriverStop('UI_NOT_RECOGNIZED')
        buttons[0].click()  # No ID 7: Windows bridge owns the one test-page request.
    if inner.same_image_processes(exe):
        deadline = time.monotonic() + 3
        while ui.dialogs() or not ui.snapshot().get('enabled'):
            checkpoint(allow_cancel=False)
            if time.monotonic() >= deadline: raise DriverStop('UI_NOT_RECOGNIZED')
            time.sleep(0.1)
            if not inner.same_image_processes(exe): return
        checkpoint(allow_cancel=False)
        ui.close_preinstall()  # Same pinned Cancel control, graceful exit, no force kill.


class LocalKV804Driver:
    def __init__(self, job, profile_path, checkpoint, event,
                 bridge=None, install_handler=None, attempt_root=None):
        self.job, self.checkpoint, self.event = job, checkpoint, event
        self.profile = load_profile(profile_path)
        self.bridge = bridge or WindowsBridge(self.profile)
        self.install_handler = install_handler or self._install_native
        self.ui = None
        self.uncertain_installer = False
        if (job.get('printer_type') != 'RECEIPT' or job.get('execution_mode') != 'windows_local' or
                job.get('connection') != {'local_worker_id': job.get('assigned_worker_id')} or
                not job.get('assigned_worker_id') or not re.fullmatch('job_[a-f0-9]{32}', job.get('job_id', ''))):
            raise DriverStop('PRINTER_NOT_BOUND')
        base = Path(attempt_root or Path(os.environ.get('LOCALAPPDATA', ROOT / 'runtime')) /
                    'KiotVietPrinterPoC/jobs')
        self.directory = base / job['job_id']
        self.evidence = {'job_id': job['job_id'], 'scope': 'worker_machine', 'actions': [],
                         'physical_print_verified': False, 'profile_sha256': inner.canonical_report_sha256(self.profile)}

    def connect(self):
        if sys.platform != 'win32' or struct.calcsize('P') != 8 or sys.getwindowsversion().build < 19041:
            raise DriverStop('WINDOWS_REQUIRED')
        if not inner.process_identity(os.getpid())['elevated']:
            raise CustomerAction('ADMIN_APPROVAL')

    def probe_app(self):
        # This adapter is a native helper. KHM UI is not needed for a verified Windows queue.
        return True

    def install_app(self):
        raise DriverStop('DRIVER_PAYLOAD_MISSING')

    def check_printer(self):
        self.checkpoint()
        state = self.bridge.request('PROBE')
        self.evidence['windows_before'] = state
        if classify(state, self.profile) == 'READY':
            self.evidence['actions'].append('existing_windows_install_verified')
            self._save()
            return True
        journal = self.directory / 'install.json'
        if self.job.get('driver_install_attempted') or journal.exists():
            raise DriverStop('DRIVER_FAILED')
        self.checkpoint()
        self.event('INSTALLING_DRIVER')
        self.evidence['actions'].append('install_driver_once')
        try:
            self.install_handler(state, journal)
        except CustomerAction: raise
        except (inner.LabBlocked, OSError, ValueError): raise DriverStop('DRIVER_FAILED') from None
        after = self.bridge.request('PROBE')
        self.evidence['windows_after_install'] = after
        if classify(after, self.profile) != 'READY': raise DriverStop('DRIVER_FAILED')
        self.event('CHECKING_PRINTER')
        self._save()
        return True

    def _install_native(self, before, journal):
        profile = json.loads((ROOT / 'config/kv804-inner-driver-profile.json').read_text(encoding='utf-8-sig'))
        try: inner.verify_payload(self.profile['inner_exe_path'], profile)
        except (OSError, inner.LabBlocked): raise DriverStop('DRIVER_PAYLOAD_MISSING') from None
        checkpoint = self.checkpoint
        class GuardedNative(inner.NativeInstaller):
            def click_control(self, control_id):
                checkpoint(allow_cancel=control_id != profile['controls']['cancel']['id'])
                super().click_control(control_id)
        if inner.same_image_processes(self.profile['inner_exe_path']):
            raise DriverStop('UI_NOT_RECOGNIZED')
        try:
            self.ui = GuardedNative(self.profile['inner_exe_path'], profile, launch=True)
        except Exception:
            # Constructor may have launched a native process before failing to
            # identify its window. Do not release this desktop as clean.
            self.uncertain_installer = True
            raise
        inspection = {'result': 'INNER_INSPECTION_READY', 'collected_at_utc': inner.utc_now(),
                      'profile_sha256': inner.sha256_file(ROOT / 'config/kv804-inner-driver-profile.json'),
                      'exe_sha256': profile['exe_sha256'], 'identity': self.ui.identity(), 'snapshot': self.ui.snapshot()}
        report = {'actions': [], 'physical_print_verified': False, 'print_action_dispatched': False}
        def read_state():
            checkpoint(allow_cancel=False)
            state = self.bridge.request('PROBE')
            if (state.get('usb_query_succeeded') is not True or
                    state.get('usb_devices') != before['usb_devices']):
                raise DriverStop('PRINTER_NOT_BOUND')
            return state
        try:
            inner.execute_install(self.ui, profile, inspection, inner.AttemptJournal(journal), report,
                                  state_reader=read_state)
            template = json.loads((ROOT / 'config/kv804-test-print-profile.json').read_text(encoding='utf-8-sig'))
            close_native_installer(self.ui, template, checkpoint)
            self.ui = None
        finally:
            self.evidence['inner_install'] = report
            self._save()

    def print_test(self):
        self.checkpoint()
        if classify(self.bridge.request('PROBE'), self.profile) != 'READY':
            raise DriverStop('PRINTER_NOT_BOUND')
        journal = inner.AttemptJournal(self.directory / 'print.json')
        try:
            journal.claim({'job_id': self.job['job_id'], 'profile_sha256': self.evidence['profile_sha256']})
        except inner.LabBlocked:
            raise DriverStop('PRINT_DISPATCH_UNCERTAIN') from None
        journal.update('PRINT_REQUEST_PLANNED', print_request_planned=True)
        self.evidence['print_request_planned'] = True
        self._save()
        try:
            # No loop around this call: timeouts retain the durable claim.
            self.checkpoint()
            reply = self.bridge.request('PRINT')
            self.evidence['print_response'] = reply
            if (reply.get('result') != 'WINDOWS_TEST_PAGE_ACCEPTED' or
                    type(reply.get('method_return_value')) is not int or reply['method_return_value'] != 0):
                raise DriverStop('PRINT_DISPATCH_UNCERTAIN')
            journal.update('WINDOWS_PRINT_ACCEPTED', print_request_returned=True)
            self.evidence['actions'].append('windows_print_test_page')
            self._save()
            return True
        except Exception:
            journal.update('PRINT_REVIEW_REQUIRED_NO_RETRY')
            self._save()
            raise

    def _save(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        temp = self.directory / 'evidence.tmp'
        temp.write_text(json.dumps(self.evidence, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temp, self.directory / 'evidence.json')

    def close(self):
        if self.uncertain_installer:
            raise DriverStop('UI_NOT_RECOGNIZED')
        if self.ui is not None:
            template = json.loads((ROOT / 'config/kv804-test-print-profile.json').read_text(encoding='utf-8-sig'))
            close_native_installer(self.ui, template, self.checkpoint)
            self.ui = None
