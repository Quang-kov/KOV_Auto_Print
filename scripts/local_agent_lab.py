"""One process starts the local broker, worker and operator console. No automatic print on launch."""
import argparse
import json
import os
import secrets
import struct
import sys
import threading
import webbrowser
from pathlib import Path
from cryptography.fernet import Fernet
from printer_support.client import ApiClient, ApiError
from printer_support.config import load_settings
from printer_support.lab_ui import LabUI
from printer_support.local_kv804 import load_profile
from printer_support.server import make_server
from printer_support.service import Broker
from printer_support.windows import DriverStop
from printer_support.worker import Runner
from scripts.kv804_inner_driver_lab import process_identity

ROOT = Path(__file__).resolve().parents[1]


def prepare_config(path):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        config = {'database': str(path.with_name('printer_support.sqlite3')),
            'fernet_key': Fernet.generate_key().decode(), 'intake_token': secrets.token_urlsafe(36),
            'agent_token': secrets.token_urlsafe(36), 'worker_token': secrets.token_urlsafe(36),
            'mode': 'windows_local', 'lease_seconds': 120, 'session_ttl_seconds': 1800,
            'worker_id': 'kv804-lab-01'}
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(config, out, indent=2)
    settings = load_settings(path)
    if settings.mode != 'windows_local' or settings.worker_id != 'kv804-lab-01':
        raise ValueError('LOCAL_CONFIG_MODE_OR_WORKER_CHANGED')
    return settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8787)
    parser.add_argument('--config', default=str(Path(os.environ.get('LOCALAPPDATA', ROOT / 'runtime')) /
                        'KiotVietPrinterPoC/local-agent/config.json'))
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    if (sys.platform != 'win32' or struct.calcsize('P') != 8 or
            sys.getwindowsversion().build < 19041):
        raise SystemExit('WINDOWS_11_X64_REQUIRED')
    if not process_identity(os.getpid())['elevated']:
        raise SystemExit('Open PowerShell as Administrator and run Start-KV804-Agent.ps1 again.')
    profile_path = ROOT / 'config/kv804-local-job-profile.json'
    load_profile(profile_path)
    settings = prepare_config(args.config)
    broker = Broker(settings)
    lab = LabUI(broker)
    try:
        server = make_server(broker, port=args.port, lab=lab)
    except OSError:
        broker.close()
        raise SystemExit('PORT_IN_USE: close the previous launcher; do not start a second worker.') from None
    url = f'http://127.0.0.1:{server.server_port}'
    runner = Runner(ApiClient(url, settings.worker_token), settings.worker_id, str(profile_path))
    stop = threading.Event()

    def run_worker():
        try:
            while not stop.is_set():
                runner.once()
                stop.wait(0.5)
        except (ApiError, DriverStop) as exc:
            lab.runtime_error = exc.code
            print('Worker stopped:', exc.code)
        except Exception:
            lab.runtime_error = 'WORKER_ERROR'
            print('Worker stopped: WORKER_ERROR')

    def maintain():
        while not stop.wait(2):
            broker.sweep()

    api_thread = threading.Thread(target=server.serve_forever, daemon=True)
    api_thread.start()
    worker_thread = threading.Thread(target=run_worker, daemon=True)
    worker_thread.start()
    maintenance = threading.Thread(target=maintain, daemon=True)
    maintenance.start()
    print('KV804 local agent v0.1.14')
    print('Operator console:', url + '/lab')
    print('Scope: this Windows machine, KV804 / USB001. Startup does not print.')
    print('Config:', Path(args.config).resolve())
    print('Evidence:', Path(os.environ['LOCALAPPDATA']) / 'KiotVietPrinterPoC/jobs')
    print('Keep this window open. Ctrl+C waits for the current job to finish.')
    if not args.no_browser:
        webbrowser.open(url + '/lab')
    try:
        while api_thread.is_alive():
            threading.Event().wait(1)
    except KeyboardInterrupt:
        stop.set()
        print('Stopping after the current job. Keep this window open until it exits.')
    finally:
        stop.set()
        # Keep HTTP/heartbeat available while a critical native action finishes.
        worker_thread.join(timeout=240)
        server.shutdown()
        server.server_close()
        maintenance.join(timeout=3)
        api_thread.join(timeout=3)
        if worker_thread.is_alive():
            print('Job did not drain. Its lease will require operator review on restart.')
        else:
            broker.close()


if __name__ == '__main__':
    main()
