"""Read Windows evidence separately from Hardware Manager's saved UI state."""
import json
import subprocess
from pathlib import Path


def collect_windows_state():
    script = Path(__file__).with_name("collect_kv804_windows_state.ps1")
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
             "Bypass", "-File", str(script)],
            capture_output=True, timeout=45, check=True,
        )
        # Windows PowerShell may use an OEM code page. The JSON fields needed
        # for verification are ASCII; escaped replacement does not invent evidence.
        state = json.loads(completed.stdout.decode("utf-8-sig", errors="replace"))
        if not isinstance(state, dict):
            raise ValueError("Expected an evidence object")
        return state
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {
            "result": "WINDOWS_KV804_STATE_QUERY_FAILED",
            "printer_query_succeeded": False,
            "driver_query_succeeded": False,
            "error_type": type(exc).__name__,
        }


def verify_windows_installation(state, app_reported_success):
    result = {
        "app_reported_success": bool(app_reported_success),
        "windows_queries_succeeded": False,
        "expected_driver_registered": None,
        "queue_using_expected_driver_present": None,
        "physical_print_verified": False,
        "result": "WINDOWS_INSTALLATION_UNCONFIRMED",
    }
    if (state.get("driver_query_succeeded") is not True
            or state.get("printer_query_succeeded") is not True):
        return result
    drivers = state.get("drivers")
    printers = state.get("printers")
    if not isinstance(drivers, list) or not isinstance(printers, list):
        return result
    driver_present = any(
        isinstance(d, dict) and str(d.get("Name", "")).strip().casefold() == "kv804"
        for d in drivers
    )
    queue_present = any(
        isinstance(p, dict) and str(p.get("DriverName", "")).strip().casefold() == "kv804"
        for p in printers
    )
    result.update(
        windows_queries_succeeded=True,
        expected_driver_registered=driver_present,
        queue_using_expected_driver_present=queue_present,
    )
    if driver_present and queue_present:
        result["result"] = "WINDOWS_DRIVER_AND_QUEUE_VERIFIED_UNPRINTED"
    elif app_reported_success:
        result["result"] = "APP_SUCCESS_NOT_CONFIRMED_BY_WINDOWS"
    elif driver_present:
        result["result"] = "WINDOWS_DRIVER_REGISTERED_QUEUE_MISSING"
    else:
        result["result"] = "WINDOWS_DRIVER_OR_QUEUE_MISSING"
    return result
