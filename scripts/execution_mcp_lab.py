"""One launcher for the protected console, broker, worker and real MCP execution tools."""
import argparse,hashlib,json,os,secrets,struct,sys,threading,webbrowser
from pathlib import Path
from cryptography.fernet import Fernet
from printer_support.config import Settings
from printer_support.service import Broker,Problem
from printer_support.server import make_server
from printer_support.client import ApiClient,ApiError
from printer_support.worker import Runner
from printer_support.local_kv804 import load_profile,WindowsBridge,classify
from printer_support.windows import DriverStop,CustomerAction
from printer_support.execution_mcp import ExecutionService
from printer_support.execution_console import ExecutionConsole
from printer_support.execution_mcp_transport import create_app
from scripts.kv804_inner_driver_lab import verify_payload,process_identity,LabBlocked
ROOT=Path(__file__).resolve().parents[1]


def private_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f,indent=2)


def prepare(path,mode,inner_path=None):
    path=Path(path).resolve();profile_path=path.with_name('kv804-runtime-profile.json')
    if not profile_path.exists():
        profile=json.loads((ROOT/'config/kv804-local-job-profile.json').read_text(encoding='utf-8-sig'))
        bundled=ROOT/'assets/kv804-driver/POS Printer Driver V8.204.exe'
        if inner_path:profile['inner_exe_path']=str(Path(inner_path).resolve())
        elif bundled.exists():profile['inner_exe_path']=str(bundled.resolve())
        private_json(profile_path,profile)
    profile=load_profile(profile_path)
    if inner_path and profile['inner_exe_path']!=str(Path(inner_path).resolve()):
        raise ValueError('EXISTING_PROFILE_PATH_MISMATCH')
    if not path.exists():
        private_json(path,{'schema_version':'0.2.0','mcp_token':secrets.token_urlsafe(36),
            'profile_sha256':hashlib.sha256(profile_path.read_bytes()).hexdigest(),
            'broker':{'database':str(path.with_name('printer-support.sqlite3')),'fernet_key':Fernet.generate_key().decode(),
                'intake_token':secrets.token_urlsafe(36),'agent_token':secrets.token_urlsafe(36),
                'worker_token':secrets.token_urlsafe(36),'mode':mode,'worker_id':'kv804-mcp-lab-01',
                'session_ttl_seconds':1800}})
    config=json.loads(path.read_text(encoding='utf-8-sig'))
    if config.get('schema_version')!='0.2.0':raise ValueError('CONFIG_VERSION_MISMATCH')
    settings=Settings(**config['broker'])
    if settings.mode!=mode or settings.worker_id!='kv804-mcp-lab-01':raise ValueError('CONFIG_SCOPE_MISMATCH')
    if config['profile_sha256']!=hashlib.sha256(profile_path.read_bytes()).hexdigest():raise ValueError('PROFILE_CHANGED')
    if (not isinstance(config.get('mcp_token'),str) or len(config['mcp_token'])<32 or
        not config['mcp_token'].isascii() or config['mcp_token'] in [settings.intake_token,settings.agent_token,settings.worker_token]):
        raise ValueError('MCP_TOKEN_INVALID')
    return config,settings,profile_path


