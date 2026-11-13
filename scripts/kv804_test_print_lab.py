"""One test-page request from the reviewed, still-open KV804 success dialog.

CHECK is read-only. PRINT never launches/reinstalls or retries. CONFIRM records
an operator-reported customer response; queue telemetry alone cannot verify paper.
"""
import argparse
import json
import os
import platform
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

from scripts import kv804_inner_driver_lab as inner
from scripts.kv804_windows_verification import collect_windows_state

ROOT = inner.ROOT
require, LabBlocked = inner.require, inner.LabBlocked
READY = "KV804_TEST_PRINT_READY"
WAITING = "TEST_PAGE_REQUEST_SENT_AWAITING_CUSTOMER_CONFIRMATION"


def read_json_utf8(path):
    # Windows default encodings (e.g. cp1252) cannot decode multilingual profiles.
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def validate_install_report(evidence, install_journal, profile):
    require(inner.canonical_report_sha256(evidence) ==
            profile['approved_install_report_canonical_sha256'], 'INSTALL_REPORT_NOT_REVIEWED')
    require(evidence.get('runner_version') == profile['previous_runner_version'] and
            evidence.get('profile_sha256') == profile['previous_profile_sha256'] and
            evidence.get('exe_sha256') == profile['exe_sha256'] and
            evidence.get('identity') == profile['identity'] and
            evidence.get('action') == 'INSTALL' and
            evidence.get('result') == 'WINDOWS_KV804_DRIVER_AND_USB_QUEUE_VERIFIED_UNPRINTED' and
            evidence.get('install_click_returned') is True and
            evidence.get('print_action_dispatched') is False, 'INSTALL_REPORT_NOT_SUCCESSFUL_UNPRINTED')
    require(install_journal.get('identity') == profile['identity'] and
            install_journal.get('expected_port') == profile['expected_port'] and
            install_journal.get('install_click_planned') is True and
            install_journal.get('stage') == 'WINDOWS_VERIFIED_UNPRINTED',
            'INSTALL_JOURNAL_NOT_VERIFIED_UNPRINTED')


def validate_print_dialog(dialog, profile):
    spec = profile['dialog']
    require(dialog.get('owned') is True and dialog.get('window_class') == spec['window_class'],
            'PRINT_DIALOG_NOT_OWNED')
    require(dialog.get('handle') == profile['observed_dialog_handle'] and
            dialog.get('title') in spec['titles'], 'PRINT_DIALOG_IDENTITY_CHANGED')
    require(dialog.get('texts') == spec['texts'], 'PRINT_DIALOG_MESSAGE_CHANGED')
    buttons = dialog.get('buttons', [])
    require(len(buttons) == len(spec['buttons']), 'PRINT_DIALOG_BUTTONS_CHANGED')
    for wanted in spec['buttons']:
        matches = [b for b in buttons if b.get('id') == wanted['id']]
        require(len(matches) == 1, 'PRINT_DIALOG_BUTTON_ID_CHANGED')
        b = matches[0]
        require(b.get('kind') == wanted['kind'] and inner.label_key(b.get('label', '')) in
                [inner.label_key(x) for x in wanted['labels']] and
                b.get('visible') is True and b.get('enabled') is True,
                'PRINT_DIALOG_BUTTON_NOT_CLICKABLE')


def validate_installed_state(state, profile, require_ready=True):
    require(not state.get('query_errors') and
            inner.verify_usb_install(state, profile['expected_port'])['result'] ==
            'WINDOWS_KV804_DRIVER_AND_USB_QUEUE_VERIFIED_UNPRINTED',
            'CURRENT_WINDOWS_INSTALLATION_NOT_VERIFIED')
    require(state.get('usb_query_succeeded') is True and
            state.get('usb_devices') == profile['usb_devices'], 'CURRENT_USB_DEVICE_CHANGED')
    queues = state['printers']
    require(len(queues) == 1 and all(queues[0].get(k) == profile['queue'][k]
            for k in ('Name', 'DriverName', 'PortName')), 'CURRENT_QUEUE_BINDING_CHANGED')
    if require_ready:
        require(type(queues[0].get('PrinterStatus')) is int and queues[0]['PrinterStatus'] == 0,
                'CURRENT_QUEUE_NOT_READY')


