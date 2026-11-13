import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from cryptography.fernet import Fernet
from printer_support.config import Settings
from printer_support.service import Broker, Problem
from printer_support.server import make_server
from printer_support.lab_ui import LabUI
from printer_support.client import ApiClient, ApiError
from printer_support.worker import Runner
from printer_support.local_kv804 import LocalKV804Driver, classify, load_profile, close_native_installer
from printer_support.windows import DriverStop, CustomerAction
from scripts import kv804_inner_driver_lab as inner
from scripts.build_contracts import build, local_tools, render_tools
from scripts.local_agent_lab import prepare_config

PROFILE = load_profile()


def state(ready=True):
    return {'printer_query_succeeded': True, 'driver_query_succeeded': True,
        'usb_query_succeeded': True, 'query_errors': [], 'spooler_status': 'Running',
        'usb_devices': [{'instance_sha256': PROFILE['usb_instance_sha256'], 'status': 'OK'}],
        'printers': [{**PROFILE['queue'], 'PrinterStatus': 0}] if ready else [],
        'drivers': [{'Name': 'KV804', 'PrinterEnvironment': 'Windows x64'}] if ready else []}


class Bridge:
    def __init__(self, ready=True):
        self.state = state(ready)
        self.calls = []
        self.error = None
        self.print_reply = {'result': 'WINDOWS_TEST_PAGE_ACCEPTED', 'method_return_value': 0}

    def request(self, action):
        self.calls.append(action)
        if action == 'PROBE': return copy.deepcopy(self.state)
        if self.error: raise self.error
        return copy.deepcopy(self.print_reply)


class LocalDriverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.bridge = Bridge()
        self.checkpoint = Mock()
        self.events = Mock()
        self.install = Mock(side_effect=self.installed)
        self.job = {'job_id': 'job_'+'a'*32, 'execution_mode': 'windows_local',
                    'printer_type': 'RECEIPT', 'connection': {'local_worker_id': 'lab'},
                    'assigned_worker_id': 'lab', 'driver_install_attempted': False}
        self.driver = self.new_driver()

    def installed(self, before, path):
        journal = inner.AttemptJournal(path)
        journal.claim({'test_fixture': True})
        journal.update('WINDOWS_VERIFIED_UNPRINTED')
        self.bridge.state = state()

    def new_driver(self):
        return LocalKV804Driver(self.job, None, self.checkpoint, self.events,
            bridge=self.bridge, install_handler=self.install, attempt_root=self.temp.name)

    def rejected(self, code, fn):
        with self.assertRaises(DriverStop) as caught: fn()
        self.assertEqual(caught.exception.code, code)

    def test_installed_queue_skips_install(self):
        self.assertTrue(self.driver.check_printer())
        self.install.assert_not_called()
        self.events.assert_not_called()

    def test_missing_driver_installs_once_then_checks(self):
        self.bridge.state = state(False)
        self.assertTrue(self.driver.check_printer())
        self.install.assert_called_once()
        self.assertEqual([x.args[0] for x in self.events.call_args_list], ['INSTALLING_DRIVER','CHECKING_PRINTER'])
        self.assertTrue(self.driver.print_test())
        self.assertEqual(self.bridge.calls.count('PRINT'), 1)

    def test_partial_driver_no_install_or_print(self):
        self.bridge.state['printers'] = []
        self.rejected('PARTIAL_INSTALLATION', self.driver.check_printer)
        self.install.assert_not_called()
        self.assertNotIn('PRINT', self.bridge.calls)

    def test_missing_usb_requests_customer_action(self):
        self.bridge.state['usb_devices'] = []
        with self.assertRaises(CustomerAction) as caught: self.driver.check_printer()
        self.assertEqual(caught.exception.code, 'RECONNECT_USB')
        self.install.assert_not_called()

    def test_wrong_usb_and_ambiguous_usb_block(self):
        for devices in [[{'instance_sha256':'b'*64,'status':'OK'}], state()['usb_devices']*2]:
            with self.subTest(devices=devices):
                self.bridge.state['usb_devices'] = devices
                self.rejected('PRINTER_NOT_BOUND', self.driver.check_printer)
        self.install.assert_not_called()

    def test_failed_query_blocks_even_with_correct_queue(self):
        self.bridge.state['usb_query_succeeded'] = False
        self.rejected('WORKER_ERROR', self.driver.check_printer)

    def test_wrong_port_and_not_ready_block(self):
        for key, value in [('PortName','USB002'), ('PrinterStatus',1)]:
            self.bridge.state = state()
            self.bridge.state['printers'][0][key] = value
            self.rejected('PRINTER_NOT_BOUND', self.driver.check_printer)

    def test_wrong_driver_environment_blocks(self):
        self.bridge.state['drivers'][0]['PrinterEnvironment'] = 'Windows NT x86'
        self.rejected('PRINTER_NOT_BOUND', self.driver.check_printer)

    def test_missing_printer_at_print_does_not_dispatch(self):
        self.bridge.state = state(False)
        self.rejected('PRINTER_NOT_BOUND', self.driver.print_test)
        self.assertNotIn('PRINT', self.bridge.calls)

    def test_print_success_has_durable_claim_and_no_physical_inference(self):
        self.assertTrue(self.driver.print_test())
        evidence = json.loads((self.driver.directory/'evidence.json').read_text())
        self.assertFalse(evidence['physical_print_verified'])
        self.assertEqual(json.loads((self.driver.directory/'print.json').read_text())['stage'], 'WINDOWS_PRINT_ACCEPTED')
        self.rejected('PRINT_DISPATCH_UNCERTAIN', self.new_driver().print_test)
        self.assertEqual(self.bridge.calls.count('PRINT'), 1)

    def test_timeout_keeps_claim_across_driver_restart(self):
        self.bridge.error = DriverStop('PRINT_DISPATCH_UNCERTAIN')
        self.rejected('PRINT_DISPATCH_UNCERTAIN', self.driver.print_test)
        self.bridge.error = None
        self.rejected('PRINT_DISPATCH_UNCERTAIN', self.new_driver().print_test)
        self.assertEqual(self.bridge.calls.count('PRINT'), 1)

    def test_false_not_accepted_as_cim_return_zero(self):
        self.bridge.print_reply['method_return_value'] = False
        self.rejected('PRINT_DISPATCH_UNCERTAIN', self.driver.print_test)

    def test_cancel_before_print_does_not_dispatch(self):
        self.checkpoint.side_effect = DriverStop('CANCELLED')
        self.rejected('CANCELLED', self.driver.print_test)
        self.assertEqual(self.bridge.calls, [])

    def test_failed_install_attempt_not_retried(self):
        self.bridge.state = state(False)
        self.job['driver_install_attempted'] = True
        self.rejected('DRIVER_FAILED', self.new_driver().check_printer)
        self.install.assert_not_called()

    def test_connection_cannot_target_other_worker(self):
        self.job['connection'] = {'local_worker_id':'another-machine'}
        self.rejected('PRINTER_NOT_BOUND', self.new_driver)

    def test_unidentified_launched_installer_keeps_desktop_unsafe(self):
        with patch.object(inner,'verify_payload'), patch.object(inner,'same_image_processes',return_value=[]), \
                patch.object(inner.NativeInstaller,'__init__',side_effect=inner.LabBlocked('MAIN_WINDOW_NOT_FOUND')):
            with self.assertRaises(inner.LabBlocked):
                self.driver._install_native(state(False), self.driver.directory/'install.json')
        self.assertTrue(self.driver.uncertain_installer)
        self.rejected('UI_NOT_RECOGNIZED', self.driver.close)


