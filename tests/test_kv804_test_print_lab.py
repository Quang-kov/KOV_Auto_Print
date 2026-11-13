"""Dispatch, ownership, duplicate prevention and paper-confirmation contracts."""
import copy
import itertools
import json
import tempfile
import io
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import kv804_test_print_lab as lab
from scripts import kv804_inner_driver_lab as inner
from tests.test_kv804_inner_driver_lab import FakeUI, PROFILE

PRINT_PROFILE = json.loads((lab.ROOT / 'config/kv804-test-print-profile.json').read_text(encoding='utf-8-sig'))
DIALOG = json.loads((lab.ROOT / 'tests/fixtures/kv804-print-dialog-observed.json').read_text(encoding='utf-8-sig'))


def state():
    return {'printer_query_succeeded': True, 'driver_query_succeeded': True, 'usb_query_succeeded': True,
            'drivers': [{'Name': 'KV804'}], 'printers': [copy.deepcopy(PRINT_PROFILE['queue'])],
            'spooler_status': 'Running', 'usb_devices': copy.deepcopy(PRINT_PROFILE['usb_devices']),
            'query_errors': []}


class PrintUI(FakeUI):
    def __init__(self):
        super().__init__()
        self.profile = PROFILE
        self.process = copy.deepcopy(PRINT_PROFILE['identity'])
        for c in self.view['controls']:
            c['enabled'] = False
            if 'checked' in c: c['checked'] = 0 if c['id'] == 1018 else 1
        self.view['enabled'] = False
        self.current_dialogs = [copy.deepcopy(DIALOG)]
        self.print_calls = 0
        self.native_error = False

    def click_test_page(self, dialog, profile):
        lab.validate_live_ui(self, profile)
        self.print_calls += 1
        if self.native_error: raise OSError('uncertain native dispatch')
        self.current_dialogs = []


class PrintLabTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'print.json'
        self.journal = lab.PrintJournal(self.path)
        self.profile = copy.deepcopy(PRINT_PROFILE)
        self.ui = PrintUI()
        self.report = {'actions': [], 'result': 'TEST_PRINT_BLOCKED', 'print_click_planned': False,
                       'print_click_returned': False, 'print_action_dispatched': False,
                       'physical_print_verified': False}

    def execute(self, states=None, jobs=None):
        reader = iter(states) if states else None
        job_reader = iter(jobs) if jobs else None
        ticks = itertools.count(step=10)
        lab.execute_print(self.ui, self.profile, self.journal, self.report,
            state_reader=(lambda: next(reader)) if reader else state,
            jobs_reader=(lambda _: next(job_reader)) if job_reader else
                        (lambda _: {'query_succeeded': True, 'jobs': []}),
            clock=lambda: next(ticks), pause=lambda _: None)

    def test_readonly_check_accepts_disabled_main_with_owned_modal(self):
        lab.check_ready(self.ui, self.profile, self.report, state,
                        lambda _: {'query_succeeded': True, 'jobs': []})
        self.assertEqual(self.report['result'], lab.READY)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.ui.print_calls, 0)

    def test_single_yes_request_waits_for_customer_even_if_job_disappears(self):
        self.execute()
        self.assertEqual(self.ui.print_calls, 1)
        self.assertEqual(self.report['result'], lab.WAITING)
        self.assertTrue(self.report['print_action_dispatched'])
        self.assertFalse(self.report['print_job_seen'])
        self.assertFalse(self.report['physical_print_verified'])
        self.assertEqual(inner.read_journal(self.path)['stage'], 'AWAITING_CUSTOMER_CONFIRMATION')

    def test_job_seen_is_not_paper_confirmation(self):
        self.execute(jobs=[{'query_succeeded': True, 'jobs': []}]*2 +
                     [{'query_succeeded': True, 'jobs': [{'ID': 9, 'JobStatus': 'Printing'}]}])
        self.assertTrue(self.report['print_job_seen'])
        self.assertFalse(self.report['physical_print_verified'])

    def test_repeat_print_is_blocked_before_input(self):
        self.execute()
        original = self.path.read_bytes()
        with self.assertRaisesRegex(lab.LabBlocked, 'PREVIOUS_PRINT'):
            self.execute()
        self.assertEqual(self.ui.print_calls, 1)
        self.assertEqual(self.path.read_bytes(), original)

    def test_claim_is_exclusive_and_persistent(self):
        self.journal.claim_print(self.profile)
        with self.assertRaises(lab.LabBlocked):
            lab.PrintJournal(self.path).claim_print(self.profile)

    def test_native_timeout_preserves_uncertain_dispatch_without_retry(self):
        self.ui.native_error = True
        with self.assertRaises(OSError): self.execute()
        self.assertTrue(self.report['print_click_planned'])
        self.assertIsNone(self.report['print_action_dispatched'])
        self.assertEqual(self.report['dispatch_outcome'], 'UNKNOWN')
        self.assertEqual(inner.read_journal(self.path)['stage'], 'PRINT_REVIEW_REQUIRED_NO_RETRY')
        self.assertIn('pending_dialogs_at_failure', self.report)
        with self.assertRaises(lab.LabBlocked): self.execute()
        self.assertEqual(self.ui.print_calls, 1)

    def test_windows_binding_queries_and_readiness_block_before_print(self):
        changes = [lambda s: s.update(printer_query_succeeded=False),
                   lambda s: s.update(driver_query_succeeded=False),
                   lambda s: s.update(usb_query_succeeded=False),
                   lambda s: s.update(spooler_status='Stopped'),
                   lambda s: s.update(query_errors=['QUERY_FAILED']),
                   lambda s: s.update(drivers=[]), lambda s: s.update(printers=[]),
                   lambda s: s['printers'][0].update(PortName='USB002'),
                   lambda s: s['printers'][0].update(DriverName='Other'),
                   lambda s: s['printers'][0].update(Name='Other'),
                   lambda s: s['printers'][0].update(PrinterStatus=4),
                   lambda s: s['usb_devices'][0].update(status='Error'),
                   lambda s: s['usb_devices'][0].update(instance_sha256='b'*64),
                   lambda s: s['printers'].append(copy.deepcopy(s['printers'][0]))]
        for change in changes:
            current = state()
            change(current)
            with self.subTest(change=change), self.assertRaises(lab.LabBlocked):
                self.execute(states=[current])
            self.assertFalse(self.path.exists())
        self.assertEqual(self.ui.print_calls, 0)

    def test_changed_binding_on_second_read_blocks_with_claim_retained(self):
        after = state()
        after['printers'][0]['PortName'] = 'USB002'
        with self.assertRaises(lab.LabBlocked): self.execute(states=[state(), after])
        self.assertEqual(self.ui.print_calls, 0)
        self.assertEqual(inner.read_journal(self.path)['stage'], 'PRINT_REVIEW_REQUIRED_NO_RETRY')
        self.assertFalse(inner.read_journal(self.path)['print_click_planned'])

    def test_busy_or_unreadable_job_queue_blocks(self):
        for jobs in [{'query_succeeded': False, 'jobs': []},
                     {'query_succeeded': True, 'jobs': [{'ID': 1}]}]:
            with self.subTest(jobs=jobs), self.assertRaises(lab.LabBlocked):
                self.execute(jobs=[jobs])
        self.assertFalse(self.path.exists())
        self.assertEqual(self.ui.print_calls, 0)

    def test_process_elevation_integrity_or_selection_changes_block(self):
        for field in ['process', 'admin', 'integrity_ok', 'view']:
            self.ui = PrintUI()
            if field == 'process': self.ui.process['creation_filetime'] += 1
            elif field == 'view':
                next(c for c in self.ui.view['controls'] if c['id'] == 1018)['checked'] = 1
            else: setattr(self.ui, field, False)
            with self.subTest(field=field), self.assertRaises(lab.LabBlocked): self.execute()
            self.assertEqual(self.ui.print_calls, 0)

    def test_missing_or_multiple_dialogs_block(self):
        for dialogs in [[], [copy.deepcopy(DIALOG)]*2]:
            self.ui.current_dialogs = dialogs
            with self.assertRaises(lab.LabBlocked): self.execute()
        self.assertFalse(self.path.exists())

    def test_dialog_owner_message_title_buttons_and_handle_are_pinned(self):
        changes = [lambda d: d.update(owned=False), lambda d: d.update(window_class='Other'),
                   lambda d: d.update(handle=123), lambda d: d.update(title='Other'),
                   lambda d: d.update(texts=['Install now?']),
                   lambda d: d['buttons'][0].update(id=1),
                   lambda d: d['buttons'][0].update(label='Install'),
                   lambda d: d['buttons'][0].update(enabled=False),
                   lambda d: d['buttons'][0].update(visible=False),
                   lambda d: d['buttons'][0].update(kind='CheckBox'),
                   lambda d: d['buttons'].pop()]
        for change in changes:
            dialog = copy.deepcopy(DIALOG)
            change(dialog)
            with self.subTest(change=change), self.assertRaises(lab.LabBlocked):
                lab.validate_print_dialog(dialog, self.profile)

    def test_post_print_telemetry_failure_keeps_request_and_requires_review(self):
        self.execute(jobs=[{'query_succeeded': True, 'jobs': []}]*2 +
                     [{'query_succeeded': False, 'jobs': []}])
        self.assertEqual(self.ui.print_calls, 1)
        self.assertEqual(self.report['result'], 'TEST_PAGE_REQUEST_SENT_REVIEW_REQUIRED')
        self.assertTrue(self.report['print_click_returned'])

    def test_post_print_binding_change_never_triggers_retry(self):
        after = state()
        after['usb_devices'] = []
        self.execute(states=[state(), state(), after])
        self.assertEqual(self.report['result'], 'TEST_PAGE_REQUEST_SENT_REVIEW_REQUIRED')
        self.assertEqual(self.ui.print_calls, 1)

    def test_printing_queue_after_click_does_not_require_idle_status(self):
        after = state()
        after['printers'][0]['PrinterStatus'] = 2
        self.execute(states=[state(), state(), after])
        self.assertEqual(self.report['result'], lab.WAITING)

    def test_ok_confirmation_is_explicit_operator_report_only(self):
        self.execute()
        result = {}
        lab.confirm_paper(self.path, self.profile, 'OK', result)
        self.assertTrue(result['physical_print_verified'])
        self.assertEqual(result['result'], 'PHYSICAL_PRINT_CONFIRMED_BY_CUSTOMER')
        self.assertEqual(result['confirmation_source'], 'operator_recorded_customer_response')
        self.assertEqual(self.ui.print_calls, 1)
        with self.assertRaises(lab.LabBlocked): lab.confirm_paper(self.path, self.profile, 'OK', {})

    def test_no_paper_and_wrong_output_need_human_and_do_not_retry(self):
        for answer in ['NO_PAPER', 'WRONG_OUTPUT']:
            self.path = Path(self.tmp.name) / (answer+'.json')
            self.journal = lab.PrintJournal(self.path)
            self.ui = PrintUI()
            self.execute()
            result = {}
            lab.confirm_paper(self.path, self.profile, answer, result)
            self.assertEqual(result['result'], 'PRINT_FAILED_NEEDS_HUMAN')
            self.assertFalse(result['physical_print_verified'])
            with self.assertRaises(lab.LabBlocked): self.execute()

    def test_no_answer_missing_attempt_and_uncertain_attempt_cannot_confirm(self):
        with self.assertRaisesRegex(lab.LabBlocked, 'CUSTOMER_RESULT_REQUIRED'):
            lab.confirm_paper(self.path, self.profile, None, {})
        with self.assertRaisesRegex(lab.LabBlocked, 'JOURNAL_MISSING'):
            lab.confirm_paper(self.path, self.profile, 'OK', {})
        self.ui.native_error = True
        with self.assertRaises(OSError): self.execute()
        with self.assertRaisesRegex(lab.LabBlocked, 'NOT_AWAITING'):
            lab.confirm_paper(self.path, self.profile, 'OK', {})

    def test_confirmation_lock_blocks_concurrent_writer(self):
        self.execute()
        self.path.with_suffix('.confirm.lock').write_text('existing')
        with self.assertRaisesRegex(lab.LabBlocked, 'CONFIRMATION_IN_PROGRESS'):
            lab.confirm_paper(self.path, self.profile, 'OK', {})

    def test_confirmation_binding_change_is_rejected(self):
        self.execute()
        other = copy.deepcopy(self.profile)
        other['queue']['PortName'] = 'USB002'
        with self.assertRaisesRegex(lab.LabBlocked, 'BINDING_MISMATCH'):
            lab.confirm_paper(self.path, other, 'OK', {})

    def test_confirmation_cannot_race_with_post_click_observation(self):
        calls = []
        def jobs_reader(_):
            calls.append(1)
            if len(calls) == 3:
                with self.assertRaisesRegex(lab.LabBlocked, 'NOT_AWAITING'):
                    lab.confirm_paper(self.path, self.profile, 'OK', {})
            return {'query_succeeded': True, 'jobs': []}
        ticks = itertools.count(step=10)
        lab.execute_print(self.ui, self.profile, self.journal, self.report, state_reader=state,
                          jobs_reader=jobs_reader, clock=lambda: next(ticks), pause=lambda _: None)
        self.assertFalse(inner.read_journal(self.path)['physical_print_verified'])
        lab.confirm_paper(self.path, self.profile, 'OK', {})
        self.assertTrue(inner.read_journal(self.path)['physical_print_verified'])

    def test_report_collision_keeps_original_evidence(self):
        path = Path(self.tmp.name) / 'result.json'
        saved = lab.save_report(path, {'result': 'ORIGINAL'})
        next_saved = lab.save_report(path, {'result': 'NEXT'})
        self.assertNotEqual(saved, next_saved)
        self.assertEqual(json.loads(saved.read_text())['result'], 'ORIGINAL')
        self.assertEqual(json.loads(next_saved.read_text())['result'], 'NEXT')

    def test_install_report_and_journal_must_match_reviewed_success(self):
        evidence = {'runner_version': '0.1.11', 'profile_sha256': self.profile['previous_profile_sha256'],
                    'exe_sha256': self.profile['exe_sha256'], 'identity': self.profile['identity'],
                    'action': 'INSTALL', 'result': 'WINDOWS_KV804_DRIVER_AND_USB_QUEUE_VERIFIED_UNPRINTED',
                    'install_click_returned': True, 'print_action_dispatched': False}
        approved = dict(self.profile, approved_install_report_canonical_sha256=inner.canonical_report_sha256(evidence))
        journal = {'identity': approved['identity'], 'expected_port': 'USB001',
                   'install_click_planned': True, 'stage': 'WINDOWS_VERIFIED_UNPRINTED'}
        lab.validate_install_report(evidence, journal, approved)
        with self.assertRaises(lab.LabBlocked):
            lab.validate_install_report(dict(evidence, print_action_dispatched=True), journal, approved)
        for mutation in [{'stage': 'REVIEW_REQUIRED'}, {'expected_port': 'USB002'},
                         {'install_click_planned': False}, {'identity': {}}]:
            with self.assertRaises(lab.LabBlocked):
                lab.validate_install_report(evidence, dict(journal, **mutation), approved)


