"""Three MCP tools connected to the existing broker and native KV804 worker.

Lab scope: grants originate only in the protected console on the worker PC.
No tool accepts commands, paths, UltraViewer passwords or conversation IDs.
"""
import hashlib
import secrets
import threading
import uuid
from .service import Problem, bool_value

TERMINAL = {'COMPLETED','FAILED','NEED_HUMAN','CANCELLED'}

class ExecutionService:
    def __init__(self, broker, ready=lambda: {'ready':True,'reason_code':None}):
        if broker.settings.mode not in {'simulation','windows_local'}:
            raise ValueError('EXECUTOR_LOCAL_LAB_REQUIRED')
        self.broker,self.readiness=broker,ready
        self.lock=threading.RLock()
        self.runtime_error=None
        self.worker_alive=False
        with broker.lock:
            broker.db.execute('''CREATE TABLE IF NOT EXISTS mcp_execution_grants(
              code_hash TEXT PRIMARY KEY, conversation TEXT NOT NULL UNIQUE,
              session_ref TEXT NOT NULL, idem TEXT NOT NULL UNIQUE,
              created REAL NOT NULL, expires REAL NOT NULL,
              revoked INTEGER NOT NULL DEFAULT 0, job_id TEXT)''')
            broker.db.execute('''CREATE TABLE IF NOT EXISTS mcp_pin_aliases(
              pin_hash TEXT PRIMARY KEY, code_hash TEXT NOT NULL,
              created REAL NOT NULL, expires REAL NOT NULL)''')
            broker.db.execute('''CREATE TABLE IF NOT EXISTS job_targets(
              job_id TEXT PRIMARY KEY, device_id TEXT NOT NULL,
              display_name TEXT, category TEXT, connection TEXT, port TEXT)''')

    def _resolve_code_hash(self, code):
        if not isinstance(code,str):raise Problem(404,'SUPPORT_SESSION_NOT_FOUND')
        clean=code.strip()
        if clean.startswith('ps_') and len(clean)==35:
            return hashlib.sha256(clean.encode('utf-8')).hexdigest()
        if clean.isdigit() and len(clean)==6:
            p_hash=hashlib.sha256(('pin_'+clean).encode('utf-8')).hexdigest()
            with self.broker.lock:
                row=self.broker.db.execute('SELECT code_hash FROM mcp_pin_aliases WHERE pin_hash=? AND expires>=?',
                    (p_hash,self.broker.clock())).fetchone()
                if row:return row['code_hash']
        raise Problem(404,'SUPPORT_SESSION_NOT_FOUND')

    @staticmethod
    def _digest(code):
        if not isinstance(code,str) or not code.startswith('ps_') or len(code)!=35:
            raise Problem(404,'SUPPORT_SESSION_NOT_FOUND')
        return hashlib.sha256(code.encode('utf-8')).hexdigest()

    def _grant(self, code, active=False):
        c_hash=self._resolve_code_hash(code)
        with self.broker.lock:
            row=self.broker.db.execute('SELECT * FROM mcp_execution_grants WHERE code_hash=?',
                (c_hash,)).fetchone()
        if row is None:raise Problem(404,'SUPPORT_SESSION_NOT_FOUND')
        if active:
            if row['revoked']:raise Problem(409,'SUPPORT_PERMISSION_REVOKED')
            if row['expires'] < self.broker.clock():raise Problem(409,'SUPPORT_SESSION_EXPIRED')
        return row

    def grant_from_local_console(self, install_and_print_consent, allow_concurrent=False):
        """Called by localhost console or multi-client cloud broker, never registered as an MCP tool."""
        if not bool_value(install_and_print_consent):raise Problem(409,'CUSTOMER_CONSENT_REQUIRED')
        with self.lock:
            if self.runtime_error:raise Problem(409,'WORKER_UNAVAILABLE')
            if not self.worker_alive:raise Problem(409,'WORKER_UNAVAILABLE')
            ready=self.readiness()
            if ready.get('ready') is not True:raise Problem(409,ready.get('reason_code') or 'EXECUTOR_NOT_READY')
            now=self.broker.clock()
            if not allow_concurrent:
                with self.broker.lock:
                    active=self.broker.db.execute('''SELECT g.code_hash FROM mcp_execution_grants g
                      LEFT JOIN jobs j ON j.id=g.job_id WHERE
                      (g.job_id IS NULL AND g.revoked=0 AND g.expires>=?) OR
                      (j.status NOT IN ('COMPLETED','FAILED','NEED_HUMAN','CANCELLED'))''',(now,)).fetchone()
                if active:raise Problem(409,'ACTIVE_SUPPORT_SESSION_EXISTS')
            conversation='conv_EXEC_LAB_'+uuid.uuid4().hex
            if self.broker.settings.mode=='windows_local':
                session=self.broker.create_local_session({'conversation_id':conversation,
                    'customer_consent':True,'target_worker_id':self.broker.settings.worker_id})
                ref=session['local_session_ref']
            else:
                session=self.broker.create_session({'conversation_id':conversation,'ultraviewer_id':'123456789',
                    'ultraviewer_password':'EXECUTOR_SIMULATION_ONLY','customer_consent':True})
                ref=session['remote_session_ref']
            code='ps_'+secrets.token_hex(16)
            pin=f'{secrets.randbelow(900000)+100000}'
            pin_hash=hashlib.sha256(('pin_'+pin).encode('utf-8')).hexdigest()
            c_hash=self._digest(code)
            with self.broker.lock:
                self.broker.db.execute('INSERT INTO mcp_execution_grants VALUES (?,?,?,?,?,?,0,NULL)',
                    (c_hash,conversation,ref,'exec_'+uuid.uuid4().hex,now,session['expires_at']))
                self.broker.db.execute('INSERT OR REPLACE INTO mcp_pin_aliases VALUES (?,?,?,?)',
                    (pin_hash,c_hash,now,session['expires_at']))
            return {'support_session_code':code,'short_pin':pin,'customer_code':pin,
                'expires_at':session['expires_at'],'execution_mode':self.broker.settings.mode,
                'execution_scope':'worker_machine' if self.broker.settings.mode=='windows_local' else 'simulation',
                'permission':'KV804_USB001_INSTALL_AND_ONE_TEST_PRINT',
                'message':'Permission granted; no job has started.'}

    def _job(self, row):
        if row['job_id']:return self.broker.status(row['job_id'],row['conversation'])
        # Recover after a crash between broker.start() commit and grant pointer commit.
        with self.broker.lock:
            job=self.broker.db.execute('SELECT id FROM jobs WHERE conversation=? AND idem=?',
                (row['conversation'],row['idem'])).fetchone()
            if job:self.broker.db.execute('UPDATE mcp_execution_grants SET job_id=? WHERE code_hash=?',
                (job['id'],row['code_hash']))
        return self.broker.status(job['id'],row['conversation']) if job else None

    def _public(self, row, job=None):
        job=job or self._job(row)
        common={'lab_only':True,'scope':'this_worker_pc','execution_mode':self.broker.settings.mode,
            'remote_customer_execution_verified':False,'permission_revoked':bool(row['revoked']),
            'permission_expired':row['expires'] < self.broker.clock(),
            'physical_print_verified':False,'worker_alive':self.worker_alive,
            'reason_code':'WORKER_UNAVAILABLE' if not self.worker_alive or self.runtime_error else None}
        # SCAN view: always present so the agent can read devices before START.
        scan=self._scan_view(row)
        common['scan']=scan
        # Spec shape: also expose top-level for the webhook contract.
        common['detected_devices']=scan['detected_devices']
        common['recommended_device_id']=scan['recommended_device_id']
        common['recommended_plan']=scan['recommended_plan']
        if not job:
            result={**common,'status':'AUTHORIZED_NOT_STARTED','job_id':None}
            if scan.get('recommended_device_id') is not None:
                result['status']='READY_TO_START'
            return result
        # Never emit credentials, backend session refs, raw evidence or executable paths.
        fields={'job_id','status','reason_code','customer_action','execution_scope',
            'cancel_requested','print_attempted','driver_install_attempted','customer_confirmed',
            'physical_print_verified','resolution','simulation_warning','execution_mode','drawer_status'}
        return {**common,**{k:v for k,v in job.items() if k in fields}}

    def _scan_view(self, row):
        """detected_devices + recommendation for this session (empty-safe)."""
        devices=self._registered_devices(row)
        thermal=[d for d in devices if d.get('category') in {'thermal_receipt','label_barcode'}]
        recommended=next((d['device_id'] for d in devices if d.get('recommended')),None)
        if recommended is None and thermal:
            recommended=thermal[0]['device_id']
        if recommended is not None:
            device=next((d for d in devices if d['device_id']==recommended),thermal[0])
            plan=self._plan_text(device)
        else:
            plan=('Không tìm thấy máy in hóa đơn/tem nào. Vui lòng kiểm tra nguồn máy in, '
                  'cắm lại dây USB hoặc dây mạng, sau đó mở lại app.')
        return {'detected_devices':devices,'recommended_device_id':recommended,
                'recommended_plan':plan}

    @staticmethod
    def _plan_text(device):
        from .hardware_scanner import build_plan
        return build_plan(device)

    def _resolved_target_device(self, row, target_device_id):
        """SCAN→CONFIRM→EXECUTE target resolution with the A4/virtual lock.

        Returns (device, error_reason). Never recommends or accepts
        office_a4/virtual queues as a receipt-printing target. The lock only
        applies when the client app delivered a scan: a session with no scan
        at all keeps the legacy lab-worker path.
        """
        devices = self._registered_devices(row)
        scanned = bool(devices)
        thermal = [d for d in devices
                   if d.get('category') in {'thermal_receipt', 'label_barcode'}]
        if target_device_id:
            if not isinstance(target_device_id, str) or len(target_device_id) > 80:
                return None, 'INVALID_TARGET_DEVICE'
            device = next((d for d in devices if d.get('device_id') == target_device_id), None)
            if device is None:
                return None, 'TARGET_DEVICE_NOT_FOUND'
            if device.get('category') in {'office_a4', 'virtual'}:
                # Hard lock: an office/virtual printer can never be a bill target.
                return None, 'OFFICE_PRINTER_NOT_SUPPORTED'
            return device, None
        if scanned and not thermal:
            return None, 'NO_THERMAL_PRINTER_FOUND'
        if not thermal:
            return None, None
        recommended = next((d for d in thermal if d.get('recommended')), None)
        return (recommended or thermal[0]), None

    def _registered_devices(self, row):
        with self.broker.lock:
            reg = self.broker.db.execute(
                'SELECT * FROM client_registrations WHERE code_hash=?',
                (row['code_hash'],)).fetchone()
        if reg is None:
            return []
        import json as _json
        raw = reg['detected_devices'] if 'detected_devices' in reg.keys() else None
        if not raw:
            return []
        try:
            devices = _json.loads(raw)
            return devices if isinstance(devices, list) else []
        except (ValueError, TypeError):
            return []

    def start(self, support_session_code, customer_consent, target_device_id=None):
        if not bool_value(customer_consent):raise Problem(409,'CUSTOMER_CONSENT_REQUIRED')
        with self.lock:
            row=self._grant(support_session_code,active=True)
            job=self._job(row)
            if job:return self._public(row,job)  # replay never installs/prints again
            if not self.worker_alive or self.runtime_error:raise Problem(409,'WORKER_UNAVAILABLE')
            ready=self.readiness()
            if ready.get('ready') is not True:raise Problem(409,ready.get('reason_code') or 'EXECUTOR_NOT_READY')
            device, error = self._resolved_target_device(row, target_device_id)
            if error:
                raise Problem(409, error)
            ref_key='local_session_ref' if self.broker.settings.mode=='windows_local' else 'remote_session_ref'
            job=self.broker.start({'conversation_id':row['conversation'],ref_key:row['session_ref'],
                'idempotency_key':row['idem'],'printer_type':'RECEIPT','app_installed_hint':'UNKNOWN'})
            if device:
                with self.broker.lock:
                    self.broker.db.execute(
                        'INSERT OR REPLACE INTO job_targets(job_id,device_id,display_name,category,connection,port) '
                        'VALUES (?,?,?,?,?,?)',
                        (job['job_id'], device.get('device_id'), device.get('display_name'),
                         device.get('category'), device.get('connection'), device.get('port')))
            with self.broker.lock:self.broker.db.execute('UPDATE mcp_execution_grants SET job_id=? WHERE code_hash=?',
                (job['job_id'],row['code_hash']))
            return self._public(row,job)

    def status(self, support_session_code):
        with self.lock:
            row=self._grant(support_session_code)
            return self._public(row)

    def _kick_drawer(self, row, job):
        from .cash_drawer import create_drawer_kick_command, diagnose_cash_drawer
        if self.broker.settings.mode == 'windows_local':
            try:
                from .local_kv804 import WindowsBridge, load_profile
                profile = load_profile()
                bridge = WindowsBridge(profile)
                bridge.request('OPEN_DRAWER')
                return {'status': 'KICK_PULSE_SENT', 'pin': 2, 'esc_pos': '\\x1b\\x70\\x00\\x19\\xfa'}
            except Exception as e:
                diag = diagnose_cash_drawer(printer_ready=False)
                return {'status': 'KICK_FAILED', 'error': str(e), 'diagnosis': diag}
        else:
            return {'status': 'KICK_PULSE_SENT_SIMULATED', 'pin': 2, 'esc_pos': '\\x1b\\x70\\x00\\x19\\xfa'}

    DRAWER_STATUS = {'DRAWER_OK': 'DRAWER_CONFIRMED_WORKING', 'DRAWER_FAILED': 'DRAWER_NEEDS_INSPECTION'}

    def update(self, support_session_code, action, customer_confirmed):
        bool_value(customer_confirmed)
        if action not in {'PRINT_OK','PRINT_FAILED','USB_RECONNECTED','ADMIN_APPROVED','CANCEL','DRAWER_KICK','DRAWER_OK','DRAWER_FAILED'}:
            raise Problem(400,'INVALID_ACTION')
        with self.lock:
            row=self._grant(support_session_code,active=action!='CANCEL')
            job=self._job(row)
            if action=='CANCEL':
                # Revocation becomes durable before the cancellation request.
                with self.broker.lock:self.broker.db.execute('UPDATE mcp_execution_grants SET revoked=1 WHERE code_hash=?',
                    (row['code_hash'],))
                if job:job=self.broker.cancel(job['job_id'],{'conversation_id':row['conversation']})
                else:
                    with self.broker.lock:self.broker.db.execute('UPDATE sessions SET credentials=NULL WHERE ref=?',
                        (row['session_ref'],))
                return self._public(self._grant(support_session_code),job)
            if customer_confirmed is not True:raise Problem(409,'FRESH_CUSTOMER_CONFIRMATION_REQUIRED')
            if not job:raise Problem(409,'JOB_NOT_STARTED')
            if action in {'PRINT_OK','PRINT_FAILED'}:
                job=self.broker.confirm(job['job_id'],{'conversation_id':row['conversation'],
                    'printed_correctly':action=='PRINT_OK'})
            elif action == 'DRAWER_KICK':
                with self.broker.lock:
                    persisted=self.broker.db.execute('SELECT drawer_status,drawer_kick_at FROM jobs WHERE id=?',
                        (job['job_id'],)).fetchone()
                    if persisted['drawer_kick_at'] is not None:
                        # Replay: never fire the solenoid a second time.
                        kick_res={'status':persisted['drawer_status'] or 'KICK_PULSE_SENT','replayed':True}
                    else:
                        kick_res=self._kick_drawer(row, job)
                        self.broker.db.execute(
                            'UPDATE jobs SET drawer_status=?,drawer_kick_at=?,updated=? WHERE id=?',
                            (kick_res.get('status'),self.broker.clock(),self.broker.clock(),job['job_id']))
                        self.broker._event(job['job_id'],'DRAWER_KICK',kick_res.get('status'))
                pub=self._public(row,job)
                pub['drawer_kick_result']=kick_res
                return pub
            elif action in self.DRAWER_STATUS:
                # Fresh customer confirmation closes the drawer case at a real
                # terminal state; the drawer verdict is stored durably and later
                # status reads keep showing it. A drawer confirmation is never
                # print evidence: physical_print_verified stays untouched.
                with self.broker.lock:
                    self.broker.db.execute('UPDATE jobs SET drawer_status=? WHERE id=?',
                        (self.DRAWER_STATUS[action],job['job_id']))
                job=self.broker.confirm_drawer(job['job_id'],{'conversation_id':row['conversation'],
                    'confirmed_working':action=='DRAWER_OK'})
            else:
                expected='RECONNECT_USB' if action=='USB_RECONNECTED' else 'ADMIN_APPROVAL'
                job=self.broker.resume(job['job_id'],{'conversation_id':row['conversation'],
                    'action_code':expected,'customer_done':True})
            return self._public(row,job)
