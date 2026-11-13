import argparse
import hashlib
import json
import threading
import time
from pathlib import Path
from .client import ApiClient, ApiError
from .simulation import SimulatedDriver
from .windows import RemoteDriver, DriverStop, CustomerAction, remote_runtime_available
from .local_kv804 import LocalKV804Driver


class Runner:
    def __init__(self, client, worker_id, profile=None):
        self.client, self.worker_id, self.profile = client, worker_id, profile
        self.desktop_unsafe = False

    def once(self):
        if self.desktop_unsafe:
            raise DriverStop("WORKER_ERROR")
        body = {'worker_id':self.worker_id}
        if self.profile:
            body['profile_sha256'] = hashlib.sha256(Path(self.profile).read_bytes()).hexdigest()
            body['remote_runtime_ready'] = remote_runtime_available(self.profile)
        claimed = self.client.request("POST", "/v1/worker/claim", body)["job"]
        if not claimed:
            return None
        job_id = claimed["job_id"]
        auth = {"worker_id": self.worker_id, "lease_token": claimed["lease_token"]}
        stop = threading.Event()
        cancelled = threading.Event()
        lease_lost = threading.Event()

        def heartbeat():
            while not stop.wait(5):
                try:
                    response = self.client.request("POST", f"/v1/worker/{job_id}/heartbeat", auth)
                    if response["cancel_requested"]:
                        cancelled.set()
                except Exception:
                    lease_lost.set()
                    return

        def checkpoint(allow_cancel=True):
            if lease_lost.is_set():
                raise DriverStop("WORKER_ERROR")
            response = self.client.request("POST", f"/v1/worker/{job_id}/heartbeat", auth)
            if allow_cancel and (response["cancel_requested"] or cancelled.is_set()):
                raise DriverStop("CANCELLED")

        def event(status, **extra):
            response = self.client.request("POST", f"/v1/worker/{job_id}/events", {**auth, "status": status, **extra})
            if response["status"] == "CANCELLED":
                raise DriverStop("CANCELLED")
            return response

        driver = None
        def disconnect():
            nonlocal driver
            if driver:
                try:
                    driver.close()
                except Exception:
                    self.desktop_unsafe = True
                finally:
                    driver = None
            return not self.desktop_unsafe
        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            if claimed['execution_mode'] == 'simulation':
                driver = SimulatedDriver(claimed)
            elif claimed['execution_mode'] == 'windows_local':
                driver = LocalKV804Driver(claimed, self.profile, checkpoint, event)
            else:
                driver = RemoteDriver(claimed, self.profile, checkpoint)
            checkpoint()
            driver.connect()
            phase = claimed["phase"]
            if phase == "CONNECTING":
                event("CHECKING_APP")
                phase = "CHECKING_APP"
            if phase == "CHECKING_APP":
                checkpoint()
                if not driver.probe_app():
                    if claimed.get("install_attempted"):
                        raise DriverStop("DRIVER_FAILED")
                    event("INSTALLING_APP")
                    phase = "INSTALLING_APP"
                else:
                    event("CHECKING_PRINTER")
                    phase = "CHECKING_PRINTER"
            if phase == "INSTALLING_APP":
                checkpoint()
                driver.install_app()
                event("CHECKING_APP")
                if not driver.probe_app():
                    raise DriverStop("UI_NOT_RECOGNIZED")
                event("CHECKING_PRINTER")
                phase = "CHECKING_PRINTER"
            if phase == "CHECKING_PRINTER":
                checkpoint()
                if not driver.check_printer():
                    raise DriverStop("PRINTER_NOT_BOUND")
                event("PRINTING", printer_bound=True)
                phase = "PRINTING"
            if phase == "PRINTING":
                checkpoint()
                if not driver.print_test():
                    raise DriverStop("UI_NOT_RECOGNIZED")
                # Disconnect before releasing the single desktop lease.
                if disconnect():
                    event("WAITING_PRINT_CONFIRMATION", print_attempted=True)
        except CustomerAction as exc:
            if disconnect():
                event("WAITING_CUSTOMER_ACTION", reason_code=exc.code)
        except DriverStop as exc:
            if disconnect():
                try:
                    event("CANCELLED" if exc.code == "CANCELLED" else "NEED_HUMAN", reason_code=exc.code)
                except (ApiError, DriverStop):
                    pass  # Broker owns expiry/quarantine and terminal state.
        except Exception:
            if disconnect():
                try:
                    event("NEED_HUMAN", reason_code="WORKER_ERROR")
                except (ApiError, DriverStop):
                    pass
        finally:
            stop.set()
            thread.join(timeout=6)
            disconnect()
            claimed.pop("connection", None)
        if self.desktop_unsafe:
            # Keep lease unreleased. Expiry quarantines desktop; no next customer.
            raise DriverStop("WORKER_ERROR")
        return job_id


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="runtime/worker.json")
    parser.add_argument("--url", default="http://127.0.0.1:8787")
    parser.add_argument("--profile")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    settings = json.loads(Path(args.config).read_text(encoding="utf-8"))
    if not isinstance(settings.get("worker_token"), str) or len(settings["worker_token"]) < 32 or not isinstance(settings.get("worker_id"), str) or not settings["worker_id"]:
        raise SystemExit("Invalid worker configuration")
    runner = Runner(ApiClient(args.url, settings["worker_token"]), settings["worker_id"], args.profile)
    try:
        while True:
            job_id = runner.once()
            if job_id:
                print("Processed job:", job_id)  # Opaque identifier only.
            if args.once:
                break
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    except ApiError as exc:
        raise SystemExit("Worker stopped: " + exc.code) from None
    except DriverStop as exc:
        raise SystemExit("Worker stopped: " + exc.code) from None


if __name__ == "__main__":
    main()
