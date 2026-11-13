"""Direct credential capture contracts, synthetic data only."""
import concurrent.futures
import hashlib
import json
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from cryptography.fernet import Fernet
from printer_support.config import Settings
from printer_support.service import Broker, Problem
from printer_support.server import make_server
from printer_support.client import ApiClient, ApiError
from scripts.build_capture_tool import capture_tool
from scripts.build_livechat_rpa_v016 import build_capture_workflow, candidates, render_all, variable_defaults, TOOL_NAMES
from scripts.bind_rpa_workflow import bind_workflow
from scripts.enable_capture_lab import enable

ROOT = Path(__file__).parents[1]


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.now = 1000
        self.settings = Settings(str(self.root/'capture.db'),Fernet.generate_key().decode(),
            'i'*40,'a'*40,'w'*40,capture_token='c'*40,capture_enabled=True,session_ttl_seconds=60)
        self.broker = Broker(self.settings,lambda:self.now)
        self.body = {'conversation_id':'conv_SYNTHETIC','ultraviewer_id':'0987654321',
            'ultraviewer_password':'SYNTHETIC_ONLY','customer_consent':True}

    def tearDown(self):
        self.broker.close();self.temp.cleanup()

    def reject(self,code,body=None):
        with self.assertRaises(Problem) as caught:
            self.broker.capture_remote_access(self.body if body is None else body)
        self.assertEqual(caught.exception.code,code)

    def test_capture_returns_ref_and_creates_no_job_or_event(self):
        result = self.broker.capture_remote_access(self.body)
        self.assertIs(result['rpa_access_captured'],True)
        self.assertEqual(result['status'],'CAPTURED')
        self.assertTrue(result['remote_session_ref'].startswith('rs_'))
        self.assertEqual(self.broker.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)
        self.assertEqual(self.broker.db.execute('SELECT COUNT(*) FROM events').fetchone()[0],0)

    def test_disabled_capture(self):
        self.broker.settings=replace(self.settings,capture_enabled=False)
        self.reject('REMOTE_CAPTURE_DISABLED')

    def test_local_mode_cannot_capture_remote(self):
        self.broker.settings=replace(self.settings,mode='windows_local')
        self.reject('LOCAL_SESSION_REQUIRED')

    def test_native_consent_required(self):
        self.reject('BOOLEAN_REQUIRED',{**self.body,'customer_consent':'true'})
        self.reject('CUSTOMER_CONSENT_REQUIRED',{**self.body,'customer_consent':False})

    def test_partial_invalid_and_extra_fields_rejected(self):
        body=dict(self.body);del body['ultraviewer_password']
        self.reject('MISSING_FIELDS',body)
        self.reject('INVALID_ULTRAVIEWER_ID',{**self.body,'ultraviewer_id':'１２３４５６'})
        self.reject('INVALID_STRING',{**self.body,'ultraviewer_password':''})
        self.reject('INVALID_FIELDS',{**self.body,'command':'SYNTHETIC_COMMAND'})
        self.reject('INVALID_FIELDS',{**self.body,'simulation_scenario':'missing_app'})

    def test_password_case_and_leading_id_zeroes_preserved(self):
        self.broker.capture_remote_access({**self.body,'ultraviewer_password':'MiXeD!_9'})
        sealed=self.broker.db.execute('SELECT credentials FROM sessions').fetchone()[0]
        restored=json.loads(self.broker.cipher.decrypt(sealed))
        self.assertEqual(restored,{'partner_id':'0987654321','password':'MiXeD!_9'})

    def test_response_and_storage_have_no_plaintext_credentials(self):
        result=self.broker.capture_remote_access(self.body)
        serialized=json.dumps(result)
        rows=list(self.broker.db.execute('SELECT * FROM remote_captures'))
        sealed=self.broker.db.execute('SELECT credentials FROM sessions').fetchone()[0]
        for secret in ['SYNTHETIC_ONLY','0987654321']:
            self.assertNotIn(secret,serialized)
            self.assertNotIn(secret,str([tuple(row) for row in rows]))
            self.assertNotIn(secret.encode(),sealed)
        fingerprint=rows[0]['fingerprint']
        self.assertNotEqual(fingerprint,hashlib.sha256(json.dumps(['0987654321','SYNTHETIC_ONLY']).encode()).hexdigest())

    def test_replay_keeps_same_session_and_original_expiry(self):
        first=self.broker.capture_remote_access(self.body)
        self.now+=10
        self.assertEqual(first,self.broker.capture_remote_access(self.body))
        self.assertEqual(self.broker.db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],1)

    def test_concurrent_replays_create_one_session(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            results=list(executor.map(lambda _:self.broker.capture_remote_access(self.body),range(18)))
        self.assertEqual(len({r['remote_session_ref'] for r in results}),1)
        self.assertEqual(self.broker.db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],1)

    def test_changed_credentials_do_not_overwrite(self):
        original=self.broker.capture_remote_access(self.body)
        self.reject('CAPTURE_CREDENTIALS_CONFLICT',{**self.body,'ultraviewer_password':'CHANGED_SYNTHETIC'})
        self.assertEqual(original,self.broker.capture_remote_access(self.body))

    def test_expired_replay_cannot_revive_session(self):
        self.broker.capture_remote_access(self.body);self.now+=61
        self.reject('CAPTURE_SESSION_NO_LONGER_AVAILABLE')
        self.assertIsNone(self.broker.db.execute('SELECT credentials FROM sessions').fetchone()[0])

    def test_consumed_replay_cannot_restore_credentials(self):
        result=self.broker.capture_remote_access(self.body)
        job=self.broker.start({'conversation_id':self.body['conversation_id'],
            'remote_session_ref':result['remote_session_ref'],'idempotency_key':'fixture_once','printer_type':'RECEIPT'})
        self.broker.cancel(job['job_id'],{'conversation_id':self.body['conversation_id']})
        self.reject('CAPTURE_SESSION_NO_LONGER_AVAILABLE')

    def test_existing_middleware_session_is_not_replaced(self):
        self.broker.create_session(self.body)
        self.reject('CAPTURE_SESSION_ALREADY_EXISTS')
        self.assertEqual(self.broker.db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],1)

    def test_different_conversation_gets_different_session(self):
        first=self.broker.capture_remote_access(self.body)
        second=self.broker.capture_remote_access({**self.body,'conversation_id':'conv_OTHER_SYNTHETIC'})
        self.assertNotEqual(first['remote_session_ref'],second['remote_session_ref'])

    def test_capture_config_flag_and_role_token_validation(self):
        for extra in [{'capture_enabled':'true'},{'capture_enabled':True,'capture_token':None},
                      {'capture_token':'short'},{'capture_token':self.settings.agent_token}]:
            with self.assertRaises(ValueError):replace(self.settings,**extra)

    def test_enable_preserves_database_keys_and_remote_flag(self):
        from dataclasses import asdict
        path=self.root/'config.json';original=asdict(replace(self.settings,capture_enabled=False))
        path.write_text(json.dumps(original),encoding='utf-8')
        enable(path);after=json.loads(path.read_text())
        for name in ['database','fernet_key','agent_token','intake_token','worker_token','capture_token','rpa_remote_enabled']:
            self.assertEqual(after[name],original[name])
        self.assertIs(after['capture_enabled'],True)

    def test_enable_refuses_to_modify_local_printer_config(self):
        from dataclasses import asdict
        path=self.root/'config.json';value=asdict(replace(self.settings,mode='windows_local'))
        path.write_text(json.dumps(value),encoding='utf-8');before=path.read_bytes()
        with self.assertRaises(ValueError):enable(path)
        self.assertEqual(before,path.read_bytes())


class CaptureHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.settings=Settings(str(Path(self.temp.name)/'http.db'),Fernet.generate_key().decode(),
            'i'*40,'a'*40,'w'*40,capture_token='c'*40,capture_enabled=True)
        self.broker=Broker(self.settings)
        self.server=make_server(self.broker,port=0)
        self.thread=threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':0.05},daemon=True)
        self.thread.start();self.url=f'http://127.0.0.1:{self.server.server_port}'
        self.capture=ApiClient(self.url,self.settings.capture_token)
        self.body={'conversation_id':'conv_SYNTHETIC','ultraviewer_id':'987654321',
            'ultraviewer_password':'SYNTHETIC_ONLY','customer_consent':True}

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join()
        self.broker.close();self.temp.cleanup()

    def test_capture_role_only(self):
        for role in ['agent','intake','worker']:
            with self.assertRaises(ApiError) as caught:
                ApiClient(self.url,getattr(self.settings,role+'_token')).request('POST','/v1/remote-access/capture',self.body)
            self.assertEqual(caught.exception.code,'UNAUTHORIZED')

    def test_capture_token_cannot_start_reset_claim_or_use_full_intake(self):
        for path in ['/v1/jobs','/v1/workers/reset','/v1/worker/claim','/v1/sessions','/v1/rpa/prepare']:
            with self.assertRaises(ApiError) as caught:self.capture.request('POST',path,{})
            self.assertEqual(caught.exception.code,'UNAUTHORIZED')

    def test_http_capture_and_replay_do_not_start_job(self):
        first=self.capture.request('POST','/v1/remote-access/capture',self.body)
        self.assertEqual(first,self.capture.request('POST','/v1/remote-access/capture',self.body))
        self.assertNotIn('SYNTHETIC_ONLY',json.dumps(first))
        self.assertEqual(self.broker.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)

    def test_missing_capture_role_is_not_bearer_none(self):
        self.broker.settings=replace(self.settings,capture_enabled=False,capture_token=None)
        with self.assertRaises(ApiError) as caught:
            ApiClient(self.url,'None').request('POST','/v1/remote-access/capture',self.body)
        self.assertEqual(caught.exception.code,'UNAUTHORIZED')

    def test_invalid_body_error_never_echoes_password(self):
        with self.assertRaises(ApiError) as caught:
            self.capture.request('POST','/v1/remote-access/capture',{**self.body,'customer_consent':'true'})
        self.assertEqual(caught.exception.code,'BOOLEAN_REQUIRED')
        self.assertNotIn('SYNTHETIC_ONLY',str(caught.exception))


class CaptureWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source=json.loads((ROOT/'integration/livechat-rpa-v0.1.15/workflow.source.json').read_text(encoding='utf-8-sig'))
        cls.graph,_=build_capture_workflow(cls.source)

    def test_seven_tools_and_scoped_auth(self):
        tools=candidates();self.assertEqual(len(tools),7)
        self.assertEqual([x['tool_config']['name'] for x in tools],list(TOOL_NAMES))
        headers=tools[0]['tool_config']['api_schema']['request_headers']
        self.assertEqual(headers['Authorization']['secret_id'],'REPLACE_WITH_CAPTURE_BEARER_SECRET_ID')

    def test_conversation_is_system_bound_and_no_password_assignment(self):
        tool=capture_tool()['tool_config']
        props=tool['api_schema']['request_body_schema']['properties']
        self.assertEqual(props['conversation_id']['dynamic_variable'],'system__conversation_id')
        self.assertEqual(props['customer_consent']['type'],'boolean')
        names={x['dynamic_variable'] for x in tool['assignments']}
        self.assertNotIn('ultraviewer_password',names);self.assertIn('rpa_session_ref',names)

    def test_capture_available_only_in_intake(self):
        for key,node in self.graph['nodes'].items():
            prompt=node.get('conversation_config',{}).get('agent',{}).get('prompt',{})
            ids=prompt.get('tool_ids') or []
            if 'REPLACE_CAPTURE_REMOTE_ACCESS_TOOL_ID' in ids:
                self.assertEqual(key,'node_rpa_v015_rpa_printer_intake')

    def test_capture_failure_and_prepare_gate(self):
        from tests.test_livechat_rpa import evaluate
        gate=self.graph['edges']['edge_rpa_v015_rpa_printer_intake_prepare_eligible']['forward_condition']['expression']
        state={**variable_defaults(),'rpa_pilot_enabled':True,'rpa_intake_ready':True,
            'rpa_customer_consent':True,'rpa_printer_model':'KV804','rpa_connection_type':'USB',
            'rpa_platform':'WINDOWS','rpa_windows_version':'WINDOWS_11_X64','rpa_app_answered':True}
        self.assertFalse(evaluate(gate,state))
        ready={**state,'rpa_access_captured':True,'rpa_session_ref':'rs_FIXTURE'}
        self.assertTrue(evaluate(gate,ready))
        self.assertFalse(evaluate(gate,{**ready,'rpa_capture_failed':True}))
        self.assertFalse(evaluate(gate,{**ready,'rpa_access_captured':'true'}))

    def test_source_graph_preserved_and_candidate_size(self):
        self.assertEqual(len(self.graph['nodes']),44);self.assertEqual(len(self.graph['edges']),125)
        for key,value in self.source['edges'].items():self.assertEqual(self.graph['edges'][key],value)

    def test_seven_distinct_registered_bindings(self):
        bindings={name:'tool_fixture_'+str(i) for i,name in enumerate(TOOL_NAMES)}
        bound=bind_workflow(self.graph,bindings,TOOL_NAMES)
        self.assertNotIn('REPLACE_CAPTURE_REMOTE_ACCESS_TOOL_ID',json.dumps(bound))

    def test_distinct_secret_refs_and_real_https_required(self):
        with self.assertRaises(ValueError):render_all('https://example.com','secret_same','secret_same')
        with self.assertRaises(ValueError):render_all('http://example.com','secret_capture','secret_agent')
        tools=render_all('https://example.com','secret_capture','secret_agent')
        self.assertEqual(tools[0]['tool_config']['api_schema']['request_headers']['Authorization']['secret_id'],'secret_capture')
        self.assertEqual(tools[1]['tool_config']['api_schema']['request_headers']['Authorization']['secret_id'],'secret_agent')
