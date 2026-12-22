"""Client-app support channel: PIN grants issued to KiotViet_Auto_Print.exe on the
customer's PC and command polling back through the same public transport.

Grants reuse the existing mcp_execution_grants/mcp_pin_aliases tables so the
6-digit PIN shown in the app resolves through execution_mcp._resolve_code_hash,
keeping the three /api/tools/* webhook routes unchanged.
"""
import hashlib
import json
import secrets

from .service import Problem, body_fields, text_value, bool_value


class ClientChannel:
    """Registration + polling for the customer-side KiotViet Auto Print app.

    The app registers (gets a real PIN bound to an execution grant), polls for
    agent-created jobs, claims them with a lease, executes the fix locally and
    reports the physical result. The lab worker never claims these jobs because
    broker.claim() filters them out by origin.
    """

    TERMINAL = {'COMPLETED', 'FAILED', 'NEED_HUMAN', 'CANCELLED'}

    def __init__(self, service):
        self.service = service
        self.broker = service.broker
        with self.broker.lock:
            self.broker.db.execute('''CREATE TABLE IF NOT EXISTS client_registrations(
              client_id TEXT PRIMARY KEY, pin_hash TEXT NOT NULL,
              code_hash TEXT NOT NULL UNIQUE, registered REAL NOT NULL,
              expires REAL NOT NULL, last_seen REAL NOT NULL,
              machine TEXT, revoked INTEGER NOT NULL DEFAULT 0)''')
        # detected_devices JSON column (migration safe for pre-v2 databases).
        columns = {row[1] for row in self.broker.db.execute(
            'PRAGMA table_info(client_registrations)')}
        if 'detected_devices' not in columns:
            self.broker.db.execute(
                'ALTER TABLE client_registrations ADD COLUMN detected_devices TEXT')

    @staticmethod
    def pin_hash(pin):
        return hashlib.sha256(('pin_' + pin).encode()).hexdigest()

    def _registration_by_id(self, client_id):
        row = self.broker.db.execute(
            'SELECT * FROM client_registrations WHERE client_id=?', (client_id,)).fetchone()
        if row is None or row['revoked'] or row['expires'] < self.broker.clock():
            raise Problem(409, 'CLIENT_REGISTRATION_INVALID')
        return row

    def _devices_of(self, reg):
        raw = reg['detected_devices'] if 'detected_devices' in reg.keys() else None
        if not raw:
            return []
        try:
            devices = json.loads(raw)
            return devices if isinstance(devices, list) else []
        except (ValueError, TypeError):
            return []

    def _session_snapshot(self, reg):
        """SCAN view the agent reads before starting anything."""
        devices = self._devices_of(reg)
        thermal = [d for d in devices
                   if d.get('category') in {'thermal_receipt', 'label_barcode'}]
        recommended = next(
            (d['device_id'] for d in devices if d.get('recommended')), None)
        if recommended is None and thermal:
            recommended = thermal[0]['device_id']
        if thermal:
            device = next((d for d in devices if d['device_id'] == recommended), thermal[0])
            plan = self._plan_for(device)
        else:
            plan = ('Không tìm thấy máy in hóa đơn/tem nào. Vui lòng kiểm tra nguồn máy in, '
                    'cắm lại dây USB hoặc dây mạng, sau đó mở lại app.')
        return {'status': 'READY_TO_START', 'detected_devices': devices,
                'recommended_device_id': recommended, 'recommended_plan': plan}

    @staticmethod
    def _plan_for(device):
        from .hardware_scanner import build_plan
        return build_plan(device)

    def register(self, body):
        body_fields(body, ('customer_consent',), ('machine', 'detected_devices'))
        if not bool_value(body['customer_consent']):
            raise Problem(409, 'CUSTOMER_CONSENT_REQUIRED')
        machine = body.get('machine')
        if machine is not None:
            machine = text_value(str(machine), 80)
        devices = body.get('detected_devices')
        if devices is not None:
            if not isinstance(devices, list) or len(devices) > 40:
                raise Problem(400, 'INVALID_FIELDS')
            sanitized = []
            for item in devices:
                if not isinstance(item, dict):
                    raise Problem(400, 'INVALID_FIELDS')
                sanitized.append({
                    'device_id': text_value(str(item.get('device_id', '')), 80),
                    'display_name': text_value(str(item.get('display_name', '')), 120),
                    'category': item.get('category') if item.get('category') in {
                        'thermal_receipt', 'label_barcode', 'barcode_scanner',
                        'customer_display', 'soundbox_kv66', 'time_attendance',
                        'office_a4', 'virtual', 'unknown'} else 'unknown',
                    'connection': item.get('connection') if item.get('connection') in {
                        'USB', 'LAN', 'COM', 'WSD', 'OTHER'} else 'OTHER',
                    'port': text_value(str(item.get('port', '')), 40) if item.get('port') else None,
                    'driver_installed': bool(item.get('driver_installed')),
                    'recommended': bool(item.get('recommended')),
                    'status_text': text_value(str(item.get('status_text', '')), 160)
                        if item.get('status_text') else None,
                })
            devices = sanitized
        service = self.service
        if service.runtime_error or not service.worker_alive:
            raise Problem(409, 'WORKER_UNAVAILABLE')
        ready = service.readiness()
        if ready.get('ready') is not True:
            raise Problem(409, ready.get('reason_code') or 'EXECUTOR_NOT_READY')
        # Same PC reconnecting ("Kết nối lại"): auto-revoke its own prior active
        # registration/grant so the customer is never stuck on 409.
        if machine:
            now_check = self.broker.clock()
            with self.broker.lock:
                prev = self.broker.db.execute(
                    'SELECT client_id, code_hash FROM client_registrations '
                    'WHERE machine=? AND revoked=0 AND expires>?',
                    (machine, now_check)).fetchall()
                if prev:
                    self.broker.db.execute(
                        'UPDATE client_registrations SET revoked=1 '
                        'WHERE machine=? AND revoked=0', (machine,))
                    for row in prev:
                        self.broker.db.execute(
                            'UPDATE mcp_execution_grants SET revoked=1 WHERE code_hash=?',
                            (row['code_hash'],))
                        g = self.broker.db.execute(
                            'SELECT session_ref, job_id FROM mcp_execution_grants WHERE code_hash=?',
                            (row['code_hash'],)).fetchone()
                        if g and g['session_ref']:
                            self.broker.db.execute(
                                'UPDATE sessions SET expires=0 WHERE ref=?', (g['session_ref'],))
                        if g and g['job_id']:
                            self.broker.db.execute(
                                "UPDATE jobs SET status='CANCELLED', updated=? "
                                "WHERE id=? AND status NOT IN ('COMPLETED','FAILED','NEED_HUMAN','CANCELLED')",
                                (now_check, g['job_id']))
        import os
        multi_client = os.environ.get('KOV_MULTI_CLIENT', '').strip().lower() in {'1', 'true', 'yes'}
        grant = service.grant_from_local_console(True, allow_concurrent=multi_client)
        code, pin = grant['support_session_code'], grant['short_pin']
        now = self.broker.clock()
        client_id = 'cli_' + secrets.token_urlsafe(24)
        with self.broker.lock:
            self.broker.db.execute(
                'INSERT INTO client_registrations VALUES (?,?,?,?,?,?,?,?,?)',
                (client_id, self.pin_hash(pin), service._digest(code),
                 now, grant['expires_at'], now, machine, 0,
                 json.dumps(devices, ensure_ascii=False) if devices is not None else None))
        reply = {'client_id': client_id, 'pin': pin, 'support_session_code': code,
                 'expires_at': grant['expires_at'], 'poll_interval_seconds': 3,
                 'execution_mode': self.broker.settings.mode,
                 'message': 'Đã đăng ký phiên hỗ trợ. Gửi mã PIN này cho kỹ thuật viên qua Livechat.'}
        if devices is not None:
            reply['scan'] = self._session_snapshot(
                self._registration_by_id(client_id))
        return reply

    def _authenticate(self, body):
        # Callers validate their own superset of fields first.
        reg = self._registration_by_id(text_value(body['client_id'], 64))
        pin = text_value(body['client_pin'], 6)
        if not pin.isdigit() or not secrets.compare_digest(self.pin_hash(pin), reg['pin_hash']):
            raise Problem(403, 'CLIENT_PIN_MISMATCH')
        return reg

    def poll(self, body):
        reg = self._authenticate(body)
        now = self.broker.clock()
        with self.broker.lock:
            self.broker.db.execute('UPDATE client_registrations SET last_seen=? WHERE client_id=?',
                                   (now, reg['client_id']))
            grant = self.broker.db.execute('SELECT * FROM mcp_execution_grants WHERE code_hash=?',
                                           (reg['code_hash'],)).fetchone()
            job = self.broker.db.execute('SELECT * FROM jobs WHERE id=?', (
                grant['job_id'],)).fetchone() if grant and grant['job_id'] else None
            if job is not None and job['status'] == 'QUEUED' and job['worker'] is None:
                lease = secrets.token_urlsafe(32)
                self.broker.db.execute(
                    "UPDATE jobs SET worker=?,lease=?,lease_until=?,updated=? WHERE id=?",
                    (reg['client_id'], lease, now + self.broker.settings.lease_seconds, now, job['id']))
                self.broker._event(job['id'], 'CONNECTING', 'CLIENT_APP_CLAIMED')
                target_row = self.broker.db.execute(
                    'SELECT device_id,display_name,category,connection,port FROM job_targets WHERE job_id=?',
                    (job['id'],)).fetchone()
                target_device = None
                target_device_id = None
                if target_row is not None:
                    target_device_id = target_row['device_id']
                    target_device = {
                        'device_id': target_row['device_id'],
                        'display_name': target_row['display_name'],
                        'category': target_row['category'],
                        'connection': target_row['connection'],
                        'port': target_row['port'],
                    }
                    # Enrich from registered detected_devices if available
                    for d in self._devices_of(reg):
                        if d.get('device_id') == target_device_id:
                            target_device = dict(d)
                            break
                return {'commands': [], 'job': {'job_id': job['id'], 'lease_token': lease,
                                                'status': 'CONNECTING',
                                                'target_device_id': target_device_id,
                                                'target_device': target_device},
                        'session': self._session_view(reg)}
            commands = []
            if job is not None and 'drawer_kick_at' in job.keys() and job['drawer_kick_at']:
                commands.append({
                    'type': 'DRAWER_KICK',
                    'job_id': job['id'],
                    'kick_at': job['drawer_kick_at'],
                })
        return {'commands': commands, 'job': None, 'session': self._session_view(reg)}

    def _session_view(self, reg):
        grant = self.broker.db.execute('SELECT * FROM mcp_execution_grants WHERE code_hash=?',
                                       (reg['code_hash'],)).fetchone()
        view = {'status': 'AUTHORIZED_NOT_STARTED', 'job_id': None, 'reason_code': None,
                'permission_revoked': bool(grant['revoked']) if grant else True,
                'permission_expired': bool(grant and grant['expires'] < self.broker.clock())}
        if grant and grant['job_id']:
            job = self.broker.db.execute('SELECT * FROM jobs WHERE id=?', (grant['job_id'],)).fetchone()
            if job is not None:
                view.update({'status': job['status'], 'job_id': job['id'], 'reason_code': job['reason'],
                             'customer_action': job['action_code']})
        view['scan'] = self._session_snapshot(reg)
        return view

    def report(self, body):
        body_fields(body, ('client_id', 'client_pin', 'job_id', 'lease_token', 'status'),
                    ('reason_code', 'detail'))
        reg = self._authenticate(body)
        job_id = text_value(str(body['job_id']), 64)
        lease_token = text_value(str(body['lease_token']), 128)
        new_status = body['status']
        if new_status not in {'WAITING_PRINT_CONFIRMATION', 'NEED_HUMAN'}:
            raise Problem(400, 'INVALID_CLIENT_STATUS')
        now = self.broker.clock()
        with self.broker.lock:
            job = self.broker.db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if job is None:
                raise Problem(404, 'JOB_NOT_FOUND')
            if job['worker'] != reg['client_id'] or not job['lease'] or \
                    not secrets.compare_digest(job['lease'], lease_token):
                raise Problem(409, 'STALE_WORKER_LEASE')
            if job['status'] in self.TERMINAL:
                return {'status': job['status']}
            if new_status == 'WAITING_PRINT_CONFIRMATION':
                self.broker.db.execute(
                    "UPDATE jobs SET status='WAITING_PRINT_CONFIRMATION',"
                    "phase='WAITING_PRINT_CONFIRMATION',reason='WAITING_PRINT',print_attempted=1,"
                    "worker=NULL,lease=NULL,lease_until=NULL,updated=? WHERE id=?", (now, job['id']))
                self.broker._event(job['id'], 'WAITING_PRINT_CONFIRMATION', 'CLIENT_APP_PRINTED')
                return {'status': 'WAITING_PRINT_CONFIRMATION'}
            self.broker._finish(job, 'NEED_HUMAN', body.get('reason_code') or 'WORKER_ERROR')
            return {'status': 'NEED_HUMAN'}

    def heartbeat(self, body):
        body_fields(body, ('client_id', 'client_pin', 'job_id', 'lease_token'))
        reg = self._authenticate(body)
        now = self.broker.clock()
        with self.broker.lock:
            job = self.broker.db.execute('SELECT * FROM jobs WHERE id=?',
                                         (body['job_id'],)).fetchone()
            if job is None or job['worker'] != reg['client_id'] or not job['lease'] or \
                    not secrets.compare_digest(job['lease'], str(body['lease_token'])):
                raise Problem(409, 'STALE_WORKER_LEASE')
            self.broker.db.execute('UPDATE jobs SET lease_until=?,updated=? WHERE id=?',
                                   (now + self.broker.settings.lease_seconds, now, job['id']))
            self.broker.db.execute('UPDATE client_registrations SET last_seen=? WHERE client_id=?',
                                   (now, reg['client_id']))
            return {'lease_renewed': True}

    def revoke_by_pin(self, pin):
        """Customer pressed 'Đổi mã mới'/closed session: revoke the registration."""
        with self.broker.lock:
            self.broker.db.execute('UPDATE client_registrations SET revoked=1 WHERE pin_hash=?',
                                   (self.pin_hash(pin),))

