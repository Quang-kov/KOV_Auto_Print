"""One-command HTTP end-to-end simulation; it never contacts a customer PC."""
import argparse
import json
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlencode
from cryptography.fernet import Fernet
from printer_support.config import Settings
from printer_support.service import Broker
from printer_support.server import make_server
from printer_support.client import ApiClient
from printer_support.worker import Runner


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=["normal", "missing_app", "reconnect_usb", "admin_required", "unknown_device", "connection_failure", "driver_failure"], default="normal")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        settings = Settings(str(Path(directory)/"demo.sqlite3"), Fernet.generate_key().decode(), "i"*40, "a"*40, "w"*40)
        broker = Broker(settings)
        server = make_server(broker, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        intake, agent, worker = [ApiClient(url, getattr(settings, role+"_token")) for role in ["intake", "agent", "worker"]]
        try:
            session = intake.request("POST", "/v1/sessions", {"conversation_id":"DEMO_CONVERSATION", "ultraviewer_id":"000000000", "ultraviewer_password":"DEMO_ONLY_NOT_A_REAL_PASSWORD", "customer_consent":True, "simulation_scenario":args.scenario})
            job = agent.request("POST", "/v1/jobs", {"conversation_id":"DEMO_CONVERSATION", "remote_session_ref":session["remote_session_ref"], "idempotency_key":"DEMO_FIRST_REQUEST", "printer_type":"RECEIPT"})
            runner = Runner(worker, settings.worker_id)
            runner.once()
            path = f"/v1/jobs/{job['job_id']}?" + urlencode({"conversation_id":"DEMO_CONVERSATION"})
            result = agent.request("GET", path)
            if result["status"] == "WAITING_CUSTOMER_ACTION":
                print("SIMULATED customer action:", result["customer_action"]["code"])
                agent.request("POST", f"/v1/jobs/{job['job_id']}/resume", {"conversation_id":"DEMO_CONVERSATION", "action_code":result["customer_action"]["code"], "customer_done":True})
                runner.once()
                result = agent.request("GET", path)
            if result["status"] == "WAITING_PRINT_CONFIRMATION":
                print("SIMULATED print confirmation; no paper was printed.")
                result = agent.request("POST", f"/v1/jobs/{job['job_id']}/confirm-print", {"conversation_id":"DEMO_CONVERSATION", "printed_correctly":True})
            print(json.dumps(result, ensure_ascii=False, indent=2))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            broker.close()


if __name__ == "__main__":
    main()
