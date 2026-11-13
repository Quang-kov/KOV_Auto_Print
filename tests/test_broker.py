import json
import tempfile
import unittest
from pathlib import Path
from cryptography.fernet import Fernet
from printer_support.config import Settings
from printer_support.service import Broker, Problem


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.now = 1000
        self.settings = Settings(str(Path(self.temp.name)/"test.db"), Fernet.generate_key().decode(),
                                 "i"*40, "a"*40, "w"*40, lease_seconds=30, session_ttl_seconds=60)
        self.broker = Broker(self.settings, lambda: self.now)
        self.worker = {"worker_id": self.settings.worker_id}

    def tearDown(self):
        self.broker.close()
        self.temp.cleanup()

    def rejected(self, code, fn, *args, **kwargs):
        with self.assertRaises(Problem) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def session(self, conversation="chat", **extra):
        return self.broker.create_session({"conversation_id":conversation, "ultraviewer_id":"987654321",
                    "ultraviewer_password":"LAB_ONLY_PASSWORD", "customer_consent":True, **extra})

    def job(self, conversation="chat", **extra):
        session = self.session(conversation)
        payload = {"conversation_id":conversation, "remote_session_ref":session["remote_session_ref"],
                   "idempotency_key":"request-1", "printer_type":"RECEIPT", **extra}
        return self.broker.start(payload), payload

    def claim(self):
        result = self.broker.claim(self.worker)["job"]
        return result, {**self.worker, "lease_token":result["lease_token"]}

    def event(self, job, auth, status, **fields):
        return self.broker.worker_event(job["job_id"], {**auth, "status":status, **fields})

    def to_print_wait(self):
        job, _ = self.job()
        _, auth = self.claim()
        self.event(job, auth, "CHECKING_APP")
        self.event(job, auth, "CHECKING_PRINTER")
        self.event(job, auth, "PRINTING", printer_bound=True)
        self.event(job, auth, "WAITING_PRINT_CONFIRMATION", print_attempted=True)
        return job

    def test_consent_cannot_be_string(self):
        self.rejected("BOOLEAN_REQUIRED", self.session, customer_consent="true")

    def test_consent_false_rejected(self):
        self.rejected("CUSTOMER_CONSENT_REQUIRED", self.session, customer_consent=False)

    def test_id_validation(self):
        for value in ["123", "letters123", "１２３４５６７"]:
            with self.subTest(value=value):
                self.rejected("INVALID_ULTRAVIEWER_ID", self.session, ultraviewer_id=value)

    def test_credentials_encrypted_at_rest(self):
        session = self.session()
        sealed = self.broker.db.execute("SELECT credentials FROM sessions").fetchone()[0]
        self.assertNotIn(b"LAB_ONLY_PASSWORD", sealed)
        self.assertNotIn(b"987654321", sealed)
        self.assertIn("LAB_ONLY_PASSWORD", self.broker.cipher.decrypt(sealed).decode())
        self.assertNotIn("LAB_ONLY_PASSWORD", json.dumps(session))

    def test_public_status_has_no_secrets(self):
        job, _ = self.job()
        serialized = json.dumps(self.broker.status(job["job_id"], "chat"))
        for secret in ["LAB_ONLY_PASSWORD", "987654321", "lease_token", "fernet_key"]:
            self.assertNotIn(secret, serialized)

    def test_start_rejects_raw_credentials(self):
        job, payload = self.job()
        self.rejected("INVALID_FIELDS", self.broker.start, {**payload,"ultraviewer_password":"secret"})

    def test_session_bound_to_conversation(self):
        session = self.session("other")
        self.rejected("SESSION_NOT_AVAILABLE", self.broker.start, {"conversation_id":"chat",
            "remote_session_ref":session["remote_session_ref"], "idempotency_key":"request", "printer_type":"LABEL"})

    def test_idempotent_replay(self):
        job, payload = self.job()
        self.assertEqual(job["job_id"], self.broker.start(payload)["job_id"])
        self.assertEqual(1, self.broker.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])

    def test_idempotency_conflict(self):
        _, payload = self.job()
        self.rejected("IDEMPOTENCY_CONFLICT", self.broker.start, {**payload,"printer_type":"LABEL"})

    def test_one_active_job_per_conversation(self):
        _, payload = self.job()
        self.rejected("ACTIVE_JOB_EXISTS", self.broker.start, {**payload,"idempotency_key":"request-2"})

    def test_invalid_printer_type(self):
        self.rejected("INVALID_ENUM", self.job, printer_type="ANY")

    def test_unknown_fields_rejected(self):
        self.rejected("INVALID_FIELDS", self.session, command="arbitrary shell")

    def test_worker_credentials_only_on_claim(self):
        self.job()
        claimed, _ = self.claim()
        self.assertEqual(claimed["connection"]["password"], "LAB_ONLY_PASSWORD")

    def test_single_desktop_cannot_claim_two_jobs(self):
        self.job("first")
        self.job("second")
        self.claim()
        self.assertIsNone(self.broker.claim(self.worker)["job"])

    def test_unregistered_worker_rejected(self):
        self.rejected("WORKER_NOT_REGISTERED", self.broker.claim, {"worker_id":"someone"})

    def test_wrong_lease_cannot_mutate(self):
        job, _ = self.job()
        _, auth = self.claim()
        self.rejected("STALE_WORKER_LEASE", self.broker.heartbeat, job["job_id"], {**auth,"lease_token":"wrong"})

    def test_expired_lease_quarantine_survives_rejected_heartbeat(self):
        job, _ = self.job()
        _, auth = self.claim()
        self.now += 31
        self.rejected("STALE_WORKER_LEASE", self.broker.heartbeat, job["job_id"], auth)
        state = self.broker.status(job["job_id"], "chat")
        self.assertEqual(state["reason_code"], "WORKER_LEASE_EXPIRED")
        self.rejected("WORKER_QUARANTINED", self.broker.claim, self.worker)
        self.assertIsNone(self.broker.db.execute("SELECT credentials FROM sessions").fetchone()[0])

    def test_expired_session_purged_without_customer_request(self):
        self.session()
        self.now += 61
        self.broker.sweep()
        self.assertIsNone(self.broker.db.execute("SELECT credentials FROM sessions").fetchone()[0])

    def test_expired_queued_session_cannot_execute(self):
        job, _ = self.job()
        self.now += 61
        self.assertIsNone(self.broker.claim(self.worker)["job"])
        self.assertEqual(self.broker.status(job["job_id"],"chat")["reason_code"], "SESSION_EXPIRED")

    def test_reset_requires_operator_check(self):
        self.rejected("DESKTOP_CHECK_REQUIRED", self.broker.reset_worker, {**self.worker,"desktop_checked":False})

    def test_busy_worker_cannot_be_reset(self):
        self.job()
        self.claim()
        self.rejected("WORKER_BUSY", self.broker.reset_worker, {**self.worker,"desktop_checked":True})

    def test_reset_after_expiry_does_not_requeue_job(self):
        job, _ = self.job()
        self.claim()
        self.now += 31
        self.broker.reset_worker({**self.worker,"desktop_checked":True})
        self.assertIsNone(self.broker.claim(self.worker)["job"])
        self.assertEqual(self.broker.status(job["job_id"],"chat")["status"], "NEED_HUMAN")

    def test_worker_cannot_report_completed(self):
        job, _ = self.job()
        _, auth = self.claim()
        self.rejected("INVALID_ENUM", self.event, job, auth, "COMPLETED")

    def test_invalid_transition_rejected(self):
        job, _ = self.job()
        _, auth = self.claim()
        self.rejected("INVALID_TRANSITION", self.event, job, auth, "PRINTING", printer_bound=True)

    def test_print_requires_binding(self):
        job, _ = self.job()
        _, auth = self.claim()
        self.event(job, auth, "CHECKING_APP")
        self.event(job, auth, "CHECKING_PRINTER")
        self.rejected("PRINTER_BINDING_REQUIRED", self.event, job, auth, "PRINTING")

    def test_confirmation_wait_requires_attempt(self):
        job, _ = self.job()
        _, auth = self.claim()
        self.event(job, auth, "CHECKING_APP")
        self.event(job, auth, "CHECKING_PRINTER")
        self.event(job, auth, "PRINTING", printer_bound=True)
        self.rejected("PRINT_ATTEMPT_REQUIRED", self.event, job, auth, "WAITING_PRINT_CONFIRMATION")

    def test_binding_requires_native_boolean(self):
        job, _ = self.job()
        _, auth = self.claim()
        self.event(job, auth, "CHECKING_APP")
        self.event(job, auth, "CHECKING_PRINTER")
        self.rejected("BOOLEAN_REQUIRED", self.event, job, auth, "PRINTING", printer_bound="true")

    def test_status_conversation_mismatch(self):
        job, _ = self.job()
        self.rejected("JOB_NOT_FOUND", self.broker.status, job["job_id"], "other")

    def test_confirm_before_print_rejected(self):
        job, _ = self.job()
        self.rejected("PRINT_CONFIRMATION_NOT_READY", self.broker.confirm, job["job_id"], {"conversation_id":"chat","printed_correctly":True})

    def test_simulated_success_never_claims_physical_print(self):
        job = self.to_print_wait()
        body = {"conversation_id":"chat","printed_correctly":True}
        result = self.broker.confirm(job["job_id"],body)
        self.assertEqual(result["resolution"], "SIMULATED_SUCCESS")
        self.assertFalse(result["physical_print_verified"])
        self.assertEqual(result, self.broker.confirm(job["job_id"],body))

    def test_negative_print_confirmation_escalates(self):
        job = self.to_print_wait()
        result = self.broker.confirm(job["job_id"], {"conversation_id":"chat","printed_correctly":False})
        self.assertEqual(result["status"], "NEED_HUMAN")
        self.assertEqual(result["reason_code"], "PRINT_NOT_CORRECT")

    def test_confirmation_can_follow_session_expiry(self):
        job = self.to_print_wait()
        self.now += 61
        result = self.broker.confirm(job["job_id"], {"conversation_id":"chat","printed_correctly":True})
        self.assertEqual(result["status"], "COMPLETED")

    def test_print_wait_purges_credentials_and_releases_desktop(self):
        self.to_print_wait()
        self.assertIsNone(self.broker.db.execute("SELECT credentials FROM sessions").fetchone()[0])
        self.assertIsNone(self.broker.claim(self.worker)["job"])
        self.job("next")
        claimed, _ = self.claim()
        self.assertIsNotNone(claimed)

    def test_queued_cancel_is_immediate(self):
        job, _ = self.job()
        self.assertEqual(self.broker.cancel(job["job_id"], {"conversation_id":"chat"})["status"], "CANCELLED")
        self.assertIsNone(self.broker.claim(self.worker)["job"])

    def test_running_cancel_waits_for_worker_boundary(self):
        job, _ = self.job()
        _, auth = self.claim()
        pending = self.broker.cancel(job["job_id"], {"conversation_id":"chat"})
        self.assertTrue(pending["cancel_requested"])
        self.assertEqual(pending["status"], "CONNECTING")
        self.rejected("CANCEL_REQUESTED", self.event, job, auth, "CHECKING_APP")
        self.assertIsNone(self.broker.claim(self.worker)["job"])
        result = self.event(job, auth, "NEED_HUMAN", reason_code="WORKER_ERROR")
        self.assertEqual(result["status"], "CANCELLED")

    def test_customer_wait_requires_matching_explicit_confirmation(self):
        job, _ = self.job()
        _, auth = self.claim()
        self.event(job, auth, "WAITING_CUSTOMER_ACTION", reason_code="RECONNECT_USB")
        base = {"conversation_id":"chat","action_code":"RECONNECT_USB","customer_done":True}
        self.rejected("CUSTOMER_ACTION_NOT_DONE", self.broker.resume, job["job_id"], {**base,"customer_done":False})
        self.rejected("ACTION_MISMATCH", self.broker.resume, job["job_id"], {**base,"action_code":"ADMIN_APPROVAL"})
        self.assertEqual(self.broker.resume(job["job_id"],base)["status"], "QUEUED")

    def test_install_pause_resumes_with_probe_and_attempt_flag(self):
        job, _ = self.job()
        _, auth = self.claim()
        self.event(job, auth, "CHECKING_APP")
        self.event(job, auth, "INSTALLING_APP")
        self.event(job, auth, "WAITING_CUSTOMER_ACTION", reason_code="ADMIN_APPROVAL")
        self.broker.resume(job["job_id"], {"conversation_id":"chat","action_code":"ADMIN_APPROVAL","customer_done":True})
        claimed, _ = self.claim()
        self.assertEqual(claimed["phase"], "CHECKING_APP")
        self.assertTrue(claimed["install_attempted"])

    def test_repeated_no_progress_escalates(self):
        job, _ = self.job()
        for attempt in range(4):
            _, auth = self.claim()
            self.event(job, auth, "WAITING_CUSTOMER_ACTION", reason_code="RECONNECT_USB")
            result = self.broker.resume(job["job_id"], {"conversation_id":"chat","action_code":"RECONNECT_USB","customer_done":True})
        self.assertEqual(result["reason_code"], "NO_PROGRESS")
