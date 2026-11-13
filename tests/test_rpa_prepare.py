"""Contract fixtures only: these tests do not connect to Windows or UltraViewer."""
import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from cryptography.fernet import Fernet
from printer_support.config import Settings
from printer_support.service import Broker, Problem
from printer_support.windows import remote_runtime_available


def fixture_profile(root):
    # Deliberately not real PNGs/selectors: this is structural validation only.
    (root / 'marker.png').write_bytes(b'CONTRACT_FIXTURE_NOT_REMOTE_PROOF')
    return {'enabled': True, 'validated': True, 'validation': {
        'test_record': 'CONTRACT_FIXTURE_ONLY', 'windows_version': 'Windows 11 x64',
        'ultraviewer_version': 'fixture', 'hardware_manager_version': '1.0.13',
        'printer_model': 'KV804', 'printer_port': 'USB001', 'print_surface': 'fixture',
        'printer_type': 'RECEIPT', 'connection_type': 'USB',
        'remote_input_delivery_verified': True, 'installer_transfer_verified': True},
        'connection': {'remote_window_title_regex': 'Remote {partner_id}',
            'expected_window_size': [1280, 800],
            **{name: {'auto_id': 'fixture'} for name in [
                'partner_id_selector', 'password_selector', 'connect_selector']}},
        'markers': {name: 'marker.png' for name in [
            'app_ready', 'app_missing', 'device_bound', 'print_submitted']},
        'installer': {'url': 'https://example.com/fixture.exe', 'sha256': 'a' * 64},
        'actions': {name: [{'op': 'wait_image', 'image': 'marker.png'}] for name in [
            'probe_app', 'install_app', 'check_printer', 'print_test']}}


class RemotePreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.now = 1000
        self.profile_path = self.root / 'profile.json'
        self.profile = fixture_profile(self.root)
        self.profile['actions']['install_app'].insert(0, {
            'op': 'local_uia', 'action': 'set_verified_installer_path',
            'window_title_regex': 'Fixture Transfer', 'selector': {'auto_id': 'fixture'}})
        self.write_profile()
        self.settings = Settings(str(self.root / 'broker.db'), Fernet.generate_key().decode(),
            'i' * 40, 'a' * 40, 'w' * 40, mode='windows_remote',
            remote_profile=str(self.profile_path), rpa_remote_enabled=True,
            lease_seconds=30, session_ttl_seconds=60)
        self.broker = Broker(self.settings, lambda: self.now)
        self.session = self.broker.create_session({'conversation_id': 'synthetic-chat',
            'ultraviewer_id': '987654321', 'ultraviewer_password': 'SYNTHETIC_ONLY',
            'customer_consent': True})
        self.body = {'conversation_id': 'synthetic-chat',
            'remote_session_ref': self.session['remote_session_ref'], 'printer_type': 'RECEIPT',
            'printer_model': 'KV804', 'connection_type': 'USB', 'platform': 'WINDOWS',
            'windows_version': 'WINDOWS_11_X64', 'customer_consent': True, 'app_installed_hint': 'UNKNOWN'}
        self.announce()

    def tearDown(self):
        self.broker.close()
        self.temp.cleanup()

    def write_profile(self):
        self.profile_path.write_text(json.dumps(self.profile), encoding='utf-8')

    def announce(self, **changes):
        return self.broker.claim({'worker_id': self.settings.worker_id,
            'profile_sha256': hashlib.sha256(self.profile_path.read_bytes()).hexdigest(),
            'remote_runtime_ready': True, **changes})

    def rejected(self, code, fn, *args):
        with self.assertRaises(Problem) as caught: fn(*args)
        self.assertEqual(caught.exception.code, code)

    def unavailable(self, code, **changes):
        result = self.broker.prepare_remote({**self.body, **changes})
        self.assertEqual(result['rpa_reason_code'], code)
        self.assertIs(result['rpa_remote_ready'], False)
        self.assertEqual(result['rpa_readiness'], 'UNAVAILABLE')
        self.assertEqual(result['rpa_request_key'], '')
        self.assertEqual(result['rpa_session_ref'], '')
        return result

    def start_body(self):
        prepared = self.broker.prepare_remote(self.body)
        self.assertIs(prepared['rpa_remote_ready'], True)
        return {'conversation_id': self.body['conversation_id'],
            'remote_session_ref': prepared['rpa_session_ref'],
            'idempotency_key': prepared['rpa_request_key'], 'printer_type': 'RECEIPT',
            'app_installed_hint': prepared['rpa_app_installed_hint']}

    def test_prepare_does_not_create_or_claim_job(self):
        ready = self.broker.prepare_remote(self.body)
        self.assertIs(ready['rpa_remote_ready'], True)
        self.assertEqual(ready['execution_scope'], 'ultraviewer_remote')
        self.assertEqual(self.broker.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 0)

    def test_local_or_simulation_never_ready(self):
        for mode, scope in [('windows_local', 'worker_machine'), ('simulation', 'simulation')]:
            self.broker.settings = replace(self.settings, mode=mode)
            self.assertEqual(self.unavailable('REMOTE_EXECUTOR_REQUIRED')['execution_scope'], scope)

    def test_rollout_disabled(self):
        self.broker.settings = replace(self.settings, rpa_remote_enabled=False)
        self.unavailable('REMOTE_RPA_DISABLED')

    def test_rollout_flag_requires_native_bool(self):
        with self.assertRaises(ValueError): replace(self.settings, rpa_remote_enabled='true')

    def test_profile_not_configured(self):
        self.broker.settings = replace(self.settings, remote_profile=None)
        self.unavailable('REMOTE_PROFILE_REQUIRED')

    def test_unvalidated_profile(self):
        self.profile['validated'] = False
        self.write_profile()
        self.unavailable('REMOTE_PROFILE_NOT_VALIDATED')

    def test_missing_assets(self):
        (self.root / 'marker.png').unlink()
        self.unavailable('REMOTE_PROFILE_NOT_VALIDATED')

    def test_remote_profile_scope_mismatch(self):
        for field, value in [('printer_model', 'OTHER'), ('printer_port', 'USB002'), ('windows_version', 'Windows 10 x64')]:
            original = self.profile['validation'][field]
            self.profile['validation'][field] = value
            self.write_profile()
            self.unavailable('REMOTE_PROFILE_SCOPE_MISMATCH')
            self.profile['validation'][field] = original

    def test_worker_offline(self):
        self.now += 16
        self.unavailable('WORKER_OFFLINE')

    def test_worker_profile_hash_mismatch(self):
        self.announce(profile_sha256='0' * 64)
        self.unavailable('WORKER_PROFILE_MISMATCH')

    def test_worker_runtime_missing(self):
        self.announce(remote_runtime_ready=False)
        self.unavailable('WORKER_RUNTIME_NOT_READY')

    def test_quarantined_worker(self):
        self.broker.db.execute('UPDATE workers SET blocked=1')
        self.unavailable('WORKER_QUARANTINED')

    def test_busy_worker(self):
        self.broker.start(self.start_body())
        self.announce()
        self.unavailable('WORKER_BUSY')

    def test_no_or_cross_conversation_session(self):
        self.unavailable('SESSION_NOT_AVAILABLE', remote_session_ref='', conversation_id='empty-chat')
        self.unavailable('SESSION_NOT_AVAILABLE', conversation_id='another-chat')

    def test_lookup_existing_session_by_trusted_conversation(self):
        body = dict(self.body)
        del body['remote_session_ref']
        result = self.broker.prepare_remote(body)
        self.assertIs(result['rpa_remote_ready'], True)
        self.assertEqual(result['rpa_session_ref'], self.session['remote_session_ref'])

    def test_lookup_rejects_ambiguous_active_sessions(self):
        self.broker.create_session({'conversation_id': self.body['conversation_id'],
            'ultraviewer_id': '123456789', 'ultraviewer_password': 'OTHER_SYNTHETIC',
            'customer_consent': True})
        self.unavailable('SESSION_AMBIGUOUS', remote_session_ref='')

    def test_expired_session(self):
        self.now += 61
        self.announce()
        self.unavailable('SESSION_NOT_AVAILABLE')

    def test_consent_is_native_bool_and_required(self):
        self.rejected('BOOLEAN_REQUIRED', self.broker.prepare_remote, {**self.body, 'customer_consent': 'true'})
        self.unavailable('CUSTOMER_CONSENT_REQUIRED', customer_consent=False)

    def test_scope_not_supported(self):
        for extra in [{'printer_model': 'UNKNOWN'}, {'printer_type': 'LABEL'},
                      {'connection_type': 'LAN'}, {'platform': 'MAC'}, {'windows_version': 'OTHER'},
                      {'windows_version': 'UNKNOWN'}]:
            self.unavailable('RPA_KV804_USB_ONLY', **extra)

    def test_unknown_fields_and_credentials_rejected(self):
        self.rejected('INVALID_FIELDS', self.broker.prepare_remote,
            {**self.body, 'ultraviewer_password': 'SYNTHETIC_ONLY'})

    def test_stable_request_key_and_frozen_app_hint(self):
        first = self.broker.prepare_remote(self.body)
        second = self.broker.prepare_remote({**self.body, 'app_installed_hint': 'NO'})
        self.assertEqual(first['rpa_request_key'], second['rpa_request_key'])
        self.assertEqual(second['rpa_app_installed_hint'], 'UNKNOWN')

    def test_start_requires_preparation(self):
        self.rejected('REMOTE_PREPARATION_REQUIRED', self.broker.start,
            {'conversation_id': self.body['conversation_id'],
             'remote_session_ref': self.body['remote_session_ref'],
             'idempotency_key': 'guessed', 'printer_type': 'RECEIPT'})

    def test_start_rechecks_worker_and_feature_gate(self):
        body = self.start_body()
        self.now += 16
        self.rejected('WORKER_OFFLINE', self.broker.start, body)
        self.announce()
        self.broker.settings = replace(self.settings, rpa_remote_enabled=False)
        self.rejected('REMOTE_RPA_DISABLED', self.broker.start, body)

    def test_duplicate_start_replays_without_redispatch(self):
        body = self.start_body()
        first = self.broker.start(body)
        self.now += 16
        self.assertEqual(first['job_id'], self.broker.start(body)['job_id'])
        self.assertEqual(self.broker.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 1)

    def test_new_session_cannot_create_second_remote_job_in_same_case(self):
        job = self.broker.start(self.start_body())
        self.broker.cancel(job['job_id'], {'conversation_id': self.body['conversation_id']})
        second = self.broker.create_session({'conversation_id': self.body['conversation_id'],
            'ultraviewer_id': '987654321', 'ultraviewer_password': 'SYNTHETIC_ONLY',
            'customer_consent': True})
        self.body['remote_session_ref'] = second['remote_session_ref']
        self.rejected('RPA_JOB_ALREADY_EXISTS', self.broker.start, self.start_body())

    def test_claim_rejects_profile_changed_after_enqueue(self):
        job = self.broker.start(self.start_body())
        self.profile['validation']['test_record'] += '_MODIFIED'
        self.write_profile()
        self.assertIsNone(self.announce()['job'])
        result = self.broker.status(job['job_id'], self.body['conversation_id'])
        self.assertEqual(result['status'], 'NEED_HUMAN')
        self.assertEqual(result['reason_code'], 'WORKER_PROFILE_MISMATCH')

    def test_claim_rechecks_disabled_feature(self):
        job = self.broker.start(self.start_body())
        self.broker.settings = replace(self.settings, rpa_remote_enabled=False)
        self.assertIsNone(self.announce()['job'])
        self.assertEqual(self.broker.status(job['job_id'], self.body['conversation_id'])['reason_code'], 'REMOTE_RPA_DISABLED')

    def test_ready_and_job_responses_never_expose_credentials(self):
        body = self.start_body()
        for result in [self.broker.prepare_remote(self.body), self.broker.start(body)]:
            serialized = json.dumps(result)
            for secret in ['SYNTHETIC_ONLY', '987654321', 'lease_token', 'expected_profile_sha256']:
                self.assertNotIn(secret, serialized)

    def test_non_windows_environment_probe_is_false(self):
        import os
        if os.name != 'nt': self.assertIs(remote_runtime_available(self.profile_path), False)
