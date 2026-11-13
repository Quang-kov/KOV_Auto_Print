"""Regression for disabled, already-used probe; target-specific native checks."""
import copy
import json
import itertools
import unittest
from unittest.mock import Mock, patch

from scripts import kv804_inner_driver_lab as lab
from tests import test_kv804_inner_driver_lab as base

PROFILE, snapshot = base.PROFILE, base.snapshot


class StageControlTests(unittest.TestCase):
    setUp = base.InnerDriverGuardTests.setUp
    run_install = base.InnerDriverGuardTests.run_install
    assert_blocked_before_input = base.InnerDriverGuardTests.assert_blocked_before_input
    def test_disabled_used_probe_can_proceed_to_one_install(self):
        original = self.ui.acknowledge_probe
        def ack(dialog, port):
            original(dialog, port)
            for c in self.ui.view['controls']:
                if c['id'] == 1027: c['enabled'] = False
        self.ui.acknowledge_probe = ack
        self.run_install()
        self.assertEqual(self.ui.clicks.count(1019), 1)
        self.assertEqual(self.report['result'], 'WINDOWS_KV804_DRIVER_AND_USB_QUEUE_VERIFIED_UNPRINTED')
        probe_control = next(c for c in self.report['snapshot_after_probe']['controls'] if c['id'] == 1027)
        self.assertFalse(probe_control['enabled'])

    def test_install_becoming_enabled_during_bounded_wait_installs_once(self):
        original_ack, original_snapshot = self.ui.acknowledge_probe, self.ui.snapshot
        phase = {'after_ack': False, 'polls': 0}
        def ack(dialog, port):
            original_ack(dialog, port)
            phase['after_ack'] = True
            for c in self.ui.view['controls']:
                if c['id'] in (1027, 1019): c['enabled'] = False
        def read_snapshot():
            if phase['after_ack']:
                phase['polls'] += 1
                if phase['polls'] >= 2:
                    for c in self.ui.view['controls']:
                        if c['id'] == 1019: c['enabled'] = True
            return original_snapshot()
        self.ui.acknowledge_probe, self.ui.snapshot = ack, read_snapshot
        self.run_install()
        self.assertEqual(self.ui.clicks.count(1019), 1)
        self.assertGreaterEqual(phase['polls'], 2)

    def test_disabled_install_after_ack_blocks_and_saves_failure_state(self):
        original = self.ui.acknowledge_probe
        def ack(dialog, port):
            original(dialog, port)
            for c in self.ui.view['controls']:
                if c['id'] == 1019: c['enabled'] = False
        self.ui.acknowledge_probe = ack
        # Advance fake observation clock instead of sleeping for the five-second deadline.
        ticks = itertools.count(step=10)
        with self.assertRaisesRegex(lab.LabBlocked, 'CONTROL_DISABLED:install'):
            self.run_install(clock=lambda: next(ticks))
        self.assertNotIn(1019, self.ui.clicks)
        self.assertFalse(self.report['install_click_planned'])
        self.assertIn('snapshot_after_probe', self.report)
        self.assertIn('snapshot_at_failure', self.report)

    def test_selection_changed_after_ack_blocks_even_with_enabled_install(self):
        original = self.ui.acknowledge_probe
        def ack(dialog, port):
            original(dialog, port)
            for c in self.ui.view['controls']:
                if c['id'] == 1011: c['checked'] = 0
        self.ui.acknowledge_probe = ack
        with self.assertRaisesRegex(lab.LabBlocked, 'SELECTIONS_CHANGED'):
            self.run_install()
        self.assertNotIn(1019, self.ui.clicks)
        self.assertIn('snapshot_at_failure', self.report)

    def test_probe_label_changed_after_ack_is_still_rejected(self):
        original = self.ui.acknowledge_probe
        def ack(dialog, port):
            original(dialog, port)
            for c in self.ui.view['controls']:
                if c['id'] == 1027:
                    c['enabled'] = False
                    c['label'] = 'Unexpected action'
        self.ui.acknowledge_probe = ack
        with self.assertRaisesRegex(lab.LabBlocked, 'LABEL_MISMATCH:usb_probe'):
            self.run_install()
        self.assertNotIn(1019, self.ui.clicks)

    def test_disabled_initial_probe_is_blocked_before_any_input(self):
        for c in self.ui.view['controls']:
            if c['id'] == 1027: c['enabled'] = False
        self.assert_blocked_before_input('CONTROL_DISABLED:usb_probe')

    def test_native_install_checks_install_target_even_when_probe_disabled(self):
        ui = object.__new__(lab.NativeInstaller)
        ui.profile = PROFILE
        ui.verify_integrity = Mock()
        ui.dialogs = Mock(return_value=[])
        ui.is_elevated = Mock(return_value=True)
        view = snapshot()
        for c in view['controls']:
            if 'checked' in c: c['checked'] = 0 if c['id'] == 1018 else 1
            if c['id'] == 1027: c['enabled'] = False
        ui.snapshot = Mock(return_value=view)
        target = Mock()
        target.control_id.return_value = 1019
        target.is_visible.return_value = True
        target.is_enabled.return_value = True
        ui.main = Mock()
        ui.main.children.return_value = [target]
        ui.click_control(1019)
        target.click.assert_called_once_with()
        for c in view['controls']:
            if c['id'] == 1019: c['enabled'] = False
        target.click.reset_mock()
        with self.assertRaisesRegex(lab.LabBlocked, 'CONTROL_DISABLED:install'):
            ui.click_control(1019)
        target.click.assert_not_called()

    def test_graceful_close_uses_only_cancel_and_confirms_process_gone(self):
        ui = object.__new__(lab.NativeInstaller)
        ui.profile, ui.exe, ui.pid = PROFILE, 'fixture.exe', 123
        ui.click_control = Mock()
        with patch.object(lab, 'same_image_processes', return_value=[]):
            ui.close_preinstall()
        ui.click_control.assert_called_once_with(1020)

    def test_unknown_enable_state_and_missing_control_still_block(self):
        view = snapshot()
        for c in view['controls']:
            if c['id'] == 1027: c['enabled'] = None
        with self.assertRaisesRegex(lab.LabBlocked, 'ENABLE_STATE_UNKNOWN'):
            lab.validate_snapshot(view, PROFILE, enabled_keys={'install'})
        view['controls'] = [c for c in view['controls'] if c['id'] != 1027]
        with self.assertRaisesRegex(lab.LabBlocked, 'MISSING_OR_AMBIGUOUS'):
            lab.validate_snapshot(view, PROFILE, enabled_keys={'install'})


if __name__ == '__main__': unittest.main()
