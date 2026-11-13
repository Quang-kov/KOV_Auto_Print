import argparse
import json
import os
import secrets
from pathlib import Path
from cryptography.fernet import Fernet


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", default="runtime/config.json")
    args = parser.parse_args()
    path = Path(args.path)
    path.parent.mkdir(parents=True, exist_ok=True)
    config = {"database": str(path.parent / "printer_support.sqlite3"), "fernet_key": Fernet.generate_key().decode(),
              "intake_token": secrets.token_urlsafe(36), "agent_token": secrets.token_urlsafe(36),
              "worker_token": secrets.token_urlsafe(36), "mode": "simulation", "lease_seconds": 120,
              "session_ttl_seconds": 1800, "worker_id": "poc-windows-01",
              "remote_profile": None, "rpa_remote_enabled": False,
              "capture_token": secrets.token_urlsafe(36), "capture_enabled": False}
    # Exclusive create: do not rotate an existing encryption key accidentally.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        json.dump(config, output, indent=2)
    worker_path = path.parent / "worker.json"
    fd = os.open(worker_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        json.dump({"worker_id":config["worker_id"], "worker_token":config["worker_token"]}, output, indent=2)
    print("Created private configuration:", path)
    print("Created worker-only configuration:", worker_path)
    print("Mode: simulation. Secrets are not printed. On Windows, restrict this file to the operator account.")


if __name__ == "__main__":
    main()
