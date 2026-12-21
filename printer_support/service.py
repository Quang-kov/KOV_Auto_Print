"""Transactional job broker. Worker credentials never appear in agent responses."""
import json
import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from contextlib import contextmanager
from cryptography.fernet import Fernet

TERMINAL = {"COMPLETED", "FAILED", "NEED_HUMAN", "CANCELLED"}
PHASES = {"CONNECTING", "CHECKING_APP", "INSTALLING_APP", "CHECKING_PRINTER", "INSTALLING_DRIVER", "PRINTING"}
TRANSITIONS = {
    "CONNECTING": {"CHECKING_APP"},
    "CHECKING_APP": {"INSTALLING_APP", "CHECKING_PRINTER"},
    "INSTALLING_APP": {"CHECKING_APP"},
    "CHECKING_PRINTER": {"INSTALLING_DRIVER", "PRINTING"},
    "INSTALLING_DRIVER": {"CHECKING_PRINTER"},
    "PRINTING": {"WAITING_PRINT_CONFIRMATION"},
}
SCENARIOS = {"normal", "missing_app", "reconnect_usb", "admin_required", "unknown_device",
             "connection_failure", "driver_failure"}
REASONS = {
    "RECONNECT_USB": "Vui lòng kiểm tra nguồn máy in và cắm lại dây USB, sau đó xác nhận đã thực hiện.",
    "ADMIN_APPROVAL": "Vui lòng cấp quyền cài đặt trên máy Windows, sau đó xác nhận.",
    "WAITING_PRINT": "Vui lòng kiểm tra bản in thử có ra đúng máy, nội dung và khổ giấy hay không.",
    "CONNECTION_FAILED": "Không kết nối được UltraViewer. Cần chuyên viên kiểm tra.",
    "UNKNOWN_DEVICE": "Thiết bị chưa được nhận diện đủ để tự động xử lý.",
    "DRIVER_FAILED": "Tác vụ driver thất bại. Cần chuyên viên kiểm tra.",
    "PROFILE_NOT_VALIDATED": "Chưa có profile Windows được kiểm chứng cho phiên bản ứng dụng này.",
    "UI_NOT_RECOGNIZED": "Giao diện không khớp profile đã cấu hình. Đã dừng tự động hóa.",
    "WINDOWS_REQUIRED": "Bộ thực thi thực tế cần chạy trên Windows.",
    "PRINTER_NOT_BOUND": "Chưa xác nhận được đúng máy in cần xử lý.",
    "DRIVER_PAYLOAD_MISSING": "Thiếu bộ driver KV804 đã kiểm chứng trên máy thực thi.",
    "PARTIAL_INSTALLATION": "Driver và máy in Windows chưa đồng bộ. Cần chuyên viên kiểm tra.",
    "PRINT_DISPATCH_UNCERTAIN": "Chưa xác nhận được kết quả gửi in. Không tự gửi lại để tránh in trùng.",
    "WORKER_LEASE_EXPIRED": "Bộ thực thi mất liên lạc. Cần kiểm tra máy thực thi trước khi chạy tiếp.",
    "SESSION_EXPIRED": "Phiên kết nối đã hết hạn. Cần tiếp nhận lại phiên hỗ trợ.",
    "PRINT_NOT_CORRECT": "Khách xác nhận bản in chưa đúng. Cần chuyên viên tiếp tục kiểm tra.",
    "DRAWER_NOT_CONFIRMED": "Khách xác nhận két thu ngân không mở được. Cần chuyên viên kiểm tra.",
    "WORKER_ERROR": "Bộ thực thi gặp lỗi. Đã dừng tác vụ.",
    "NO_PROGRESS": "Đã vượt số lần chờ thao tác cho phép. Cần chuyên viên tiếp tục hỗ trợ.",
    "CANCELLED": "Tác vụ đã dừng tại ranh giới an toàn.",
}


