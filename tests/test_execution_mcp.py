"""Real HTTP/MCP/broker/worker integration, isolated simulation DB; no physical output."""
import asyncio,concurrent.futures,json,socket,tempfile,threading,time,unittest
from dataclasses import replace
from pathlib import Path
from cryptography.fernet import Fernet
import httpx,uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from printer_support.config import Settings
from printer_support.service import Broker,Problem
from printer_support.server import make_server
from printer_support.client import ApiClient
from printer_support.worker import Runner
from printer_support.execution_mcp import ExecutionService
from printer_support.execution_mcp_transport import create_app
from printer_support.execution_console import ExecutionConsole

class ExecutionTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.now=1000
  self.settings=Settings(str(Path(self.tmp.name)/'test.db'),Fernet.generate_key().decode(),'i'*40,'a'*40,'w'*40,
    mode='simulation',worker_id='kv804-mcp-lab-01')
  self.b=Broker(self.settings,lambda:self.now);self.s=ExecutionService(self.b);self.s.worker_alive=True
 def tearDown(self):self.b.close();self.tmp.cleanup()
 def grant(self):return self.s.grant_from_local_console(True)['support_session_code']
 def reject(self,code,fn,*args):
  with self.assertRaises(Problem) as c:fn(*args)
  self.assertEqual(c.exception.code,code)
 def test_01_no_authorization_no_job(self):
  self.reject('SUPPORT_SESSION_NOT_FOUND',self.s.start,'ps_'+'a'*32,True)
  self.assertEqual(self.b.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)
 def test_02_false_and_string_consent_rejected(self):
  self.reject('CUSTOMER_CONSENT_REQUIRED',self.s.grant_from_local_console,False)
  self.reject('BOOLEAN_REQUIRED',self.s.grant_from_local_console,'true')
  code=self.grant();self.reject('CUSTOMER_CONSENT_REQUIRED',self.s.start,code,False)
 def test_03_approval_creates_no_job_or_print(self):
  code=self.grant();r=self.s.status(code)
  self.assertEqual(r['status'],'AUTHORIZED_NOT_STARTED');self.assertFalse(r['physical_print_verified'])
  self.assertEqual(self.b.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)
 def test_04_start_replays_one_job_concurrently(self):
  code=self.grant()
  with concurrent.futures.ThreadPoolExecutor(max_workers=6) as p:results=list(p.map(lambda _:self.s.start(code,True),range(20)))
  self.assertEqual(len({r['job_id'] for r in results}),1)
  self.assertEqual(self.b.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1)
 def test_05_status_does_not_create_or_print(self):
  code=self.grant()
  for _ in range(5):self.s.status(code)
  self.assertEqual(self.b.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)
 def test_06_early_print_confirmation_rejected(self):
  code=self.grant();self.s.start(code,True)
  self.reject('PRINT_CONFIRMATION_NOT_READY',self.s.update,code,'PRINT_OK',True)
 def test_07_revoke_before_start_invalidates_session(self):
  code=self.grant();r=self.s.update(code,'CANCEL',False)
  self.assertTrue(r['permission_revoked']);self.reject('SUPPORT_PERMISSION_REVOKED',self.s.start,code,True)
  self.assertIsNone(self.b.db.execute('SELECT credentials FROM sessions').fetchone()[0])
 def test_08_expired_permission_cannot_start(self):
  code=self.grant();self.now+=1801;self.reject('SUPPORT_SESSION_EXPIRED',self.s.start,code,True)
 def test_09_unknown_code_cannot_touch_another_task(self):
  code=self.grant();self.s.start(code,True)
  self.reject('SUPPORT_SESSION_NOT_FOUND',self.s.update,'ps_'+'b'*32,'CANCEL',True)
  self.assertEqual(self.s.status(code)['status'],'QUEUED')
 def test_10_active_grant_blocks_second_grant(self):
  self.grant();self.reject('ACTIVE_SUPPORT_SESSION_EXISTS',self.s.grant_from_local_console,True)
 def test_11_crash_pointer_recovered_without_restart_job(self):
  code=self.grant();r=self.s.start(code,True)
  self.b.db.execute('UPDATE mcp_execution_grants SET job_id=NULL')
  self.assertEqual(self.s.start(code,True)['job_id'],r['job_id'])
  self.assertEqual(self.b.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1)
 def test_12_worker_and_profile_readiness_gate(self):
  self.s.worker_alive=False;self.reject('WORKER_UNAVAILABLE',self.s.grant_from_local_console,True)
  self.s.worker_alive=True;self.s.readiness=lambda:{'ready':False,'reason_code':'DRIVER_PAYLOAD_MISSING'}
  self.reject('DRIVER_PAYLOAD_MISSING',self.s.grant_from_local_console,True)
 def test_13_no_secret_or_paths_in_public_result(self):
  code=self.grant();r=self.s.start(code,True);text=json.dumps(r)
  for x in ['EXECUTOR_SIMULATION_ONLY','local_session_ref','remote_session_ref','lease_token','intake_token','C:\\']:
   self.assertNotIn(x,text)
 def test_14_cancel_queued_task_and_replay_blocked(self):
  code=self.grant();self.s.start(code,True)
  self.assertEqual(self.s.update(code,'CANCEL',False)['status'],'CANCELLED')
  self.reject('SUPPORT_PERMISSION_REVOKED',self.s.start,code,True)
 def test_15_resume_needs_fresh_customer_confirmation(self):
  code=self.grant();self.s.start(code,True)
  self.reject('FRESH_CUSTOMER_CONFIRMATION_REQUIRED',self.s.update,code,'USB_RECONNECTED',False)
 def test_16_remote_backend_cannot_be_used(self):
  self.b.settings=replace(self.settings,mode='windows_remote')
  with self.assertRaises(ValueError):ExecutionService(self.b)

class HTTPTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory();cls.b=Broker(Settings(str(Path(cls.tmp.name)/'db'),Fernet.generate_key().decode(),
    'i'*40,'a'*40,'w'*40,mode='simulation',worker_id='kv804-mcp-lab-01'))
  cls.s=ExecutionService(cls.b);cls.s.worker_alive=True
  cls.console=ExecutionConsole(cls.s);cls.api=make_server(cls.b,'127.0.0.1',0,lab=cls.console)
  cls.api_thread=threading.Thread(target=cls.api.serve_forever,daemon=True);cls.api_thread.start()
  cls.api_url='http://127.0.0.1:'+str(cls.api.server_port)
  cls.runner=Runner(ApiClient(cls.api_url,'w'*40),cls.b.settings.worker_id)
  cls.sock=socket.socket();cls.sock.bind(('127.0.0.1',0));port=cls.sock.getsockname()[1]
  cls.url='http://127.0.0.1:'+str(port)
  cls.server=uvicorn.Server(uvicorn.Config(create_app(cls.s,'m'*40),log_level='critical',access_log=False))
  cls.thread=threading.Thread(target=cls.server.run,kwargs={'sockets':[cls.sock]},daemon=True);cls.thread.start()
  for _ in range(100):
   if cls.server.started:break
   time.sleep(.02)
  assert cls.server.started
 @classmethod
 def tearDownClass(cls):
  cls.server.should_exit=True;cls.thread.join(timeout=5);cls.api.shutdown();cls.api.server_close();cls.api_thread.join()
  cls.b.close();cls.tmp.cleanup()
 def rpc(self,name,args):
  async def run():
   async with streamablehttp_client(self.url+'/mcp',headers={'Authorization':'Bearer '+'m'*40},httpx_client_factory=lambda **kwargs:httpx.AsyncClient(**kwargs,trust_env=False)) as (r,w,_):
    async with ClientSession(r,w) as c:
     await c.initialize();return await c.call_tool(name,args)
  return asyncio.run(run())
 def test_01_real_mcp_worker_confirmation_full_loop(self):
  # Protected local console approval is a separate HTTP request; MCP cannot create it.
  h={'Origin':self.api_url,'X-Console-Key':self.console.key}
  with httpx.Client(trust_env=False) as c:
   grant=c.post(self.api_url+'/lab/grant',headers=h,json={'customer_consent':True})
  self.assertEqual(grant.status_code,200);code=grant.json()['support_session_code']
  start=self.rpc('start_printer_installation',{'support_session_code':code,'customer_consent':True})
  self.assertFalse(start.isError);self.assertEqual(start.structuredContent['status'],'QUEUED')
  self.runner.once()
  state=self.rpc('get_printer_installation_status',{'support_session_code':code})
  self.assertEqual(state.structuredContent['status'],'WAITING_PRINT_CONFIRMATION')
  self.assertFalse(state.structuredContent['physical_print_verified'])
  drawer_test=self.rpc('update_printer_installation',{'support_session_code':code,'action':'DRAWER_KICK','customer_confirmed':True})
  self.assertEqual(drawer_test.structuredContent['drawer_kick_result']['status'],'KICK_PULSE_SENT_SIMULATED')
  end=self.rpc('update_printer_installation',{'support_session_code':code,'action':'PRINT_OK','customer_confirmed':True})
  self.assertEqual(end.structuredContent['status'],'COMPLETED')
  self.assertEqual(end.structuredContent['resolution'],'SIMULATED_SUCCESS')
  self.assertFalse(end.structuredContent['physical_print_verified'])
  replay=self.rpc('start_printer_installation',{'support_session_code':code,'customer_consent':True})
  self.assertEqual(replay.structuredContent['job_id'],start.structuredContent['job_id'])
  self.assertEqual(self.b.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1)
 def test_02_auth_rejects_wrong_and_backend_role_tokens(self):
  with httpx.Client(trust_env=False) as c:
   for token in [None,'a'*40,'w'*40,'i'*40,'wrong']:
    h={} if token is None else {'Authorization':'Bearer '+token}
    self.assertEqual(c.get(self.url+'/mcp',headers=h).status_code,401)
 def test_03_discovery_only_three_tools_no_generic_commands(self):
  async def run():
   async with streamablehttp_client(self.url+'/mcp',headers={'Authorization':'Bearer '+'m'*40},httpx_client_factory=lambda **kwargs:httpx.AsyncClient(**kwargs,trust_env=False)) as (r,w,_):
    async with ClientSession(r,w) as c:await c.initialize();return await c.list_tools()
  names={t.name for t in asyncio.run(run()).tools}
  self.assertEqual(names,{'start_printer_installation','get_printer_installation_status','update_printer_installation'})
 def test_04_console_rejects_proxy_host_origin_and_missing_key(self):
  with httpx.Client(trust_env=False) as c:
   self.assertEqual(c.get(self.api_url+'/lab',headers={'Host':'public.example'}).status_code,403)
   for h in [{},{'Origin':self.api_url},{'Origin':'https://evil.example','X-Console-Key':self.console.key}]:
    self.assertEqual(c.post(self.api_url+'/lab/grant',headers=h,json={'customer_consent':True}).status_code,403)
   self.assertEqual(c.get(self.url+'/lab').status_code,401)
 def test_05_bad_argument_redacted_and_body_limit(self):
  result=self.rpc('start_printer_installation',{'support_session_code':'PRIVATE_INPUT_SECRET','customer_consent':True})
  self.assertTrue(result.isError);self.assertNotIn('PRIVATE_INPUT_SECRET',str(result));self.assertIn('TOOL_CALL_INVALID',str(result))
  with httpx.Client(trust_env=False) as c:
   r=c.post(self.url+'/mcp',headers={'Authorization':'Bearer '+'m'*40,'Accept':'application/json, text/event-stream',
    'Content-Type':'application/json'},content=' '*17000)
   self.assertEqual(r.status_code,413)
 def test_06_host_origin_validation_and_health_safe(self):
  with httpx.Client(trust_env=False) as c:
   h={'Authorization':'Bearer '+'m'*40,'Accept':'text/event-stream'}
   self.assertEqual(c.get(self.url+'/mcp',headers={**h,'Host':'evil.example'}).status_code,421)
   self.assertEqual(c.get(self.url+'/mcp',headers={**h,'Origin':'https://evil.example'}).status_code,403)
   r=c.get(self.url+'/health');self.assertEqual(r.status_code,200);self.assertEqual(r.json()['tool_count'],3)
   self.assertNotIn('m'*40,r.text)

if __name__=='__main__':unittest.main()
