"""Loopback HTTP PoC. Put behind an authenticated HTTPS reverse proxy for ElevenLabs."""
import argparse
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from .config import load_settings
from .service import Broker, Problem


def make_server(broker, host="127.0.0.1", port=8787, lab=None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "PrinterSupportPoC/0.1.16"

        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, *_):
            # No URLs, headers, bodies or credential material in default access logs.
            pass

        def reply(self, status, body):
            payload = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(payload)

        def authorized(self, role):
            expected = getattr(broker.settings, role + "_token")
            if not isinstance(expected, str):
                raise Problem(401, 'UNAUTHORIZED')
            supplied = self.headers.get("Authorization", "")
            if not hmac.compare_digest(supplied, "Bearer " + expected):
                raise Problem(401, "UNAUTHORIZED")

        def read_body(self):
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                raise Problem(415, "JSON_REQUIRED")
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise Problem(400, "INVALID_LENGTH")
            if not 0 < size <= 16384:
                raise Problem(413, "INVALID_BODY_SIZE")
            try:
                return json.loads(self.rfile.read(size))
            except (ValueError, UnicodeError):
                raise Problem(400, "INVALID_JSON")

        def dispatch(self, method):
            parsed = urlsplit(self.path)
            path = parsed.path
            if method == "GET" and path == "/health":
                return {"service": "kiotviet-printer-poc", "version": "0.1.16", "execution_mode": broker.settings.mode,
                        "hardware_automation_validated": False, "kv804_lab_physical_print_customer_confirmed": True,
                        "combined_job_windows_runtime_validated": False}
            if method == "GET" and path == "/openapi.json":
                self.authorized("intake")
                return json.loads((Path(__file__).parents[1] / "config/openapi.json").read_text(encoding="utf-8-sig"))
            parts = path.strip("/").split("/")
            if path == '/v1/remote-access/capture' and method == 'POST':
                self.authorized('capture')
                return broker.capture_remote_access(self.read_body())
            if parts[:2] == ["v1", "sessions"] and len(parts) == 2 and method == "POST":
                self.authorized("intake")
                return broker.create_session(self.read_body())
            if path == "/v1/local-sessions" and method == "POST":
                self.authorized("intake")
                return broker.create_local_session(self.read_body())
            if path == '/v1/rpa/prepare' and method == 'POST':
                self.authorized('agent')
                return broker.prepare_remote(self.read_body())
            if path == "/v1/workers/reset" and method == "POST":
                self.authorized("intake")
                return broker.reset_worker(self.read_body())
            if path == "/v1/jobs" and method == "POST":
                self.authorized("agent")
                return broker.start(self.read_body())
            if parts[:2] == ["v1", "jobs"] and len(parts) in {3, 4}:
                self.authorized("agent")
                job_id = parts[2]
                if method == "GET" and len(parts) == 3:
                    query = parse_qs(parsed.query)
                    if set(query) != {"conversation_id"} or len(query["conversation_id"]) != 1:
                        raise Problem(400, "CONVERSATION_ID_REQUIRED")
                    return broker.status(job_id, query["conversation_id"][0])
                if method == "POST" and len(parts) == 4 and parts[3] in {"resume", "cancel", "confirm-print"}:
                    fn = {"resume": broker.resume, "cancel": broker.cancel, "confirm-print": broker.confirm}[parts[3]]
                    return fn(job_id, self.read_body())
            if parts[:2] == ["v1", "worker"]:
                self.authorized("worker")
                if method == "POST" and path == "/v1/worker/claim":
                    return broker.claim(self.read_body())
                if method == "POST" and len(parts) == 4 and parts[3] in {"heartbeat", "events"}:
                    fn = broker.heartbeat if parts[3] == "heartbeat" else broker.worker_event
                    return fn(parts[2], self.read_body())
            raise Problem(404, "ROUTE_NOT_FOUND")

        def handle_request(self, method):
            try:
                if lab is not None and urlsplit(self.path).path.startswith('/lab'):
                    lab.handle(self, method)
                    return
                self.reply(200, self.dispatch(method))
            except Problem as exc:
                self.reply(exc.status, {"error": exc.code})
            except Exception:
                # Do not serialize exception messages: GUI errors may include secrets.
                self.reply(500, {"error": "INTERNAL_ERROR"})

        def do_GET(self):
            self.handle_request("GET")

        def do_POST(self):
            self.handle_request("POST")

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="runtime/config.json")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    settings = load_settings(args.config)
    Path(settings.database).parent.mkdir(parents=True, exist_ok=True)
    broker = Broker(settings)
    server = make_server(broker, port=args.port)
    stopped = threading.Event()
    def maintain():
        while not stopped.wait(10):
            broker.sweep()
    maintenance = threading.Thread(target=maintain, daemon=True)
    maintenance.start()
    print(f"Printer support API: http://127.0.0.1:{server.server_port} — {settings.mode}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stopped.set()
        maintenance.join(timeout=11)
        server.server_close()
        broker.close()


if __name__ == "__main__":
    main()