class Problem(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def body_fields(body, required=(), optional=()):
    if not isinstance(body, dict) or set(body) - set(required) - set(optional):
        raise Problem(400, "INVALID_FIELDS")
    if any(k not in body for k in required):
        raise Problem(400, "MISSING_FIELDS")


def text_value(value, maximum=160, minimum=1):
    if not isinstance(value, str) or not minimum <= len(value) <= maximum or any(ord(c) < 32 for c in value):
        raise Problem(400, "INVALID_STRING")
    return value


def bool_value(value):
    if type(value) is not bool:
        raise Problem(400, "BOOLEAN_REQUIRED")
    return value


def enum_value(value, choices):
    if not isinstance(value, str) or value not in choices:
        raise Problem(400, "INVALID_ENUM")
    return value


class Broker:
    def __init__(self, settings, clock=time.time):
        self.settings, self.clock = settings, clock
        self.cipher = Fernet(settings.fernet_key.encode())
        self.lock = threading.RLock()
        self.db = sqlite3.connect(settings.database, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS sessions(
          ref TEXT PRIMARY KEY, conversation TEXT NOT NULL, credentials BLOB,
          expires REAL NOT NULL, consent INTEGER NOT NULL, scenario TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS jobs(
          id TEXT PRIMARY KEY, session_ref TEXT NOT NULL REFERENCES sessions(ref),
          conversation TEXT NOT NULL, idem TEXT NOT NULL, request_fingerprint TEXT NOT NULL,
          mode TEXT NOT NULL, printer_type TEXT NOT NULL, app_hint TEXT NOT NULL,
          status TEXT NOT NULL, phase TEXT NOT NULL, reason TEXT, action_code TEXT,
          worker TEXT, lease TEXT, lease_until REAL, cancel_requested INTEGER NOT NULL DEFAULT 0,
          printer_bound INTEGER NOT NULL DEFAULT 0, print_attempted INTEGER NOT NULL DEFAULT 0,
          install_attempted INTEGER NOT NULL DEFAULT 0,
          resolution TEXT, created REAL NOT NULL, updated REAL NOT NULL,
          drawer_status TEXT, drawer_kick_at REAL,
          UNIQUE(conversation, idem));
        CREATE TABLE IF NOT EXISTS workers(id TEXT PRIMARY KEY, blocked INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS events(
          seq INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT NOT NULL, time REAL NOT NULL,
          status TEXT NOT NULL, code TEXT);
        CREATE TABLE IF NOT EXISTS rpa_preparations(
          session_ref TEXT PRIMARY KEY REFERENCES sessions(ref),
          conversation TEXT NOT NULL, request_key TEXT NOT NULL,
          app_hint TEXT NOT NULL, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS remote_captures(
          conversation TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
          session_ref TEXT NOT NULL REFERENCES sessions(ref), created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS client_registrations(
          client_id TEXT PRIMARY KEY, pin_hash TEXT NOT NULL,
          code_hash TEXT NOT NULL UNIQUE, registered REAL NOT NULL,
          expires REAL NOT NULL, last_seen REAL NOT NULL,
          machine TEXT, revoked INTEGER NOT NULL DEFAULT 0);
        ''')
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(jobs)")}
        if "driver_install_attempted" not in columns:
            self.db.execute("ALTER TABLE jobs ADD COLUMN driver_install_attempted INTEGER NOT NULL DEFAULT 0")
        if 'expected_profile_sha256' not in columns:
            self.db.execute('ALTER TABLE jobs ADD COLUMN expected_profile_sha256 TEXT')
        for column, kind in [('drawer_status', 'TEXT'), ('drawer_kick_at', 'REAL')]:
            if column not in columns:
                self.db.execute(f'ALTER TABLE jobs ADD COLUMN {column} {kind}')
        worker_columns = {row[1] for row in self.db.execute('PRAGMA table_info(workers)')}
        for name, kind in [('last_seen', 'REAL'), ('profile_sha256', 'TEXT'),
                           ('remote_runtime_ready', 'INTEGER NOT NULL DEFAULT 0')]:
            if name not in worker_columns:
                self.db.execute(f'ALTER TABLE workers ADD COLUMN {name} {kind}')
        self.db.execute("INSERT OR IGNORE INTO workers(id) VALUES (?)", (settings.worker_id,))

    @contextmanager
    def tx(self):
        with self.lock:
            # Maintenance must survive a rejected request (e.g. stale heartbeat).
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self._sweep()
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def _sweep(self):
        now = self.clock()
        expired = self.db.execute("SELECT * FROM jobs WHERE lease_until IS NOT NULL AND lease_until < ?", (now,)).fetchall()
        for job in expired:
            self.db.execute("UPDATE workers SET blocked=1 WHERE id=?", (job["worker"],))
            self._finish(job, "NEED_HUMAN", "WORKER_LEASE_EXPIRED")
        expired_sessions = self.db.execute("SELECT ref FROM sessions WHERE expires < ? AND credentials IS NOT NULL", (now,)).fetchall()
        for session in expired_sessions:
            for job in self.db.execute("SELECT * FROM jobs WHERE session_ref=?", (session["ref"],)).fetchall():
                if job["status"] not in TERMINAL | {"WAITING_PRINT_CONFIRMATION"}:
                    if job["worker"]:
                        self.db.execute("UPDATE workers SET blocked=1 WHERE id=?", (job["worker"],))
                    self._finish(job, "NEED_HUMAN", "SESSION_EXPIRED")
            self.db.execute("UPDATE sessions SET credentials=NULL WHERE ref=?", (session["ref"],))

    def _event(self, job_id, status, code=None):
        self.db.execute("INSERT INTO events(job,time,status,code) VALUES (?,?,?,?)", (job_id, self.clock(), status, code))

    def _job(self, job_id, conversation=None):
        job = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if job is None or (conversation is not None and job["conversation"] != conversation):
            raise Problem(404, "JOB_NOT_FOUND")
        return job

    def _finish(self, job, status, reason):
        self.db.execute("UPDATE jobs SET status=?,reason=?,action_code=NULL,worker=NULL,lease=NULL,lease_until=NULL,updated=? WHERE id=?",
                        (status, reason, self.clock(), job["id"]))
        self.db.execute("UPDATE sessions SET credentials=NULL WHERE ref=?", (job["session_ref"],))
        self._event(job["id"], status, reason)

    def _public(self, job):
        reason = job["reason"]
        return {"job_id": job["id"], "conversation_id": job["conversation"], "execution_mode": job["mode"],
                "status": job["status"], "reason_code": reason,
                "customer_action": ({"code": job["action_code"], "message": REASONS[job["action_code"]]}
                                    if job["action_code"] else None),
                "message": REASONS.get(reason, ""), "cancel_requested": bool(job["cancel_requested"]),
                "print_attempted": bool(job["print_attempted"]),
                "driver_install_attempted": bool(job["driver_install_attempted"]),
                "execution_scope": "worker_machine" if job["mode"] == "windows_local" else
                                   ("simulation" if job["mode"] == "simulation" else "ultraviewer_remote"),
                "customer_confirmed": job["resolution"] in {"CUSTOMER_CONFIRMED", "SIMULATED_SUCCESS"},
                "physical_print_verified": job["mode"] in {"windows_remote", "windows_local"} and job["resolution"] == "CUSTOMER_CONFIRMED",
                "resolution": job["resolution"],
                "drawer_status": job["drawer_status"],
                "simulation_warning": "Mô phỏng: không kết nối hay in thật." if job["mode"] == "simulation" else None}

    def _parse_remote_session(self, body):
        if self.settings.mode == "windows_local":
            raise Problem(409, "LOCAL_SESSION_REQUIRED")
        body_fields(body, ("conversation_id", "ultraviewer_id", "ultraviewer_password", "customer_consent"), ("simulation_scenario",))
        conversation = text_value(body["conversation_id"])
        remote_id = text_value(body["ultraviewer_id"], 20)
        if not remote_id.isascii() or not remote_id.isdigit() or not 6 <= len(remote_id) <= 15:
            raise Problem(400, "INVALID_ULTRAVIEWER_ID")
        password = text_value(body["ultraviewer_password"], 128)
        if not bool_value(body["customer_consent"]):
            raise Problem(409, "CUSTOMER_CONSENT_REQUIRED")
        scenario = enum_value(body.get("simulation_scenario", "normal"), SCENARIOS)
        if self.settings.mode != "simulation" and scenario != "normal":
            raise Problem(400, "INVALID_SCENARIO")
        return conversation, remote_id, password, scenario

    def _insert_remote_session(self, conversation, remote_id, password, scenario):
        # Called inside a broker transaction; response never includes credentials.
        ref, expires = "rs_" + uuid.uuid4().hex, self.clock() + self.settings.session_ttl_seconds
        sealed = self.cipher.encrypt(json.dumps({"partner_id": remote_id, "password": password}).encode())
        self.db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?)", (ref, conversation, sealed, expires, 1, scenario))
        return {"remote_session_ref": ref, "conversation_id": conversation, "expires_at": expires, "execution_mode": self.settings.mode}

    def create_session(self, body):
        parsed = self._parse_remote_session(body)
        with self.tx():
            return self._insert_remote_session(*parsed)

    def capture_remote_access(self, body):
        """Scoped capture only. Creates neither a connection nor a job."""
        if not self.settings.capture_enabled:
            raise Problem(409, 'REMOTE_CAPTURE_DISABLED')
        body_fields(body, ('conversation_id','ultraviewer_id','ultraviewer_password','customer_consent'))
        conversation, remote_id, password, scenario = self._parse_remote_session(body)
        material = json.dumps([remote_id,password], ensure_ascii=False).encode()
        fingerprint = hmac.new(self.settings.fernet_key.encode(), material, hashlib.sha256).hexdigest()
        with self.tx():
            existing = self.db.execute('SELECT * FROM remote_captures WHERE conversation=?',
                                       (conversation,)).fetchone()
            if existing:
                if not hmac.compare_digest(existing['fingerprint'], fingerprint):
                    raise Problem(409, 'CAPTURE_CREDENTIALS_CONFLICT')
                session = self.db.execute('SELECT * FROM sessions WHERE ref=?',
                                          (existing['session_ref'],)).fetchone()
                if session['credentials'] is None or session['expires'] < self.clock():
                    raise Problem(409, 'CAPTURE_SESSION_NO_LONGER_AVAILABLE')
                result = {'remote_session_ref':session['ref'],'conversation_id':conversation,
                          'expires_at':session['expires'],'execution_mode':self.settings.mode}
            else:
                if self.db.execute('SELECT id FROM jobs WHERE conversation=?',(conversation,)).fetchone():
                    raise Problem(409, 'CAPTURE_CASE_ALREADY_USED')
                if self.db.execute('SELECT ref FROM sessions WHERE conversation=? AND credentials IS NOT NULL',
                                   (conversation,)).fetchone():
                    raise Problem(409, 'CAPTURE_SESSION_ALREADY_EXISTS')
                result = self._insert_remote_session(conversation,remote_id,password,scenario)
                self.db.execute('INSERT INTO remote_captures VALUES (?,?,?,?)',
                    (conversation,fingerprint,result['remote_session_ref'],self.clock()))
            return {**result,'result_type':'remote_access_captured','status':'CAPTURED',
                    'rpa_access_captured':True}

    def create_local_session(self, body):
        body_fields(body, ("conversation_id", "customer_consent", "target_worker_id"))
        if self.settings.mode != "windows_local":
            raise Problem(409, "LOCAL_MODE_REQUIRED")
        conversation = text_value(body["conversation_id"])
        if not bool_value(body["customer_consent"]):
            raise Problem(409, "CUSTOMER_CONSENT_REQUIRED")
        if text_value(body["target_worker_id"]) != self.settings.worker_id:
            raise Problem(409, "TARGET_WORKER_MISMATCH")
        ref, expires = "ls_" + uuid.uuid4().hex, self.clock() + self.settings.session_ttl_seconds
        sealed = self.cipher.encrypt(json.dumps({"local_worker_id": self.settings.worker_id}).encode())
        with self.tx():
            self.db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?)", (ref, conversation, sealed, expires, 1, "normal"))
        return {"local_session_ref": ref, "conversation_id": conversation, "expires_at": expires,
                "execution_mode": "windows_local", "execution_scope": "worker_machine"}

    def _remote_capability_error(self):
        # This gate is evaluated by the broker, never assigned by an LLM.
        if self.settings.mode != 'windows_remote': return 'REMOTE_EXECUTOR_REQUIRED'
        if not self.settings.rpa_remote_enabled: return 'REMOTE_RPA_DISABLED'
        if not self.settings.remote_profile: return 'REMOTE_PROFILE_REQUIRED'
        try:
            from .windows import validate_profile, DriverStop
            path = Path(self.settings.remote_profile)
            raw = path.read_bytes()
            profile = json.loads(raw.decode('utf-8-sig'))
            validate_profile(profile, path.parent, 'RECEIPT')
            proof = profile['validation']
            if (proof['printer_model'].upper() != 'KV804' or proof['printer_port'] != 'USB001' or
                    proof['windows_version'] != 'Windows 11 x64'):
                return 'REMOTE_PROFILE_SCOPE_MISMATCH'
        except (OSError, ValueError, KeyError, TypeError, DriverStop):
            return 'REMOTE_PROFILE_NOT_VALIDATED'
        worker = self.db.execute('SELECT * FROM workers WHERE id=?', (self.settings.worker_id,)).fetchone()
        if worker['blocked']: return 'WORKER_QUARANTINED'
        if worker['last_seen'] is None or self.clock()-worker['last_seen'] > 15:
            return 'WORKER_OFFLINE'
        if worker['profile_sha256'] != hashlib.sha256(raw).hexdigest():
            return 'WORKER_PROFILE_MISMATCH'
        if not worker['remote_runtime_ready']: return 'WORKER_RUNTIME_NOT_READY'
        if self.db.execute('SELECT id FROM jobs WHERE worker=?', (self.settings.worker_id,)).fetchone():
            return 'WORKER_BUSY'
        return None

    def prepare_remote(self, body):
        body_fields(body, ('conversation_id','printer_type','printer_model',
            'connection_type','platform','windows_version','customer_consent'), ('app_installed_hint','remote_session_ref'))
        conversation = text_value(body['conversation_id'])
        ref = text_value(body.get('remote_session_ref',''), minimum=0)
        consent = bool_value(body['customer_consent'])
        kind = enum_value(body['printer_type'], {'RECEIPT','LABEL','DOCUMENT'})
        model = text_value(body['printer_model']).upper()
        connection = enum_value(body['connection_type'], {'USB','LAN','OTHER','UNKNOWN'})
        platform = enum_value(body['platform'], {'WINDOWS','MAC','OTHER','UNKNOWN'})
        windows_version = enum_value(body['windows_version'], {'WINDOWS_11_X64','OTHER','UNKNOWN'})
        hint = enum_value(body.get('app_installed_hint','UNKNOWN'), {'YES','NO','UNKNOWN'})
        reply = {'rpa_remote_ready':False,'rpa_readiness':'UNAVAILABLE','rpa_session_ref':'',
            'rpa_request_key':'','rpa_app_installed_hint':hint,'execution_mode':self.settings.mode,
            'execution_scope':('ultraviewer_remote' if self.settings.mode=='windows_remote' else
                               'simulation' if self.settings.mode=='simulation' else 'worker_machine'),
            'rpa_reason_code':None}
        with self.tx():
            reason = ('CUSTOMER_CONSENT_REQUIRED' if not consent else
                      'RPA_KV804_USB_ONLY' if (kind,model,connection,platform,windows_version)!=('RECEIPT','KV804','USB','WINDOWS','WINDOWS_11_X64')
                      else self._remote_capability_error())
            if not ref and reason is None:
                candidates = self.db.execute('''SELECT * FROM sessions WHERE conversation=?
                    AND credentials IS NOT NULL AND expires>=? AND consent=1 AND ref LIKE 'rs_%' ''',
                    (conversation,self.clock())).fetchall()
                if len(candidates) > 1:
                    reason = 'SESSION_AMBIGUOUS'
                elif len(candidates) == 1:
                    ref = candidates[0]['ref']
            session = self.db.execute('SELECT * FROM sessions WHERE ref=? AND conversation=?', (ref,conversation)).fetchone()
            if reason is None and (session is None or session['credentials'] is None or
                    session['expires'] < self.clock() or not ref.startswith('rs_')):
                reason = 'SESSION_NOT_AVAILABLE'
            if reason:
                return {**reply,'rpa_reason_code':reason}
            existing = self.db.execute('SELECT * FROM rpa_preparations WHERE session_ref=?',(ref,)).fetchone()
            if existing:
                request_key, hint = existing['request_key'], existing['app_hint']
            else:
                request_key = 'rpa_' + hashlib.sha256((conversation+'\0'+ref).encode()).hexdigest()[:40]
                self.db.execute('INSERT INTO rpa_preparations VALUES (?,?,?,?,?)',
                                (ref,conversation,request_key,hint,self.clock()))
            return {**reply,'rpa_remote_ready':True,'rpa_readiness':'READY',
                'rpa_session_ref':ref,'rpa_request_key':request_key,'rpa_app_installed_hint':hint}

    def start(self, body):
        ref_field = "local_session_ref" if self.settings.mode == "windows_local" else "remote_session_ref"
        body_fields(body, ("conversation_id", ref_field, "idempotency_key", "printer_type"), ("app_installed_hint",))
        conversation, ref, idem = (text_value(body[k]) for k in ("conversation_id", ref_field, "idempotency_key"))
        kind = enum_value(body["printer_type"], {"RECEIPT", "LABEL"})
        if self.settings.mode == "windows_local" and kind != "RECEIPT":
            raise Problem(409, "LOCAL_KV804_RECEIPT_ONLY")
        hint = enum_value(body.get("app_installed_hint", "UNKNOWN"), {"YES", "NO", "UNKNOWN"})
        fingerprint = json.dumps([ref, kind, hint])
        with self.tx():
            existing = self.db.execute("SELECT * FROM jobs WHERE conversation=? AND idem=?", (conversation, idem)).fetchone()
            if existing:
                if existing["request_fingerprint"] != fingerprint:
                    raise Problem(409, "IDEMPOTENCY_CONFLICT")
                return self._public(existing)
            session = self.db.execute("SELECT * FROM sessions WHERE ref=? AND conversation=?", (ref, conversation)).fetchone()
            if session is None or session["credentials"] is None or session["expires"] < self.clock():
                raise Problem(409, "SESSION_NOT_AVAILABLE")
            if self.settings.mode == 'windows_remote':
                prepared = self.db.execute('SELECT * FROM rpa_preparations WHERE session_ref=? AND conversation=?',
                                           (ref, conversation)).fetchone()
                if (prepared is None or prepared['request_key'] != idem or kind != 'RECEIPT' or
                        prepared['app_hint'] != hint):
                    raise Problem(409, 'REMOTE_PREPARATION_REQUIRED')
                reason = self._remote_capability_error()
                if reason: raise Problem(409, reason)
                if self.db.execute('SELECT id FROM jobs WHERE conversation=? AND mode=?',
                                   (conversation,'windows_remote')).fetchone():
                    raise Problem(409, 'RPA_JOB_ALREADY_EXISTS')
            active = self.db.execute("SELECT * FROM jobs WHERE conversation=? AND status NOT IN ('COMPLETED','FAILED','NEED_HUMAN','CANCELLED')", (conversation,)).fetchone()
            if active:
                raise Problem(409, "ACTIVE_JOB_EXISTS")
            job_id, now = "job_" + uuid.uuid4().hex, self.clock()
            expected_hash = (hashlib.sha256(Path(self.settings.remote_profile).read_bytes()).hexdigest()
                             if self.settings.mode == 'windows_remote' else None)
            self.db.execute('''INSERT INTO jobs(id,session_ref,conversation,idem,request_fingerprint,mode,printer_type,app_hint,status,phase,created,updated,expected_profile_sha256)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                            (job_id, ref, conversation, idem, fingerprint, self.settings.mode, kind, hint, "QUEUED", "CONNECTING", now, now, expected_hash))
            self._event(job_id, "QUEUED")
            return self._public(self._job(job_id))

    def status(self, job_id, conversation):
        text_value(conversation)
        with self.tx():
            return self._public(self._job(job_id, conversation))

    def cancel(self, job_id, body):
        body_fields(body, ("conversation_id",))
        with self.tx():
            job = self._job(job_id, text_value(body["conversation_id"]))
            if job["status"] in TERMINAL:
                return self._public(job)
            if job["worker"]:
                self.db.execute("UPDATE jobs SET cancel_requested=1,updated=? WHERE id=?", (self.clock(), job_id))
            else:
                self._finish(job, "CANCELLED", "CANCELLED")
            return self._public(self._job(job_id))

    def resume(self, job_id, body):
        body_fields(body, ("conversation_id", "action_code", "customer_done"))
        if not bool_value(body["customer_done"]):
            raise Problem(409, "CUSTOMER_ACTION_NOT_DONE")
        with self.tx():
            job = self._job(job_id, text_value(body["conversation_id"]))
            if job["status"] != "WAITING_CUSTOMER_ACTION" or job["action_code"] != body["action_code"]:
                raise Problem(409, "ACTION_MISMATCH")
            count = self.db.execute("SELECT COUNT(*) FROM events WHERE job=? AND code='CUSTOMER_ACTION_DONE'", (job_id,)).fetchone()[0]
            if count >= 3:
                self._finish(job, "NEED_HUMAN", "NO_PROGRESS")
                return self._public(self._job(job_id))
            self.db.execute("UPDATE jobs SET status='QUEUED',action_code=NULL,reason=NULL,updated=? WHERE id=?", (self.clock(), job_id))
            self._event(job_id, "QUEUED", "CUSTOMER_ACTION_DONE")
            return self._public(self._job(job_id))

    def confirm(self, job_id, body):
        body_fields(body, ("conversation_id", "printed_correctly"))
        printed = bool_value(body["printed_correctly"])
        with self.tx():
            job = self._job(job_id, text_value(body["conversation_id"]))
            if job["status"] == "COMPLETED" and printed:
                # Replay is safe only for a case actually closed by print
                # confirmation; a drawer-closed case must never gain print
                # evidence retroactively.
                if job["resolution"] in {"DRAWER_CONFIRMED", "SIMULATED_SUCCESS"} and \
                        job["drawer_kick_at"] is not None and not job["print_attempted"]:
                    raise Problem(409, "PRINT_CONFIRMATION_NOT_READY")
                return self._public(job)
            if job["status"] != "WAITING_PRINT_CONFIRMATION":
                raise Problem(409, "PRINT_CONFIRMATION_NOT_READY")
            if printed:
                resolution = "SIMULATED_SUCCESS" if job["mode"] == "simulation" else "CUSTOMER_CONFIRMED"
                self.db.execute("UPDATE jobs SET resolution=? WHERE id=?", (resolution, job_id))
                self._finish(job, "COMPLETED", None)
            else:
                self._finish(job, "NEED_HUMAN", "PRINT_NOT_CORRECT")
            return self._public(self._job(job_id))

    def confirm_drawer(self, job_id, body):
        """Terminal confirmation for a drawer-only support case.

        Drawer confirmation is recorded durably and closes the job; it is never
        treated as physical print evidence, and the customer-side confirmation
        must arrive on a fresh turn (customer_confirmed=True). Closing requires
        the job to be waiting on the customer (WAITING_PRINT_CONFIRMATION) or a
        kick pulse already sent for this job (drawer-only case before a print).
        """
        body_fields(body, ("conversation_id", "confirmed_working"))
        confirmed = bool_value(body["confirmed_working"])
        with self.tx():
            job = self._job(job_id, text_value(body["conversation_id"]))
            if job["status"] == "COMPLETED" and confirmed:
                return self._public(job)
            closable = job["status"] == "WAITING_PRINT_CONFIRMATION" or \
                job["drawer_kick_at"] is not None
            if not closable:
                raise Problem(409, "DRAWER_CONFIRMATION_NOT_READY")
            if confirmed:
                # Drawer verdict stays distinct from print-success resolutions in
                # every mode; simulation is already flagged by execution_mode.
                self.db.execute("UPDATE jobs SET resolution='DRAWER_CONFIRMED' WHERE id=?", (job_id,))
                self._finish(job, "COMPLETED", None)
            else:
                self._finish(job, "NEED_HUMAN", "DRAWER_NOT_CONFIRMED")
            return self._public(self._job(job_id))

    def _owned(self, job_id, body):
        text_value(body["worker_id"])
        text_value(body["lease_token"])
        job = self._job(job_id)
        if job["worker"] != body["worker_id"] or not job["lease"] or not secrets.compare_digest(job["lease"], body["lease_token"]):
            raise Problem(409, "STALE_WORKER_LEASE")
        return job

    def claim(self, body):
        body_fields(body, ("worker_id",), ('profile_sha256','remote_runtime_ready'))
        worker_id = text_value(body["worker_id"])
        profile_hash = body.get('profile_sha256')
        runtime_ready = bool_value(body.get('remote_runtime_ready', False))
        if profile_hash is not None:
            if not isinstance(profile_hash,str) or len(profile_hash)!=64 or any(c not in '0123456789abcdef' for c in profile_hash):
                raise Problem(400, 'INVALID_PROFILE_HASH')
        if worker_id != self.settings.worker_id:
            raise Problem(403, "WORKER_NOT_REGISTERED")
        with self.tx():
            self.db.execute('UPDATE workers SET last_seen=?,profile_sha256=?,remote_runtime_ready=? WHERE id=?',
                            (self.clock(),profile_hash,int(runtime_ready),worker_id))
            if self.db.execute("SELECT blocked FROM workers WHERE id=?", (worker_id,)).fetchone()[0]:
                raise Problem(409, "WORKER_QUARANTINED")
            if self.db.execute("SELECT id FROM jobs WHERE worker=?", (worker_id,)).fetchone():
                return {"job": None}
            job = self.db.execute(
                "SELECT * FROM jobs WHERE status='QUEUED' AND conversation NOT IN "
                "(SELECT conversation FROM client_registrations) ORDER BY created LIMIT 1").fetchone()
            if not job:
                return {"job": None}
            if job['mode'] == 'windows_remote':
                reason = self._remote_capability_error()
                if not reason and job['expected_profile_sha256'] != profile_hash:
                    reason = 'WORKER_PROFILE_MISMATCH'
                if reason:
                    self._finish(job, 'NEED_HUMAN', reason)
                    return {'job': None}
            session = self.db.execute("SELECT * FROM sessions WHERE ref=?", (job["session_ref"],)).fetchone()
            if session["credentials"] is None:
                self._finish(job, "NEED_HUMAN", "SESSION_EXPIRED")
                return {"job": None}
            lease = secrets.token_urlsafe(32)
            self.db.execute("UPDATE jobs SET worker=?,lease=?,lease_until=?,status=?,updated=? WHERE id=?",
                            (worker_id, lease, self.clock()+self.settings.lease_seconds, job["phase"], self.clock(), job["id"]))
            self._event(job["id"], job["phase"])
            action_done = self.db.execute("SELECT COUNT(*) FROM events WHERE job=? AND code='CUSTOMER_ACTION_DONE'", (job["id"],)).fetchone()[0]
            return {"job": {"job_id": job["id"], "lease_token": lease, "phase": job["phase"], "execution_mode": job["mode"],
                            "printer_type": job["printer_type"], "app_installed_hint": job["app_hint"],
                            "scenario": session["scenario"], "customer_actions_done": action_done,
                            "install_attempted": bool(job["install_attempted"]),
                            "driver_install_attempted": bool(job["driver_install_attempted"]),
                            "assigned_worker_id": worker_id,
                            "expected_profile_sha256": job['expected_profile_sha256'],
                            "connection": json.loads(self.cipher.decrypt(session["credentials"]))}}

    def heartbeat(self, job_id, body):
        body_fields(body, ("worker_id", "lease_token"))
        with self.tx():
            job = self._owned(job_id, body)
            self.db.execute("UPDATE jobs SET lease_until=? WHERE id=?", (self.clock()+self.settings.lease_seconds, job_id))
            self.db.execute('UPDATE workers SET last_seen=? WHERE id=?',(self.clock(),body['worker_id']))
            return {"cancel_requested": bool(job["cancel_requested"])}

    def worker_event(self, job_id, body):
        body_fields(body, ("worker_id", "lease_token", "status"), ("reason_code", "printer_bound", "print_attempted"))
        target = enum_value(body["status"], PHASES | {"WAITING_CUSTOMER_ACTION", "WAITING_PRINT_CONFIRMATION", "FAILED", "NEED_HUMAN", "CANCELLED"})
        reason = body.get("reason_code")
        if reason is not None:
            enum_value(reason, REASONS)
        with self.tx():
            job = self._owned(job_id, body)
            if job["cancel_requested"]:
                if target in PHASES:
                    raise Problem(409, "CANCEL_REQUESTED")
                target, reason = "CANCELLED", "CANCELLED"
            if target in {"FAILED", "NEED_HUMAN", "CANCELLED"}:
                if reason not in REASONS:
                    raise Problem(400, "INVALID_REASON")
                self._finish(job, target, reason)
            elif target == "WAITING_CUSTOMER_ACTION":
                if reason not in {"RECONNECT_USB", "ADMIN_APPROVAL"} or job["status"] not in {"CONNECTING", "CHECKING_APP", "INSTALLING_APP", "CHECKING_PRINTER", "INSTALLING_DRIVER"}:
                    raise Problem(409, "INVALID_CUSTOMER_WAIT")
                self.db.execute("UPDATE jobs SET status=?,reason=?,action_code=?,phase=?,worker=NULL,lease=NULL,lease_until=NULL,updated=? WHERE id=?",
                                (target, reason, reason, "CHECKING_APP" if job["status"] == "INSTALLING_APP" else
                                 ("CHECKING_PRINTER" if job["status"] == "INSTALLING_DRIVER" else job["status"]), self.clock(), job_id))
                self._event(job_id, target, reason)
            else:
                if target not in TRANSITIONS.get(job["status"], set()):
                    raise Problem(409, "INVALID_TRANSITION")
                bound, attempted = job["printer_bound"], job["print_attempted"]
                if "printer_bound" in body:
                    bound = int(bool_value(body["printer_bound"]))
                if "print_attempted" in body:
                    attempted = int(bool_value(body["print_attempted"]))
                if target == "PRINTING" and not bound:
                    raise Problem(409, "PRINTER_BINDING_REQUIRED")
                if target == "WAITING_PRINT_CONFIRMATION" and not attempted:
                    raise Problem(409, "PRINT_ATTEMPT_REQUIRED")
                release = target == "WAITING_PRINT_CONFIRMATION"
                if target == "INSTALLING_APP":
                    self.db.execute("UPDATE jobs SET install_attempted=1 WHERE id=?", (job_id,))
                if target == "INSTALLING_DRIVER":
                    self.db.execute("UPDATE jobs SET driver_install_attempted=1 WHERE id=?", (job_id,))
                self.db.execute("UPDATE jobs SET status=?,phase=?,reason=?,printer_bound=?,print_attempted=?,worker=?,lease=?,lease_until=?,updated=? WHERE id=?",
                                (target, target, "WAITING_PRINT" if release else None, bound, attempted,
                                 None if release else job["worker"], None if release else job["lease"],
                                 None if release else self.clock()+self.settings.lease_seconds, self.clock(), job_id))
                if release:
                    self.db.execute("UPDATE sessions SET credentials=NULL WHERE ref=?", (job["session_ref"],))
                self._event(job_id, target)
            return self._public(self._job(job_id))

    def reset_worker(self, body):
        body_fields(body, ("worker_id", "desktop_checked"))
        if body["worker_id"] != self.settings.worker_id or not bool_value(body["desktop_checked"]):
            raise Problem(409, "DESKTOP_CHECK_REQUIRED")
        with self.tx():
            if self.db.execute("SELECT id FROM jobs WHERE worker=?", (body["worker_id"],)).fetchone():
                raise Problem(409, "WORKER_BUSY")
            self.db.execute("UPDATE workers SET blocked=0 WHERE id=?", (body["worker_id"],))
            return {"worker_id": body["worker_id"], "ready": True}

    def close(self):
        self.db.close()

    def sweep(self):
        """Purge expired credentials even when no customer request arrives."""
        with self.tx():
            pass