def readiness(mode,profile_path):
    if mode=='simulation':return {'ready':True,'reason_code':None,'execution_mode':'simulation','physical_actions':False}
    try:
        if sys.platform!='win32' or struct.calcsize('P')!=8 or sys.getwindowsversion().build<19041:
            raise DriverStop('WINDOWS_REQUIRED')
        if not process_identity(os.getpid())['elevated']:raise CustomerAction('ADMIN_APPROVAL')
        profile=load_profile(profile_path);state=WindowsBridge(profile).request('PROBE')
        status=classify(state,profile)
        if status=='MISSING':
            p=json.loads((ROOT/'config/kv804-inner-driver-profile.json').read_text(encoding='utf-8-sig'))
            try:verify_payload(profile['inner_exe_path'],p)
            except (LabBlocked,OSError,ValueError):raise DriverStop('DRIVER_PAYLOAD_MISSING') from None
        return {'ready':True,'reason_code':None,'execution_mode':mode,'windows_installation':status,
            'scope':'KV804_USB001_THIS_PC','physical_actions':True}
    except (DriverStop,CustomerAction) as exc:return {'ready':False,'reason_code':exc.code,'execution_mode':mode}
    except Exception:return {'ready':False,'reason_code':'READINESS_CHECK_FAILED','execution_mode':mode}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode',choices=['windows_local','simulation'],default='windows_local')
    p.add_argument('--runtime-root',default=str(ROOT/'runtime/execution-local'))
    p.add_argument('--mcp-port',type=int,default=8790);p.add_argument('--api-port',type=int,default=8789)
    p.add_argument('--setup-only',action='store_true')
    p.add_argument('--inner-driver-exe');p.add_argument('--check-only',action='store_true');p.add_argument('--no-browser',action='store_true')
    args=p.parse_args()
    try:config,settings,profile=prepare(Path(args.runtime_root)/'config.json',args.mode,args.inner_driver_exe)
    except Exception:
        print('EXECUTOR_CONFIG_BLOCKED: use a separate runtime directory per mode and preserve its config/profile.');return 2
    if args.setup_only:print('EXECUTOR_CONFIG_READY');return 0
    check=readiness(args.mode,profile)
    if args.check_only:print(json.dumps(check,ensure_ascii=False,indent=2));return 0 if check['ready'] else 2
    if args.mode=='windows_local' and (sys.platform!='win32' or not process_identity(os.getpid())['elevated']):
        print('WINDOWS_ADMIN_LAB_REQUIRED: run PowerShell as Administrator on the printer lab PC.');return 2
    broker=Broker(settings)
    service=ExecutionService(broker,lambda:readiness(args.mode,profile))
    try:api=make_server(broker,'127.0.0.1',args.api_port,lab=ExecutionConsole(service))
    except OSError:broker.close();print('API_PORT_IN_USE');return 2
    runner=Runner(ApiClient('http://127.0.0.1:'+str(api.server_port),settings.worker_token),settings.worker_id,
        str(profile) if args.mode=='windows_local' else None)
    stop=threading.Event()
    def work():
        service.worker_alive=True
        try:
            while not stop.is_set():runner.once();stop.wait(.4)
        except Exception:
            service.runtime_error='WORKER_UNAVAILABLE'
            print('WORKER_UNAVAILABLE: inspect local evidence and desktop; no automatic retry.')
        finally:service.worker_alive=False
    def maintain():
        while not stop.wait(2):broker.sweep()
    api_thread=threading.Thread(target=api.serve_forever,daemon=True);api_thread.start()
    worker_thread=threading.Thread(target=work,daemon=True);worker_thread.start()
    maintenance=threading.Thread(target=maintain,daemon=True);maintenance.start()
    app=create_app(service,config['mcp_token'])
    print('KV804 MCP Executor v0.2.0 / '+args.mode)
    print('Local consent console: http://127.0.0.1:'+str(api.server_port)+'/lab')
    print('MCP endpoint: http://127.0.0.1:'+str(args.mcp_port)+'/mcp')
    print('Startup does not install or print. Grant permission locally, then invoke START.')
    print('Scope: this worker PC. Freshchat/KMS binding and remote customer execution are not validated.')
    if not args.no_browser:webbrowser.open('http://127.0.0.1:'+str(api.server_port)+'/lab')
    import uvicorn
    try:uvicorn.run(app,host='127.0.0.1',port=args.mcp_port,access_log=False,log_level='critical')
    finally:
        stop.set();worker_thread.join(timeout=240)
        api.shutdown();api.server_close();api_thread.join(timeout=3);maintenance.join(timeout=3)
        if worker_thread.is_alive():print('WORKER_DRAIN_UNCERTAIN: inspect before restarting; no new tasks.')
        else:broker.close()
    return 0

if __name__=='__main__':raise SystemExit(main())