def validate_live_ui(ui, profile):
    ui.verify_integrity()
    require(ui.identity() == profile['identity'] and ui.is_elevated(),
            'PRINT_INSTALLER_IDENTITY_OR_ELEVATION_CHANGED')
    view = ui.snapshot()
    controls = inner.validate_snapshot(view, ui.profile, allow_disabled=True)
    require(all(controls[k]['checked'] == 1 for k in ('os', 'connection', 'model')) and
            controls['default_printer']['checked'] == 0, 'PRINT_SELECTIONS_CHANGED')
    dialogs = ui.dialogs()
    require(len(dialogs) == 1, 'PRINT_DIALOG_MISSING_OR_AMBIGUOUS')
    validate_print_dialog(dialogs[0], profile)
    return view, dialogs[0]


def collect_print_jobs(queue_name):
    # Queue name is passed as quoted PowerShell data. Do not collect document/user names.
    quoted = queue_name.replace("'", "''")
    command = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
               "$ErrorActionPreference='Stop'; "
               f"$jobs=@(Get-PrintJob -PrinterName '{quoted}' -ErrorAction Stop | "
               "Select-Object ID,JobStatus,Size,TotalPages,PagesPrinted); "
               "ConvertTo-Json -InputObject $jobs -Compress")
    try:
        r = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
                           capture_output=True, check=True, timeout=20)
        jobs = json.loads(r.stdout.decode('utf-8-sig'))
        require(isinstance(jobs, list), 'PRINT_JOB_QUERY_FORMAT_INVALID')
        return {'query_succeeded': True, 'jobs': jobs, 'collected_at_utc': inner.utc_now()}
    except (OSError, subprocess.SubprocessError, ValueError, LabBlocked) as exc:
        return {'query_succeeded': False, 'jobs': [], 'error_type': type(exc).__name__}


def check_ready(ui, profile, report, state_reader, jobs_reader):
    report['windows_before'] = state_reader()
    validate_installed_state(report['windows_before'], profile)
    report['jobs_before'] = jobs_reader(profile['queue']['Name'])
    require(report['jobs_before'].get('query_succeeded') is True, 'PRINT_JOB_QUERY_FAILED')
    require(report['jobs_before'].get('jobs') == [], 'QUEUE_ALREADY_HAS_JOBS_REVIEW_REQUIRED')
    view, dialog = validate_live_ui(ui, profile)
    report.update(snapshot_before=view, pending_dialogs_before=[dialog], result=READY)
    return dialog


