"""Operator console available only with the explicit local-lab launcher."""
import hmac
import secrets
import threading
from pathlib import Path
from urllib.parse import urlsplit
from .service import Problem, body_fields, bool_value, text_value


class LabUI:
    def __init__(self, broker):
        if broker.settings.mode != 'windows_local':
            raise ValueError('Local lab mode required')
        self.broker = broker
        self.key = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.runtime_error = None

    def start(self, body):
        body_fields(body, ('conversation_id', 'idempotency_key', 'customer_consent'))
        if not bool_value(body['customer_consent']):
            raise Problem(409, 'CUSTOMER_CONSENT_REQUIRED')
        conversation = text_value(body['conversation_id'])
        idem = text_value(body['idempotency_key'])
        # Repeated browser requests reuse the stored session and fingerprint,
        # including after a launcher restart. No duplicate session/job on double click.
        with self.lock:
            if self.runtime_error:
                raise Problem(409, self.runtime_error)
            with self.broker.tx():
                existing = self.broker.db.execute(
                    'SELECT * FROM jobs WHERE conversation=? AND idem=?', (conversation, idem)).fetchone()
                if existing:
                    return self.broker._public(existing)
            session = self.broker.create_local_session({
                'conversation_id': conversation, 'customer_consent': True,
                'target_worker_id': self.broker.settings.worker_id})
            return self.broker.start({'conversation_id': conversation,
                'local_session_ref': session['local_session_ref'], 'idempotency_key': idem,
                'printer_type': 'RECEIPT', 'app_installed_hint': 'UNKNOWN'})

    def handle(self, handler, method):
        # Never expose operator routes through an HTTPS proxy, external Host or iframe.
        origin = 'http://127.0.0.1:' + str(handler.server.server_port)
        if (handler.client_address[0] != '127.0.0.1' or
                handler.headers.get('Host') != origin.removeprefix('http://')):
            raise Problem(403, 'LOCAL_CONSOLE_ONLY')
        path = urlsplit(handler.path).path
        if method == 'GET' and path in {'/lab', '/lab/'}:
            html = (Path(__file__).with_name('lab.html').read_text(encoding='utf-8')
                    .replace('__LAB_KEY__', self.key)
                    .replace('__WORKER_ID__', 'kv804-lab-01')).encode('utf-8')
            handler.send_response(200)
            handler.send_header('Content-Type', 'text/html; charset=utf-8')
            handler.send_header('Content-Length', str(len(html)))
            handler.send_header('Cache-Control', 'no-store')
            handler.send_header('X-Content-Type-Options', 'nosniff')
            handler.send_header('Referrer-Policy', 'no-referrer')
            handler.send_header('Content-Security-Policy',
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            handler.end_headers()
            handler.wfile.write(html)
            return
        if (method != 'POST' or handler.headers.get('Origin') != origin or
                not hmac.compare_digest(handler.headers.get('X-Lab-Key', ''), self.key)):
            raise Problem(403, 'LOCAL_CONSOLE_AUTH_REQUIRED')
        body = handler.read_body()
        if path == '/lab/start':
            reply = self.start(body)
        elif path == '/lab/status':
            body_fields(body, ('job_id', 'conversation_id'))
            reply = self.broker.status(text_value(body['job_id']), body['conversation_id'])
        elif path in {'/lab/confirm', '/lab/resume', '/lab/cancel'}:
            if not isinstance(body, dict) or 'job_id' not in body:
                raise Problem(400, 'MISSING_FIELDS')
            job_id = text_value(body['job_id'])
            operation = {'/lab/confirm': self.broker.confirm, '/lab/resume': self.broker.resume,
                         '/lab/cancel': self.broker.cancel}[path]
            reply = operation(job_id, {k: v for k, v in body.items() if k != 'job_id'})
        else:
            raise Problem(404, 'ROUTE_NOT_FOUND')
        handler.reply(200, reply)
