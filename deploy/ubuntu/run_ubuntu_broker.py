#!/usr/bin/env python3
"""24/7 Linux/Ubuntu Broker launcher for KiotViet Auto Print.

Runs the authenticated ElevenLabs webhook/MCP server + customer-PC /api/client/*
broker on Ubuntu without requiring a local Windows printer worker (because each
customer's KiotViet_Auto_Print.exe executes hardware actions locally).

Environment variables:
  KOV_MCP_TOKEN     - Bearer token matching ElevenLabs Workspace Secret (required)
  KOV_DATA_DIR      - Directory for SQLite state (default: /var/lib/kov-autoprint)
  KOV_HOST          - Bind host (default: 0.0.0.0)
  KOV_PORT          - Bind port (default: 8790)
  KOV_MULTI_CLIENT  - Default '1' (allow concurrent customer sessions 24/7)
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("KOV_MULTI_CLIENT", "1")

import uvicorn
from printer_support.config import Settings
from printer_support.service import Broker
from printer_support.execution_mcp import ExecutionService
from printer_support.execution_mcp_transport import build_app


def main():
    token = os.environ.get("KOV_MCP_TOKEN", "").strip()
    if len(token) < 24:
        print("ERROR: Set KOV_MCP_TOKEN (>= 24 chars, matching ElevenLabs Workspace Secret).",
              file=sys.stderr)
        sys.exit(2)

    data_dir = Path(os.environ.get("KOV_DATA_DIR", str(ROOT / "runtime" / "ubuntu-broker")))
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "printer-support.sqlite3"

    settings = Settings(
        mode="simulation",  # Linux broker-only: real execution happens on customer Windows .exe
        db_path=str(db_path),
        worker_id="ubuntu-cloud-broker",
        agent_token=token,
        worker_token=token,
    )
    broker = Broker(settings)
    service = ExecutionService(broker, ready=lambda: {"ready": True, "reason_code": None})
    service.worker_alive = True

    app = build_app(service, token)
    host = os.environ.get("KOV_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT") or os.environ.get("KOV_PORT") or "8790")
    print(f"[KOV Cloud Broker] Listening on http://{host}:{port} | DB={db_path} | multi_client=ON")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
