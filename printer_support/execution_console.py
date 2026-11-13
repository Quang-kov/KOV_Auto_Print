"""Loopback-only customer/operator approval console. Never proxied through MCP."""
import hmac,secrets
from pathlib import Path
from urllib.parse import urlsplit
from .service import Problem,body_fields

class ExecutionConsole:
    def __init__(self,service):self.service,self.key=service,secrets.token_urlsafe(32)
    def handle(self,handler,method):
        origin='http://127.0.0.1:'+str(handler.server.server_port)
        if handler.client_address[0]!='127.0.0.1' or handler.headers.get('Host')!=origin[7:]:
            raise Problem(403,'LOCAL_CONSOLE_ONLY')
        path=urlsplit(handler.path).path
        if method=='GET' and path in {'/lab','/lab/'}:
            html=(Path(__file__).with_name('execution_console.html').read_text(encoding='utf-8')
                .replace('__CONSOLE_KEY__',self.key).replace('__MODE__',self.service.broker.settings.mode)).encode()
            handler.send_response(200)
            for k,v in {'Content-Type':'text/html; charset=utf-8','Content-Length':str(len(html)),
                'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff',
                'Content-Security-Policy':"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}.items():handler.send_header(k,v)
            handler.end_headers();handler.wfile.write(html);return
        if method!='POST' or handler.headers.get('Origin')!=origin or not hmac.compare_digest(
                handler.headers.get('X-Console-Key',''),self.key):raise Problem(403,'LOCAL_CONSOLE_AUTH_REQUIRED')
        body=handler.read_body()
        if path=='/lab/readiness':
            body_fields(body,())
            reply={'worker_alive':self.service.worker_alive,'runtime_error':self.service.runtime_error,
                **self.service.readiness()}
        elif path=='/lab/grant':
            body_fields(body,('customer_consent',))
            reply=self.service.grant_from_local_console(body['customer_consent'])
        elif path=='/lab/status':
            body_fields(body,('support_session_code',));reply=self.service.status(body['support_session_code'])
        elif path=='/lab/update':
            body_fields(body,('support_session_code','action','customer_confirmed'))
            reply=self.service.update(**body)
        else:raise Problem(404,'ROUTE_NOT_FOUND')
        handler.reply(200,reply)