class NativeCleanupTests(unittest.TestCase):
    def setUp(self):
        self.template = json.loads((inner.ROOT/'config/kv804-test-print-profile.json').read_text(encoding='utf-8'))
        self.dialog = {'handle':42,'title':self.template['dialog']['titles'][0],
            'window_class':'#32770','owned':True,'texts':self.template['dialog']['texts'],
            'buttons':[{'id':s['id'],'kind':s['kind'],'label':s['labels'][0],
                        'visible':True,'enabled':True} for s in self.template['dialog']['buttons']]}
        self.buttons = []
        for record in self.dialog['buttons']:
            control = Mock()
            control.control_id.return_value = record['id']
            control.record = record
            self.buttons.append(control)
        static = Mock(); static.control_id.return_value=-1
        static.record = {'kind':'Static','label':self.dialog['texts'][0]}
        self.window = Mock(); self.window.handle=42
        self.window.children.return_value=self.buttons+[static]
        self.window.process_id.return_value=7
        self.ui = Mock(); self.ui.exe=Path('fixture.exe'); self.ui.pid=7
        self.ui.identity.return_value={'pid':7,'window_handle':10}
        self.ui.dialogs.return_value=[self.dialog]
        self.ui.owned_by_main.return_value=True
        self.ui.control_record.side_effect=lambda c:c.record
        self.ui.desktop.window.return_value.wrapper_object.return_value=self.window

    def test_only_declines_owned_vendor_print_dialog(self):
        with patch.object(inner,'same_image_processes',side_effect=[[7],[]]):
            close_native_installer(self.ui,self.template,Mock())
        self.buttons[0].click.assert_not_called()  # Yes must never dispatch a second page.
        self.buttons[1].click.assert_called_once()

    def test_wrong_process_dialog_receives_no_click(self):
        self.window.process_id.return_value=88
        with patch.object(inner,'same_image_processes',return_value=[7]), self.assertRaises(DriverStop):
            close_native_installer(self.ui,self.template,Mock())
        for button in self.buttons: button.click.assert_not_called()

    def test_changed_dialog_message_receives_no_click(self):
        self.dialog['texts']=['unexpected message']
        with patch.object(inner,'same_image_processes',return_value=[7]), self.assertRaises(DriverStop):
            close_native_installer(self.ui,self.template,Mock())
        for button in self.buttons: button.click.assert_not_called()


class LocalHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(str(Path(self.temp.name)/'broker.db'), Fernet.generate_key().decode(),
            'i'*40, 'a'*40, 'w'*40, mode='windows_local', worker_id='lab')
        self.broker = Broker(self.settings)
        self.lab = LabUI(self.broker)
        self.server = make_server(self.broker, port=0, lab=self.lab)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval':0.02}, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        self.intake, self.agent, self.worker = [ApiClient(self.url, getattr(self.settings, r+'_token')) for r in ['intake','agent','worker']]
        self.bridge = Bridge()
        self.installs = 0
        self.runner = Runner(self.worker, 'lab')

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        self.broker.close(); self.temp.cleanup()

    def start(self, **extra):
        ref = self.intake.request('POST','/v1/local-sessions', {'conversation_id':'chat',
            'customer_consent':True,'target_worker_id':'lab'})['local_session_ref']
        payload = {'conversation_id':'chat','local_session_ref':ref,'idempotency_key':'once','printer_type':'RECEIPT',**extra}
        return self.agent.request('POST','/v1/jobs',payload), payload

    def run_job(self):
        def factory(job, profile, checkpoint, event):
            def install(before, path):
                self.installs += 1
                journal = inner.AttemptJournal(path); journal.claim({'fixture':True})
                self.bridge.state = state()
            driver = LocalKV804Driver(job, None, checkpoint, event, bridge=self.bridge,
                install_handler=install, attempt_root=self.temp.name)
            driver.connect = lambda:None  # Hardware boundary only; real broker/HTTP/Runner run.
            return driver
        with patch('printer_support.worker.LocalKV804Driver', factory):
            self.runner.once()

    def test_local_http_job_waits_for_explicit_confirmation(self):
        job, payload = self.start()
        self.assertEqual(self.agent.request('POST','/v1/jobs',payload)['job_id'], job['job_id'])
        self.run_job()
        waiting = self.broker.status(job['job_id'],'chat')
        self.assertEqual(waiting['status'],'WAITING_PRINT_CONFIRMATION')
        self.assertEqual(waiting['execution_scope'],'worker_machine')
        self.assertFalse(waiting['physical_print_verified'])
        done = self.agent.request('POST',f"/v1/jobs/{job['job_id']}/confirm-print",
            {'conversation_id':'chat','printed_correctly':True})
        self.assertTrue(done['physical_print_verified'])
        self.assertEqual(done['resolution'],'CUSTOMER_CONFIRMED')
        self.assertEqual(self.bridge.calls.count('PRINT'),1)
        self.run_job()
        self.assertEqual(self.bridge.calls.count('PRINT'),1)

    def test_missing_driver_branch_enters_broker_install_phase(self):
        self.bridge.state = state(False)
        job, _ = self.start()
        self.run_job()
        events = [r[0] for r in self.broker.db.execute('SELECT status FROM events ORDER BY seq')]
        self.assertIn('INSTALLING_DRIVER',events)
        self.assertEqual(self.installs,1)
        self.assertTrue(self.broker.status(job['job_id'],'chat')['driver_install_attempted'])

    def test_unplugged_then_resume_same_job(self):
        self.bridge.state['usb_devices'] = []
        job, _ = self.start(); self.run_job()
        self.assertEqual(self.broker.status(job['job_id'],'chat')['status'],'WAITING_CUSTOMER_ACTION')
        self.bridge.state = state()
        self.agent.request('POST',f"/v1/jobs/{job['job_id']}/resume", {'conversation_id':'chat',
            'customer_done':True,'action_code':'RECONNECT_USB'})
        self.run_job()
        self.assertEqual(self.broker.status(job['job_id'],'chat')['status'],'WAITING_PRINT_CONFIRMATION')
        self.assertEqual(self.bridge.calls.count('PRINT'),1)

    def test_local_intake_role_consent_and_worker_binding(self):
        base = {'conversation_id':'chat','customer_consent':True,'target_worker_id':'lab'}
        for extra, code in [({'customer_consent':'true'},'BOOLEAN_REQUIRED'),
                            ({'customer_consent':False},'CUSTOMER_CONSENT_REQUIRED'),
                            ({'target_worker_id':'customer-machine'},'TARGET_WORKER_MISMATCH')]:
            with self.subTest(code=code), self.assertRaises(ApiError) as caught:
                self.intake.request('POST','/v1/local-sessions',{**base,**extra})
            self.assertEqual(caught.exception.code,code)
        with self.assertRaises(ApiError) as caught:
            self.agent.request('POST','/v1/local-sessions',base)
        self.assertEqual(caught.exception.code,'UNAUTHORIZED')

    def test_remote_intake_and_label_do_not_run_in_local_mode(self):
        with self.assertRaises(ApiError) as caught:
            self.intake.request('POST','/v1/sessions', {'conversation_id':'chat','ultraviewer_id':'123456789',
                'ultraviewer_password':'fixture','customer_consent':True})
        self.assertEqual(caught.exception.code,'LOCAL_SESSION_REQUIRED')
        with self.assertRaises(ApiError) as caught: self.start(printer_type='LABEL')
        self.assertEqual(caught.exception.code,'LOCAL_KV804_RECEIPT_ONLY')

    def test_timeout_stops_job_without_reprinting(self):
        self.bridge.error = DriverStop('PRINT_DISPATCH_UNCERTAIN')
        job, _ = self.start(); self.run_job(); self.run_job()
        result = self.broker.status(job['job_id'],'chat')
        self.assertEqual(result['status'],'NEED_HUMAN')
        self.assertEqual(result['reason_code'],'PRINT_DISPATCH_UNCERTAIN')
        self.assertFalse(result['physical_print_verified'])
        self.assertEqual(self.bridge.calls.count('PRINT'),1)

    def lab_request(self, path, body, headers=None):
        request = Request(self.url+'/lab/'+path, data=json.dumps(body).encode(),
            headers={'Content-Type':'application/json','Origin':self.url,'X-Lab-Key':self.lab.key,**(headers or {})})
        with urlopen(request,timeout=2) as response: return json.load(response)

    def test_console_double_click_and_restart_reuse_same_job(self):
        body = {'conversation_id':'browser','idempotency_key':'once','customer_consent':True}
        first = self.lab_request('start',body)
        self.assertEqual(first['job_id'],self.lab_request('start',body)['job_id'])
        restarted = LabUI(self.broker)
        self.assertEqual(first['job_id'],restarted.start(body)['job_id'])
        self.assertEqual(self.broker.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1)
        self.assertEqual(self.bridge.calls,[])  # Creating/launching a console does not print.

    def test_console_cross_origin_or_missing_nonce_rejected(self):
        for headers in [{'Origin':'https://example.com'}, {'X-Lab-Key':''}, {'Host':'evil.example'}]:
            with self.subTest(headers=headers), self.assertRaises(HTTPError) as caught:
                self.lab_request('start',{},headers)
            self.assertEqual(caught.exception.code,403)

    def test_console_html_has_no_role_tokens(self):
        with urlopen(self.url+'/lab',timeout=2) as response: html=response.read().decode()
        self.assertIn(self.lab.key,html)
        for token in [self.settings.intake_token,self.settings.agent_token,self.settings.worker_token]:
            self.assertNotIn(token,html)


class LocalConfigTests(unittest.TestCase):
    def test_launcher_restart_keeps_config_keys_and_database(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'config.json'
            first = prepare_config(path); second = prepare_config(path)
            self.assertEqual(first,second)
            self.assertEqual(first.mode,'windows_local')

    def test_local_tool_contracts_match_mode_specific_api(self):
        tools = local_tools()
        start = tools[0]['tool_config']['api_schema']['request_body_schema']
        self.assertIn('local_session_ref', start['required'])
        self.assertNotIn('remote_session_ref', start['properties'])
        rendered = render_tools(tools,'https://lab.example.com','fixture-secret-id')
        self.assertTrue(rendered[0]['tool_config']['api_schema']['url'].startswith('https://lab.example.com/'))
        self.assertEqual(len(tools),5)
        _, schema = build()
        self.assertIn('/v1/local-sessions',schema['paths'])
        self.assertEqual(len(schema['paths']['/v1/jobs']['post']['requestBody']['content']['application/json']['schema']['oneOf']),2)

    def test_plain_http_tool_origin_rejected(self):
        with self.assertRaises(ValueError): render_tools(local_tools(),'http://lab.example.com','id')


if __name__ == '__main__':
    unittest.main()
