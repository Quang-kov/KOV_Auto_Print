"""Real HTTP control-plane with a fake remote driver; no GUI/printer validation."""
import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
from cryptography.fernet import Fernet
from printer_support.config import Settings
from printer_support.service import Broker
from printer_support.server import make_server
from printer_support.client import ApiClient
from printer_support.worker import Runner
from printer_support.simulation import SimulatedDriver
from tests.test_rpa_prepare import fixture_profile


class RemoteRPAHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        profile = fixture_profile(root)
        profile['actions']['install_app'].insert(0, {'op': 'local_uia',
            'action': 'set_verified_installer_path', 'window_title_regex': 'Fixture Transfer',
            'selector': {'auto_id': 'fixture'}})
        self.path = root / 'profile.json'
        self.path.write_text(json.dumps(profile), encoding='utf-8')
        self.settings = Settings(str(root / 'broker.db'), Fernet.generate_key().decode(),
            'i'*40, 'a'*40, 'w'*40, mode='windows_remote', rpa_remote_enabled=True,
            remote_profile=str(self.path))
        self.broker = Broker(self.settings)
        self.server = make_server(self.broker, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever,
            kwargs={'poll_interval': 0.05}, daemon=True)
        self.thread.start()
        url = f'http://127.0.0.1:{self.server.server_port}'
        self.agent, self.intake, self.worker = [ApiClient(url, getattr(self.settings, role+'_token'))
            for role in ['agent', 'intake', 'worker']]
        self.runner = Runner(self.worker, self.settings.worker_id, str(self.path))
        self.worker.request('POST', '/v1/worker/claim', {'worker_id': self.settings.worker_id,
            'profile_sha256': hashlib.sha256(self.path.read_bytes()).hexdigest(),
            'remote_runtime_ready': True})
        self.intake.request('POST', '/v1/sessions', {'conversation_id': 'synthetic-chat',
            'ultraviewer_id': '987654321', 'ultraviewer_password': 'SYNTHETIC_ONLY',
            'customer_consent': True})

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.broker.close()
        self.temp.cleanup()

    def start(self):
        ready = self.agent.request('POST', '/v1/rpa/prepare', {
            'conversation_id': 'synthetic-chat', 'printer_type': 'RECEIPT', 'printer_model': 'KV804',
            'connection_type': 'USB', 'platform': 'WINDOWS', 'windows_version': 'WINDOWS_11_X64',
            'customer_consent': True, 'app_installed_hint': 'UNKNOWN'})
        self.assertIs(ready['rpa_remote_ready'], True)
        body = {'conversation_id': 'synthetic-chat', 'remote_session_ref': ready['rpa_session_ref'],
            'idempotency_key': ready['rpa_request_key'], 'printer_type': 'RECEIPT',
            'app_installed_hint': ready['rpa_app_installed_hint']}
        self.job = self.agent.request('POST', '/v1/jobs', body)
        return body

    def test_prepare_start_worker_confirm_one_job_http_contract(self):
        body = self.start()
        job = self.job
        class FakeRemote(SimulatedDriver):
            def __init__(self, claimed, profile_path, checkpoint):
                super().__init__(claimed)
                self.checkpoint = checkpoint
        with patch('printer_support.worker.RemoteDriver', FakeRemote), \
             patch('printer_support.worker.remote_runtime_available', return_value=True):
            self.runner.once()
        waiting = self.agent.request('GET', '/v1/jobs/'+job['job_id']+'?'+urlencode({'conversation_id':'synthetic-chat'}))
        self.assertEqual(waiting['status'], 'WAITING_PRINT_CONFIRMATION')
        self.assertIs(waiting['physical_print_verified'], False)
        final = self.agent.request('POST', '/v1/jobs/'+job['job_id']+'/confirm-print',
            {'conversation_id': 'synthetic-chat', 'printed_correctly': True})
        self.assertEqual(final['status'], 'COMPLETED')
        self.assertEqual(final['execution_scope'], 'ultraviewer_remote')
        self.assertIs(final['physical_print_verified'], True)  # Control-plane flag; hardware is fake here.
        self.assertEqual(self.agent.request('POST', '/v1/jobs', body)['job_id'], job['job_id'])
        self.assertEqual(self.broker.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 1)

    def test_worker_profile_mismatch_stops_before_driver_http(self):
        self.start()
        self.worker.request('POST', '/v1/worker/claim', {'worker_id': self.settings.worker_id,
            'profile_sha256': '0'*64, 'remote_runtime_ready': True})
        state = self.broker.status(self.job['job_id'], 'synthetic-chat')
        self.assertEqual(state['status'], 'NEED_HUMAN')
        self.assertEqual(state['reason_code'], 'WORKER_PROFILE_MISMATCH')
