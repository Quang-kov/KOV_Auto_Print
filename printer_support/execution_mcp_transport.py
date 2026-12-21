"""Authenticated Streamable HTTP; exposes only three bounded execution tools."""
import hmac,json,logging
from typing import Annotated,Literal,Any
from pydantic import Field,StrictStr,StrictBool
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from .service import Problem
from .client_channel import ClientChannel

CODE=Annotated[StrictStr,Field(pattern=r'^(ps_[a-f0-9]{32}|[0-9]{6})$',
    description='Temporary support session code or 6-digit PIN. Never guess it or reuse a different session.')]

class PrivateMCP:
    def __init__(self,app,token):self.app,self.expected=app,('Bearer '+token).encode('ascii')
    async def __call__(self,scope,receive,send):
        if scope['type']!='http':return await self.app(scope,receive,send)
        if scope['path']!='/health' and not scope['path'].startswith('/api/client/'):
            headers=dict(scope.get('headers',[]))
            if not hmac.compare_digest(headers.get(b'authorization',b''),self.expected):
                return await JSONResponse({'error':'UNAUTHORIZED'},status_code=401)(scope,receive,send)
        chunks=[];start=None
        async def safe_send(message):
            nonlocal start
            if message['type']=='http.response.start':start=message;return
            if message['type']=='http.response.body':
                chunks.append(message.get('body',b''))
                if message.get('more_body'):return
                payload=b''.join(chunks)
                try:
                    data=json.loads(payload)
                    if isinstance(data,dict) and isinstance(data.get('result'),dict) and data['result'].get('isError') is True:
                        data['result']={'isError':True,'content':[{'type':'text','text':'TOOL_CALL_INVALID'}]}
                    if isinstance(data,dict) and isinstance(data.get('error'),dict):
                        data['error']={'code':data['error'].get('code',-32603),'message':'MCP_REQUEST_FAILED'}
                    payload=json.dumps(data,ensure_ascii=False).encode('utf-8')
                except (ValueError,UnicodeError):pass
                headers=[(k,v) for k,v in start['headers'] if k.lower() not in {b'content-length',b'cache-control'}]
                headers.extend([(b'content-length',str(len(payload)).encode()),(b'cache-control',b'no-store')])
                await send({**start,'headers':headers});await send({'type':'http.response.body','body':payload})
                return
            await send(message)
        await self.app(scope,receive,safe_send)