class NativePrintTests(unittest.TestCase):
    def native(self):
        ui = object.__new__(lab.NativePrintInstaller)
        fake = PrintUI()
        ui.profile, ui.pid = PROFILE, PRINT_PROFILE['identity']['pid']
        ui.verify_integrity = Mock()
        ui.identity = Mock(side_effect=fake.identity)
        ui.is_elevated = Mock(return_value=True)
        ui.snapshot = Mock(side_effect=fake.snapshot)
        ui.dialogs = Mock(side_effect=fake.dialogs)
        ui.owned_by_main = Mock(return_value=True)
        controls = []
        for record in [dict(kind='Static', label=DIALOG['texts'][0], visible=True, enabled=True, id=-1),
                       *DIALOG['buttons']]:
            control = Mock()
            control.record = copy.deepcopy(record)
            control.control_id.return_value = record['id']
            controls.append(control)
        ui.control_record = lambda c: copy.deepcopy(c.record)
        window = Mock()
        window.handle = DIALOG['handle']
        window.process_id.return_value = ui.pid
        window.children.return_value = controls
        ui.desktop = Mock()
        ui.desktop.window.return_value.wrapper_object.return_value = window
        return ui, controls, window

    def test_native_yes_id_six_is_clicked_once_no_other_button(self):
        ui, controls, _ = self.native()
        ui.click_test_page(DIALOG, PRINT_PROFILE)
        controls[1].click.assert_called_once_with()
        controls[2].click.assert_not_called()

    def test_native_foreign_process_owner_or_changed_button_blocks_input(self):
        for mutation in ['pid', 'owner', 'label', 'enable', 'duplicate', 'message']:
            ui, controls, window = self.native()
            if mutation == 'pid': window.process_id.return_value += 1
            elif mutation == 'owner': ui.owned_by_main.return_value = False
            elif mutation == 'label': controls[1].record['label'] = 'Install'
            elif mutation == 'enable': controls[1].record['enabled'] = False
            elif mutation == 'duplicate': window.children.return_value = controls+[controls[1]]
            else: controls[0].record['label'] = 'Other question'
            with self.subTest(mutation=mutation), self.assertRaises(lab.LabBlocked):
                ui.click_test_page(DIALOG, PRINT_PROFILE)
            for c in controls: c.click.assert_not_called()

    def test_jobs_reader_does_not_collect_document_or_user_names(self):
        completed = Mock(stdout=b'[]')
        with patch.object(lab.subprocess, 'run', return_value=completed) as run:
            result = lab.collect_print_jobs("KV804'example")
        self.assertTrue(result['query_succeeded'])
        command = run.call_args.args[0][-1]
        self.assertIn("KV804''example", command)
        self.assertNotIn('DocumentName', command)
        self.assertNotIn('UserName', command)

    def test_jobs_query_error_is_not_empty_queue_success(self):
        with patch.object(lab.subprocess, 'run', side_effect=OSError):
            self.assertFalse(lab.collect_print_jobs('KV804')['query_succeeded'])


