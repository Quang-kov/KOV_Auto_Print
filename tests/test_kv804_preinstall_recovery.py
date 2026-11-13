"""Recovery and native acknowledgement regressions using observed Windows dialog."""
import copy
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from scripts import kv804_inner_driver_lab as lab
from tests.test_kv804_inner_driver_lab import PROFILE, FakeUI, baseline, installed, probe


def recovery_fixture():
    ui = FakeUI()
    identity = ui.identity()
    stamp = dt.datetime.now(dt.timezone.utc)
    evidence = {
        'runner_version': '0.1.10', 'action': 'INSTALL', 'result': 'INNER_LAB_BLOCKED',
        'reason': 'CONTROL_DISABLED:usb_probe', 'collected_at_utc': stamp.isoformat(),
        'profile_sha256': 'b' * 64, 'exe_sha256': PROFILE['exe_sha256'],
        'identity': identity, 'attempt_claimed': True, 'install_click_planned': False,
        'install_click_returned': False, 'actions': ['select:model', 'check_usb_port', 'acknowledge_usb_probe'],
        'windows_before': baseline(), 'usb_probe_dialogs': [probe()],
    }
    approved = {
        'approved_report_canonical_sha256': lab.canonical_report_sha256(evidence),
        'previous_runner_version': '0.1.10', 'failure_reason': 'CONTROL_DISABLED:usb_probe',
        'previous_actions': evidence['actions'], 'previous_profile_sha256': evidence['profile_sha256'], 'exe_sha256': PROFILE['exe_sha256'],
        'identity': identity, 'usb_instance_sha256': 'a' * 64, 'expected_port': 'USB001',
    }
    journal = {
        'created_at_utc': (stamp + dt.timedelta(seconds=3)).isoformat(), 'identity': identity,
        'stage': 'REVIEW_REQUIRED', 'reason': 'CONTROL_DISABLED:usb_probe',
        'install_click_planned': False,
    }
    for c in ui.view['controls']:
        if 'checked' in c:
            c['checked'] = 0 if c['id'] == 1018 else 1
    ui.current_dialogs = [probe()]
    ui.view['enabled'] = False
    original_ack = ui.acknowledge_probe
    def acknowledge(dialog, port):
        original_ack(dialog, port)
        ui.view['enabled'] = True
    ui.acknowledge_probe = acknowledge
    return evidence, approved, journal, ui


class ProbeRuntimeRegressionTests(unittest.TestCase):
    def test_exact_recorded_dialog_with_ok_id_two_is_accepted(self):
        self.assertEqual(lab.parse_probe_dialog(probe(), PROFILE), 'USB001')

    def test_other_id_label_type_visibility_owner_title_message_are_rejected(self):
        changes = [lambda d: d['buttons'][0].update(id=1),
                   lambda d: d['buttons'][0].update(label='Cancel'),
                   lambda d: d['buttons'][0].update(kind='CheckBox'),
                   lambda d: d['buttons'][0].update(visible=False),
                   lambda d: d['buttons'][0].update(enabled=False),
                   lambda d: d.update(owned=False),
                   lambda d: d.update(title='Other program'),
                   lambda d: d.update(texts=['USB001, please install now']),
                   lambda d: d.update(texts=["Your USB printer's Port is : USB001 ; USB002 ;"]),
                   lambda d: d['buttons'].append(copy.deepcopy(d['buttons'][0]))]
        for change in changes:
            dialog = probe()
            change(dialog)
            with self.subTest(dialog=dialog), self.assertRaises(lab.LabBlocked):
                lab.parse_probe_dialog(dialog, PROFILE)

    def native(self, record=None):
        ui = object.__new__(lab.NativeInstaller)
        ui.profile = PROFILE
        ui.pid = 123
        ui.verify_integrity = Mock()
        ui.is_elevated = Mock(return_value=True)
        ui.dialogs = Mock(return_value=[probe()])
        ui.owned_by_main = Mock(return_value=True)
        control = Mock()
        control.control_id.return_value = (record or probe()['buttons'][0])['id']
        ui.control_record = Mock(return_value=record or probe()['buttons'][0])
        window = Mock()
        window.children.return_value = [control]
        window.process_id.return_value = 123
        window.handle = probe()['handle']
        ui.desktop = Mock()
        ui.desktop.window.return_value.wrapper_object.return_value = window
        return ui, control, window

    def test_native_ack_actually_targets_observed_id_two_once(self):
        ui, control, _ = self.native()
        ui.acknowledge_probe(probe(), 'USB001')
        control.click.assert_called_once_with()
        ui.verify_integrity.assert_called_once_with()

    def test_native_wrong_control_or_foreign_process_never_clicks(self):
        for case in ('wrong_id', 'wrong_label', 'foreign_process', 'wrong_owner', 'port_changed'):
            ui, control, window = self.native()
            if case == 'wrong_id': control.control_id.return_value = 1
            if case == 'wrong_label': ui.control_record.return_value = dict(probe()['buttons'][0], label='Cancel')
            if case == 'foreign_process': window.process_id.return_value = 124
            if case == 'wrong_owner': ui.owned_by_main.return_value = False
            if case == 'port_changed':
                ui.dialogs.return_value = [dict(probe(), texts=["Your USB printer's Port is : USB002 ;"])]
            with self.subTest(case=case), self.assertRaises(lab.LabBlocked):
                ui.acknowledge_probe(probe(), 'USB001')
            control.click.assert_not_called()


class PreinstallRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'attempt.json'
        self.evidence, self.approved, self.journal, self.ui = recovery_fixture()
        self.path.write_text(json.dumps(self.journal))
        self.original = self.path.read_bytes()
        self.report = {'actions': [], 'install_click_planned': False, 'install_click_returned': False}

    def run_rearm(self, states=None, ui='default'):
        it = iter(states or [baseline(), baseline()])
        lab.rearm_preinstall_attempt(self.evidence, self.approved, PROFILE, self.path,
            self.ui if ui == 'default' else ui, self.report,
            state_reader=lambda: next(it), pause=lambda _: None)

    def assert_preserved(self):
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertFalse(list(self.path.parent.glob('*.preinstall-v010-*.json')))

    def test_reviewed_preinstall_failure_archived_and_only_known_popup_acknowledged(self):
        self.run_rearm()
        self.assertEqual(self.report['result'], 'INNER_PREINSTALL_ATTEMPT_ARCHIVED')
        self.assertEqual(self.report['actions'], ['acknowledge_existing_usb_probe', 'close_preinstall_window'])
        self.assertEqual(self.ui.clicks, [])
        archive = self.path.parent / self.report['archived_journal_name']
        self.assertEqual(archive.read_bytes(), self.original)
        self.assertFalse(self.path.exists())
        self.assertTrue(self.report['fresh_inspection_required'])
        self.assertFalse(self.report['install_click_planned'])
        self.assertFalse(self.path.with_suffix('.rearm.lock').exists())

    def test_disabled_used_probe_is_closed_for_a_fresh_lab_without_install_click(self):
        self.ui.current_dialogs = []
        self.ui.view['enabled'] = True
        for c in self.ui.view['controls']:
            if c['id'] == 1027: c['enabled'] = False
        self.run_rearm()
        self.assertTrue(self.report['previous_installer_closed'])
        self.assertEqual(self.report['actions'], ['close_preinstall_window'])
        self.assertEqual(self.ui.clicks, [])
        self.assertTrue(self.ui.closed)

    def test_cancel_not_closing_keeps_journal_for_review(self):
        self.ui.close_preinstall = Mock(side_effect=lab.LabBlocked('PREINSTALL_WINDOW_DID_NOT_CLOSE'))
        with self.assertRaisesRegex(lab.LabBlocked, 'DID_NOT_CLOSE'):
            self.run_rearm()
        self.assert_preserved()
        self.assertEqual(self.ui.clicks, [])

    def test_closed_installer_is_allowed_without_launching_or_clicking(self):
        self.run_rearm(ui=None)
        self.assertTrue(self.report['previous_installer_not_running'])
        self.assertEqual(self.report['actions'], [])

    def test_modified_or_unreviewed_report_never_releases_claim(self):
        self.evidence['install_click_planned'] = True
        with self.assertRaisesRegex(lab.LabBlocked, 'NOT_THE_REVIEWED'):
            self.run_rearm()
        self.assert_preserved()
        self.assertEqual(self.ui.current_dialogs, [probe()])

    def test_journal_planned_unknown_reason_other_identity_stage_or_time_stays_locked(self):
        for field, value in [('install_click_planned', True), ('install_click_planned', None),
                             ('stage', 'INSTALL_CLICK_RETURNED'), ('reason', 'OtherFailure'),
                             ('identity', dict(self.journal['identity'], pid=124)),
                             ('created_at_utc', '2020-01-01T00:00:00+00:00')]:
            changed = dict(self.journal, **{field: value})
            with self.subTest(field=field), self.assertRaises(lab.LabBlocked):
                lab.validate_preinstall_recovery(self.evidence, changed, self.approved, PROFILE)
        self.assert_preserved()

    def test_known_digest_does_not_override_install_dispatch_or_wrong_failure_guards(self):
        for field, value in [('install_click_planned', True), ('install_click_returned', True),
                             ('reason', 'INSTALL_OUTCOME_UNCONFIRMED_NO_RETRY'),
                             ('actions', ['select:model', 'check_usb_port', 'install_now'])]:
            changed = dict(self.evidence, **{field: value})
            approved = dict(self.approved, approved_report_canonical_sha256=lab.canonical_report_sha256(changed))
            with self.subTest(field=field), self.assertRaises(lab.LabBlocked):
                lab.validate_preinstall_recovery(changed, self.journal, approved, PROFILE)

    def test_existing_driver_query_error_or_changed_device_does_not_archive(self):
        changed_usb = baseline()
        changed_usb['usb_devices'][0]['instance_sha256'] = 'c' * 64
        for state in [installed(), dict(baseline(), driver_query_succeeded=False), changed_usb]:
            with self.subTest(state=state), self.assertRaises(lab.LabBlocked):
                self.run_rearm([state])
            self.assert_preserved()
            self.assertEqual(self.ui.current_dialogs, [probe()])

    def test_external_install_after_probe_ack_keeps_journal(self):
        with self.assertRaisesRegex(lab.LabBlocked, 'EXISTING_KV804'):
            self.run_rearm([baseline(), installed()])
        self.assert_preserved()
        self.assertEqual(self.ui.clicks, [])

    def test_changed_or_nonadmin_live_process_never_acknowledges(self):
        self.ui.process['creation_filetime'] += 1
        with self.assertRaisesRegex(lab.LabBlocked, 'CURRENT_PROCESS_CHANGED'):
            self.run_rearm()
        self.assert_preserved()
        self.ui.process = self.approved['identity'].copy()
        self.ui.admin = False
        with self.assertRaisesRegex(lab.LabBlocked, 'ADMIN_REQUIRED'):
            self.run_rearm()
        self.assert_preserved()

    def test_unknown_pending_dialog_is_left_open_and_journal_kept(self):
        self.ui.current_dialogs = [dict(probe(), title='Confirm install?')]
        with self.assertRaises(lab.LabBlocked):
            self.run_rearm()
        self.assert_preserved()
        self.assertTrue(self.ui.current_dialogs)

    def test_changed_model_does_not_archive(self):
        self.ui.current_dialogs = []
        self.ui.view['enabled'] = True
        for c in self.ui.view['controls']:
            if c['id'] == 1011: c['checked'] = 0
        with self.assertRaisesRegex(lab.LabBlocked, 'SELECTIONS_CHANGED'):
            self.run_rearm()
        self.assert_preserved()

    def test_concurrent_rearm_or_install_claim_is_blocked(self):
        lock = self.path.with_suffix('.rearm.lock')
        lock.write_text('another recovery')
        with self.assertRaisesRegex(lab.LabBlocked, 'REARM_REQUIRES_REVIEW'):
            self.run_rearm()
        self.assertEqual(lock.read_text(), 'another recovery')
        self.assert_preserved()
        self.path.unlink()
        with self.assertRaisesRegex(lab.LabBlocked, 'REARM_IN_PROGRESS'):
            lab.AttemptJournal(self.path).claim(self.ui.identity())

    def test_journal_modified_during_rearm_is_not_archived(self):
        def modify_after_ack(dialog, port):
            self.ui.current_dialogs = []
            self.ui.view['enabled'] = True
            self.path.write_text(json.dumps(dict(self.journal, install_click_planned=True)))
        self.ui.acknowledge_probe = modify_after_ack
        with self.assertRaisesRegex(lab.LabBlocked, 'JOURNAL_CHANGED'):
            self.run_rearm()
        self.assertTrue(json.loads(self.path.read_text())['install_click_planned'])
        self.assertFalse(list(self.path.parent.glob('*.preinstall-v010-*.json')))

    def test_process_appearing_while_closed_installer_is_rearmed_keeps_claim(self):
        def changed():
            raise lab.LabBlocked('RECOVERY_PROCESS_SET_CHANGED')
        with self.assertRaisesRegex(lab.LabBlocked, 'PROCESS_SET_CHANGED'):
            lab.rearm_preinstall_attempt(self.evidence, self.approved, PROFILE, self.path, None,
                self.report, state_reader=baseline, process_guard=changed)
        self.assert_preserved()

    def test_failure_in_ack_keeps_original_claim_and_does_not_click_install(self):
        self.ui.acknowledge_probe = Mock(side_effect=OSError('uncertain native ack'))
        with self.assertRaises(OSError):
            self.run_rearm()
        self.assert_preserved()
        self.assertEqual(self.ui.clicks, [])


if __name__ == '__main__': unittest.main()