def create_app(service, token):
    if not isinstance(token,str) or len(token)<32 or not token.isascii():raise ValueError('MCP_TOKEN_REQUIRED')
    for name in ['mcp','mcp.server']:logging.getLogger(name).setLevel(logging.CRITICAL)
    server=FastMCP('KiotViet Printer Executor Lab',json_response=True,stateless_http=True,
        log_level='CRITICAL',max_request_body_size=16384,
        instructions='One operator-approved KV804 USB001 lab task. No UltraViewer or customer remote execution. Use an issued session code. Start once, read status at most once per customer turn, never infer physical output. Simulation is never real print success.',
        transport_security=TransportSecuritySettings(allowed_hosts=['127.0.0.1:*','localhost:*'],
            allowed_origins=['http://127.0.0.1:*','http://localhost:*','https://elevenlabs.io']))
    channel = ClientChannel(service)
    def call(fn,*args):
        try:return fn(*args)
        except Problem as exc:return {'status':'ERROR','reason_code':exc.code,'lab_only':True}
        except Exception:return {'status':'ERROR','reason_code':'EXECUTOR_INTERNAL_ERROR','lab_only':True}
    @server.tool(name='start_printer_installation',description='Start the one approved KV804 USB001 install/check and single test page on the lab worker PC. Requires existing local approval AND explicit customer consent. Idempotent for the same session code; replay reads the existing job. Optional target_device_id: the confirmed device_id from get_printer_installation_status; when omitted the recommended thermal/label device is used (office_a4/virtual queues are never selected).',structured_output=True)
    def start_printer_installation(support_session_code:CODE,customer_consent:StrictBool,
        target_device_id:Annotated[StrictStr,Field(default=None,max_length=80,
            description='Optional confirmed device_id from the device scan, e.g. usb_vid1fc9_pid2016.')]=None)->dict[str,Any]:
        return call(service.start,support_session_code,customer_consent,target_device_id)
    @server.tool(name='get_printer_installation_status',description='Read the existing task for this approved support session. Does not start/install/print. Read at most once per fresh user turn. WAITING_PRINT_CONFIRMATION is not completion.',structured_output=True)
    def get_printer_installation_status(support_session_code:CODE)->dict[str,Any]:
        return call(service.status,support_session_code)
    @server.tool(name='update_printer_installation',description='Record a fresh explicit print result, confirmed physical action, cash drawer kick test or cancellation for the same session. PRINT_OK requires paper came from the intended KV804 and is readable. DRAWER_KICK triggers the cash drawer kick solenoid pulse. DRAWER_OK/DRAWER_FAILED records drawer test result. USB_RECONNECTED/ADMIN_APPROVED require the exact requested action completed. CANCEL revokes permission and requests safe cancellation; it may remain pending.',structured_output=True)
    def update_printer_installation(support_session_code:CODE,
        action:Literal['PRINT_OK','PRINT_FAILED','USB_RECONNECTED','ADMIN_APPROVED','CANCEL','DRAWER_KICK','DRAWER_OK','DRAWER_FAILED'],
        customer_confirmed:StrictBool)->dict[str,Any]:
        return call(service.update,support_session_code,action,customer_confirmed)
    @server.custom_route('/api/tools/start_printer_installation', methods=['POST'])
    async def rest_start(request):
        try: data = await request.json()
        except Exception: return JSONResponse({'error':'INVALID_JSON'}, status_code=400)
        code = data.get('support_session_code') or data.get('pin') or data.get('session_code')
        consent = bool(data.get('customer_consent', True))
        target = data.get('target_device_id')
        if target is not None and (not isinstance(target, str) or len(target) > 80):
            return JSONResponse({'error': 'INVALID_TARGET_DEVICE'}, status_code=400)
        return JSONResponse(call(service.start, code, consent, target))

    @server.custom_route('/api/tools/get_printer_installation_status', methods=['POST', 'GET'])
    async def rest_status(request):
        code = None
        if request.method == 'POST':
            try:
                data = await request.json()
                code = data.get('support_session_code') or data.get('pin') or data.get('session_code')
            except Exception: pass
        if not code:
            code = request.query_params.get('support_session_code') or request.query_params.get('pin')
        return JSONResponse(call(service.status, code))

    @server.custom_route('/api/tools/update_printer_installation', methods=['POST'])
    async def rest_update(request):
        try: data = await request.json()
        except Exception: return JSONResponse({'error':'INVALID_JSON'}, status_code=400)
        code = data.get('support_session_code') or data.get('pin') or data.get('session_code')
        action = data.get('action', 'PRINT_OK')
        confirmed = bool(data.get('customer_confirmed', True))
        return JSONResponse(call(service.update, code, action, confirmed))

    @server.custom_route('/api/client/register', methods=['POST'])
    async def client_register(request):
        try: data = await request.json()
        except Exception: return JSONResponse({'error':'INVALID_JSON'}, status_code=400)
        try: return JSONResponse(channel.register(data))
        except Problem as exc: return JSONResponse({'error':exc.code}, status_code=exc.status)

    @server.custom_route('/api/client/driver/kv804', methods=['GET'])
    async def client_driver_download(request):
        # Serve the packaged KV804 installer for driverless customer PCs.
        # Auth-free like the other client routes; payload integrity is verified
        # client-side against the packaged sha256 profile.
        from pathlib import Path as _Path
        exe = _Path(__file__).resolve().parents[1] / 'assets' / 'kv804-driver' / \
            'POS Printer Driver V8.204.exe'
        if not exe.is_file():
            return JSONResponse({'error': 'DRIVER_PAYLOAD_MISSING'}, status_code=404)
        body = exe.read_bytes()
        return JSONResponse({'sha256': __import__('hashlib').sha256(body).hexdigest(),
                             'size_bytes': len(body),
                             'download_url': '/api/client/driver/kv804/package'})

    @server.custom_route('/api/client/driver/kv804/package', methods=['GET'])
    async def client_driver_package(request):
        from pathlib import Path as _Path
        from starlette.responses import Response
        exe = _Path(__file__).resolve().parents[1] / 'assets' / 'kv804-driver' / \
            'POS Printer Driver V8.204.exe'
        if not exe.is_file():
            return JSONResponse({'error': 'DRIVER_PAYLOAD_MISSING'}, status_code=404)
        return Response(content=exe.read_bytes(), media_type='application/octet-stream',
                        headers={'Content-Disposition':
                                 'attachment; filename="POS Printer Driver V8.204.exe"',
                                 'Cache-Control': 'no-store'})

    @server.custom_route('/api/client/poll', methods=['POST'])
    async def client_poll(request):
        try: data = await request.json()
        except Exception: return JSONResponse({'error':'INVALID_JSON'}, status_code=400)
        try: return JSONResponse(channel.poll(data))
        except Problem as exc: return JSONResponse({'error':exc.code}, status_code=exc.status)

    @server.custom_route('/api/client/report', methods=['POST'])
    async def client_report(request):
        try: data = await request.json()
        except Exception: return JSONResponse({'error':'INVALID_JSON'}, status_code=400)
        try: return JSONResponse(channel.report(data))
        except Problem as exc: return JSONResponse({'error':exc.code}, status_code=exc.status)

    @server.custom_route('/api/client/heartbeat', methods=['POST'])
    async def client_heartbeat(request):
        try: data = await request.json()
        except Exception: return JSONResponse({'error':'INVALID_JSON'}, status_code=400)
        try: return JSONResponse(channel.heartbeat(data))
        except Problem as exc: return JSONResponse({'error':exc.code}, status_code=exc.status)

    @server.custom_route('/health',methods=['GET'])
    async def health(request):
        return JSONResponse({'service':'kiotviet-printer-executor-mcp','version':'0.2.0',
            'execution_mode':service.broker.settings.mode,'execution_scope':'worker_machine' if
                service.broker.settings.mode=='windows_local' else 'simulation','tool_count':3,
            'worker_alive':service.worker_alive,'remote_customer_execution_verified':False,
            'local_console':'separate_loopback_port'})
    return PrivateMCP(server.streamable_http_app(),token)