class PrintJournal(inner.AttemptJournal):
    def claim_print(self, profile):
        # O_EXCL prevents concurrent or repeated PRINT across project versions.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record = {'created_at_utc': inner.utc_now(), 'stage': 'CLAIMED_BEFORE_PRINT',
                  'approved_install_report_canonical_sha256': profile['approved_install_report_canonical_sha256'],
                  'identity': profile['identity'], 'queue': profile['queue'],
                  'usb_devices': profile['usb_devices'], 'print_click_planned': False,
                  'print_click_returned': False, 'physical_print_verified': False}
        try:
            with self.path.open('x', encoding='utf-8') as stream:
                json.dump(record, stream, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            raise LabBlocked('PREVIOUS_PRINT_ATTEMPT_REVIEW_REQUIRED_NO_RETRY')
        self.record = record


def execute_print(ui, profile, journal, report, state_reader=collect_windows_state,
                  jobs_reader=collect_print_jobs, clock=time.monotonic, pause=time.sleep):
    require(not journal.path.exists(), 'PREVIOUS_PRINT_ATTEMPT_REVIEW_REQUIRED_NO_RETRY')
    check_ready(ui, profile, report, state_reader, jobs_reader)
    journal.claim_print(profile)
    report['attempt_claimed'] = True
    try:
        # Re-read binding, empty queue, ownership and all selections after obtaining the claim.
        dialog = check_ready(ui, profile, report, state_reader, jobs_reader)
        report['result'] = 'TEST_PRINT_BLOCKED'
        journal.update('PRINT_CLICK_PLANNED', print_click_planned=True)
        report['print_click_planned'] = True
        report['dispatch_outcome'] = 'UNKNOWN'
        report['print_action_dispatched'] = None
        # The adapter performs one final identity/dialog/control check before native input.
        ui.click_test_page(dialog, profile)
        report.update(print_click_returned=True, print_action_dispatched=True,
                      dispatch_outcome='NATIVE_CLICK_RETURNED')
        report['actions'].append('request_test_page_yes_id_6')
        journal.update('PRINT_CLICK_RETURNED_OBSERVING', print_click_returned=True,
                       print_action_dispatched=True)
        report['result'] = WAITING
        report['pending_dialogs_after'] = ui.dialogs()
        report['windows_after'] = state_reader()
        try:
            validate_installed_state(report['windows_after'], profile, require_ready=False)
        except LabBlocked as exc:
            report['post_print_review_reason'] = str(exc)
            report['result'] = 'TEST_PAGE_REQUEST_SENT_REVIEW_REQUIRED'
        if report['pending_dialogs_after']:
            report['post_print_review_reason'] = 'DIALOG_AFTER_PRINT_REQUIRES_REVIEW'
            report['result'] = 'TEST_PAGE_REQUEST_SENT_REVIEW_REQUIRED'
        samples = []
        deadline = clock() + 5
        while True:
            sample = jobs_reader(profile['queue']['Name'])
            samples.append(sample)
            if sample.get('query_succeeded') is not True or sample.get('jobs') or clock() >= deadline:
                break
            pause(0.5)
        report['print_job_observations'] = samples
        report['print_job_seen'] = any(s.get('query_succeeded') and s.get('jobs') for s in samples)
        report['print_job_query_succeeded'] = all(s.get('query_succeeded') is True for s in samples)
        # A fast job can disappear before observation. Neither absence nor removal verifies paper.
        if not report['print_job_query_succeeded']:
            report['result'] = 'TEST_PAGE_REQUEST_SENT_REVIEW_REQUIRED'
            report['post_print_review_reason'] = 'POST_PRINT_JOB_QUERY_FAILED'
        journal.update('AWAITING_CUSTOMER_CONFIRMATION', print_result=report['result'])
    except Exception as exc:
        report['result'] = 'TEST_PRINT_BLOCKED'
        journal.update('PRINT_REVIEW_REQUIRED_NO_RETRY', reason=str(exc) if isinstance(exc, LabBlocked)
                       else type(exc).__name__)
        try:
            report['pending_dialogs_at_failure'] = ui.dialogs()
            report['snapshot_at_failure'] = ui.snapshot()
        except Exception as snapshot_error:
            report['failure_snapshot_error_type'] = type(snapshot_error).__name__
        raise


class NativePrintInstaller(inner.NativeInstaller):
    def click_test_page(self, dialog, profile):
        _, current = validate_live_ui(self, profile)
        require(current['handle'] == dialog['handle'], 'PRINT_DIALOG_CHANGED_BEFORE_CLICK')
        window = self.desktop.window(handle=current['handle']).wrapper_object()
        require(window.process_id() == self.pid and self.owned_by_main(window.handle),
                'PRINT_DIALOG_FOREIGN_PROCESS_OR_OWNER')
        controls = [self.control_record(c) for c in window.children()]
        fresh = dict(current, texts=[c['label'] for c in controls if c['kind'] == 'Static' and c['label']],
                     buttons=[c for c in controls if c['kind'] == 'Button' and c['visible']])
        validate_print_dialog(fresh, profile)
        yes = [c for c in window.children() if c.control_id() == 6]
        require(len(yes) == 1 and self.control_record(yes[0]) ==
                next(b for b in fresh['buttons'] if b['id'] == 6), 'PRINT_YES_CHANGED_BEFORE_CLICK')
        yes[0].click()


def confirm_paper(journal_path, profile, answer, report):
    require(answer in ('OK', 'NO_PAPER', 'WRONG_OUTPUT'), 'CUSTOMER_RESULT_REQUIRED')
    require(Path(journal_path).is_file(), 'PRINT_ATTEMPT_JOURNAL_MISSING')
    lock = Path(journal_path).with_suffix('.confirm.lock')
    try:
        with lock.open('x', encoding='utf-8') as stream:
            stream.write(inner.utc_now())
    except FileExistsError:
        raise LabBlocked('PRINT_CONFIRMATION_IN_PROGRESS_OR_REVIEW_REQUIRED')
    try:
        record = inner.read_journal(journal_path)
        require(record.get('approved_install_report_canonical_sha256') ==
                profile['approved_install_report_canonical_sha256'] and
                record.get('identity') == profile['identity'] and record.get('queue') == profile['queue'] and
                record.get('usb_devices') == profile['usb_devices'], 'PRINT_JOURNAL_BINDING_MISMATCH')
        require(record.get('stage') == 'AWAITING_CUSTOMER_CONFIRMATION' and
                record.get('print_click_planned') is True and record.get('print_click_returned') is True,
                'PRINT_NOT_AWAITING_CONFIRMATION')
        fields = {'customer_result': answer, 'confirmation_source': 'operator_recorded_customer_response',
                  'physical_print_verified': answer == 'OK', 'confirmed_at_utc': inner.utc_now()}
        result = 'PHYSICAL_PRINT_CONFIRMED_BY_CUSTOMER' if answer == 'OK' else 'PRINT_FAILED_NEEDS_HUMAN'
        journal = PrintJournal(journal_path)
        journal.record = record
        journal.update('CUSTOMER_CONFIRMED' if answer == 'OK' else 'CUSTOMER_REPORTED_PRINT_FAILURE',
                       result=result, **fields)
        report.update(result=result, confirmed_print_attempt={
            'identity': record['identity'], 'queue': record['queue'],
            'print_click_planned': record['print_click_planned'],
            'print_click_returned': record['print_click_returned'],
            'created_at_utc': record['created_at_utc']}, **fields)
    finally:
        lock.unlink(missing_ok=True)


def save_report(output, report):
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            with output.open('x', encoding='utf-8') as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            return output
        except FileExistsError:
            output = output.with_name(output.stem + '-' + uuid.uuid4().hex[:12] + output.suffix)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--action', choices=['CHECK', 'PRINT', 'CONFIRM'], required=True)
    parser.add_argument('--install-evidence', required=True)
    parser.add_argument('--confirm-lab', default='')
    parser.add_argument('--customer-result', choices=['OK', 'NO_PAPER', 'WRONG_OUTPUT'])
    parser.add_argument('--exe-path')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    profile_path = ROOT / 'config/kv804-test-print-profile.json'
    base = Path(os.environ.get('LOCALAPPDATA', str(ROOT / 'runtime'))) / 'KiotVietPrinterPoC/lab-attempts'
    journal_path = base / 'kv804-inner-test-print.json'
    report = {'runner_version': '0.1.12.1', 'action': args.action, 'collected_at_utc': inner.utc_now(),
              'profile_sha256': None, 'actions': [], 'attempt_claimed': False,
              'print_click_planned': False, 'print_click_returned': False, 'print_action_dispatched': False,
              'physical_print_verified': False, 'result': 'TEST_PRINT_BLOCKED'}
    code = 3
    try:
        # Include config loading in error handling so an invalid file yields JSON evidence.
        profile = read_json_utf8(profile_path)
        install_profile = read_json_utf8(ROOT / 'config/kv804-inner-driver-profile.json')
        report['profile_sha256'] = inner.sha256_file(profile_path)
        require(sys.platform == 'win32', 'WINDOWS_REQUIRED')
        require(struct.calcsize('P') == 8 and platform.machine().lower() in ('amd64', 'x86_64') and
                sys.getwindowsversion().build >= 19041 and sys.getwindowsversion().product_type == 1,
                'WINDOWS_11_X64_REQUIRED')
        require(inner.sha256_file(ROOT / 'config/kv804-inner-driver-profile.json') ==
                profile['previous_profile_sha256'], 'REVIEWED_INSTALLER_PROFILE_CHANGED')
        evidence = read_json_utf8(args.install_evidence)
        validate_install_report(evidence, inner.read_journal(base / 'kv804-inner-install.json'), profile)
        report.update(install_report_verified=True, expected_port=profile['expected_port'], queue=profile['queue'],
                      identity=profile['identity'], previous_print_attempt_present=journal_path.exists())
        if args.action == 'CONFIRM':
            require(args.confirm_lab == 'CONFIRM-KV804-PAPER-LAB', 'CONFIRMATION_PHRASE_MISMATCH')
            confirm_paper(journal_path, profile, args.customer_result, report)
        else:
            if args.action == 'PRINT':
                require(args.confirm_lab == 'PRINT-KV804-TEST-PAGE-LAB', 'PRINT_CONFIRMATION_MISMATCH')
                require(not journal_path.exists(), 'PREVIOUS_PRINT_ATTEMPT_REVIEW_REQUIRED_NO_RETRY')
            # Never launch a new installer if the reviewed process/dialog has closed.
            ui = NativePrintInstaller(args.exe_path or install_profile['default_exe_path'], install_profile, launch=False)
            if args.action == 'CHECK':
                check_ready(ui, profile, report, collect_windows_state, collect_print_jobs)
                if journal_path.exists():
                    report['result'] = 'PREVIOUS_PRINT_ATTEMPT_REVIEW_REQUIRED_NO_RETRY'
            else:
                execute_print(ui, profile, PrintJournal(journal_path), report)
        code = 0
    except LabBlocked as exc:
        report.update(result='TEST_PRINT_BLOCKED', reason=str(exc))
    except Exception as exc:
        report.update(result='TEST_PRINT_BLOCKED', reason='UNEXPECTED_ERROR_REVIEW_REQUIRED', error_type=type(exc).__name__)
    finally:
        output = save_report(args.output, report)
        print('KV804 test-print evidence written:', output)
        print('Result:', report['result'])
        if report.get('reason'): print('Reason:', report['reason'])
    return code


if __name__ == '__main__':
    raise SystemExit(main())