class WindowsEncodingRegressionTests(unittest.TestCase):
    def test_multilingual_profile_reads_under_emulated_cp1252_default(self):
        original = Path.read_text
        calls = []
        def windows_default(path, encoding=None, errors=None):
            calls.append(encoding)
            return original(path, encoding=encoding or 'cp1252', errors=errors)
        source = lab.ROOT / 'config/kv804-inner-driver-profile.json'
        with self.assertRaises(UnicodeDecodeError):
            source.read_bytes().decode('cp1252')
        with patch.object(Path, 'read_text', windows_default):
            data = lab.read_json_utf8(source)
        self.assertEqual(data['controls']['model']['labels'], ['KV804'])
        self.assertEqual(calls, ['utf-8-sig'])
        with tempfile.TemporaryDirectory() as folder:
            bom = Path(folder) / 'bom.json'
            bom.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8-sig')
            self.assertEqual(lab.read_json_utf8(bom), data)

    def test_config_failure_writes_json_instead_of_uncaught_traceback(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'config').mkdir()
            (root / 'config/kv804-test-print-profile.json').write_text('{invalid', encoding='utf-8')
            output = root / 'check.json'
            args = ['lab', '--action', 'CHECK', '--install-evidence', 'unused', '--output', str(output)]
            with patch.object(lab, 'ROOT', root), patch.object(lab.sys, 'argv', args), \
                 patch('sys.stdout', new_callable=io.StringIO), patch.object(lab, 'NativePrintInstaller') as native:
                self.assertEqual(lab.main(), 3)
            native.assert_not_called()
            report = lab.read_json_utf8(output)
            self.assertEqual(report['error_type'], 'JSONDecodeError')
            self.assertEqual(report['result'], 'TEST_PRINT_BLOCKED')
            self.assertFalse(report['print_click_planned'])


if __name__ == '__main__': unittest.main()
