"""Capture the real KV804 driver wizard while an operator clicks it manually.

This calibration runner dispatches one guarded ``Cài đặt`` click in KiotViet
Hardware Manager, then observes newly opened local Windows UIA windows while
the operator manually chooses Next, Install and Finish. It never clicks,
invokes, types into or closes a wizard control. The resulting JSON is used to
design a later guarded automation profile from real selectors.
"""
import argparse
import datetime
import hashlib
import json
import ntpath
import os
import re
import tempfile
import time
import unicodedata
from pathlib import Path

from scripts.kv804_windows_verification import (
    collect_windows_state,
    verify_windows_installation,
)

from scripts.inspect_cdp_dom import (
    CDPClient,
    DOM_INVENTORY_EXPRESSION,
    evaluate_expression,
    fetch_targets,
    open_cdp_socket,
    sanitized_target,
    select_target,
)
from scripts.install_kv804_driver_lab import (
    EXPECTED_CONNECTION,
    EXPECTED_DEVICE_TYPE,
    EXPECTED_DRIVER_PACKAGE,
    EXPECTED_MODEL,
    INSTALL_CLICK_EXPRESSION,
    classify_install_state,
    install_state_summary,
    live_precondition,
    load_scan_evidence,
    validate_scan_evidence,
)


RUNNER_VERSION = "0.1.8"
LAB_CONFIRMATION = "CALIBRATE-KV804-DRIVER-WIZARD-LAB"
MAX_PROCESS_HASH_BYTES = 512 * 1024 * 1024
WORKFLOW_ORDER = ("NEXT", "INSTALL", "FINISH")
PRIMARY_WORKFLOW_BUTTONS = set(WORKFLOW_ORDER)
CAPTURE_CONTROL_TYPES = {
    "Button", "CheckBox", "RadioButton", "Hyperlink", "Text", "ProgressBar"
}


def normalized_key(value):
    transliterated = str(value).replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", transliterated).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", decomposed.casefold())


def canonical_button_name(value):
    key = normalized_key(value)
    aliases = {
        "next": "NEXT",
        "nextbutton": "NEXT",
        "tieptheo": "NEXT",
        "install": "INSTALL",
        "caidat": "INSTALL",
        "finish": "FINISH",
        "hoantat": "FINISH",
        "back": "BACK",
        "quaylai": "BACK",
        "cancel": "CANCEL",
        "huy": "CANCEL",
        "close": "CLOSE",
        "dong": "CLOSE",
    }
    return aliases.get(key)


def redact_path(raw_path):
    if not raw_path:
        return ""
    value = ntpath.normpath(str(raw_path))
    replacements = [
        (os.environ.get("USERPROFILE"), "%USERPROFILE%"),
        (os.environ.get("LOCALAPPDATA"), "%LOCALAPPDATA%"),
        (os.environ.get("APPDATA"), "%APPDATA%"),
        (tempfile.gettempdir(), "%TEMP%"),
    ]
    for prefix, token in sorted(
        ((p, t) for p, t in replacements if p), key=lambda item: len(item[0]), reverse=True
    ):
        normalized_prefix = ntpath.normpath(prefix)
        if value.casefold() == normalized_prefix.casefold():
            return token
        if value.casefold().startswith((normalized_prefix + "\\").casefold()):
            return token + value[len(normalized_prefix):]
    return value


def sanitize_text(value, limit=240):
    text = re.sub(r"\s+", " ", str(value or "")).strip()[:limit]
    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        text = re.sub(re.escape(user_profile), "%USERPROFILE%", text, flags=re.IGNORECASE)
    text = re.sub(r"[A-Z]:\\Users\\[^\\\s]+", "%USERPROFILE%", text, flags=re.IGNORECASE)
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "<redacted-email>", text)
    return text


def rect_record(rectangle):
    return {
        "left": int(rectangle.left),
        "top": int(rectangle.top),
        "right": int(rectangle.right),
        "bottom": int(rectangle.bottom),
        "width": int(rectangle.width()),
        "height": int(rectangle.height()),
    }


def safe_bool(callable_value):
    try:
        return bool(callable_value())
    except Exception:
        return None


def control_kind(control, backend="uia"):
    if backend == "win32":
        name = control.friendly_class_name()
        return {"Static": "Text", "Progress": "ProgressBar"}.get(name, name)
    return control.element_info.control_type


def control_record(control, backend="uia"):
    info = control.element_info
    kind = control_kind(control, backend)
    name = sanitize_text(control.window_text() if backend == "win32" else info.name, 200)
    record = {
        "name": name,
        "canonical_button": canonical_button_name(name) if kind == "Button" else None,
        "automation_id": sanitize_text(getattr(info, "automation_id", ""), 160),
        "control_id": control.control_id() if backend == "win32" else None,
        "control_type": sanitize_text(kind, 80),
        "class_name": sanitize_text(info.class_name, 160),
        "enabled": safe_bool(control.is_enabled),
        "visible": safe_bool(control.is_visible),
    }
    try:
        record["rect"] = rect_record(control.rectangle())
    except Exception:
        record["rect"] = None
    return record


def top_level_handle(window):
    try:
        return int(window.handle)
    except Exception:
        return int(window.element_info.handle)


def query_process_image_path(process_id):
    if os.name != "nt":
        return ""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    process_query_limited_information = 0x1000
    handle = kernel32.OpenProcess(
        process_query_limited_information, False, int(process_id)
    )
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        success = kernel32.QueryFullProcessImageNameW(
            handle, 0, buffer, ctypes.byref(size)
        )
        return buffer.value if success else ""
    finally:
        kernel32.CloseHandle(handle)


def sha256_file(path):
    candidate = Path(path)
    try:
        size = candidate.stat().st_size
    except OSError:
        return None, None
    if not candidate.is_file() or size > MAX_PROCESS_HASH_BYTES:
        return None, size
    digest = hashlib.sha256()
    try:
        with candidate.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return None, size
    return digest.hexdigest(), size


def process_record(process_id, cache):
    if process_id in cache:
        return cache[process_id]
    raw_path = query_process_image_path(process_id)
    sha256, size = sha256_file(raw_path) if raw_path else (None, None)
    record = {
        "process_id": int(process_id),
        "executable_name": Path(raw_path).name if raw_path else "",
        "executable_path": redact_path(raw_path),
        "executable_size_bytes": size,
        "executable_sha256": sha256,
    }
    cache[process_id] = record
    return record


def record_inspection_error(diagnostics, backend, stage, exc, handle=None):
    if diagnostics is None:
        return
    diagnostics["error_count"] += 1
    sample = {"backend": backend, "stage": stage, "error_type": type(exc).__name__,
              "window_handle": handle}
    if sample not in diagnostics["error_samples"] and len(diagnostics["error_samples"]) < 100:
        diagnostics["error_samples"].append(sample)


def window_snapshot(window, elapsed_seconds, process_cache, backend="uia", diagnostics=None):
    info = window.element_info
    controls = []
    inspection_errors = []
    try:
        descendants = window.descendants()
    except Exception as exc:
        descendants = []
        inspection_errors.append(type(exc).__name__)
        record_inspection_error(diagnostics, backend, "descendants", exc, top_level_handle(window))
    for control in descendants[:500]:
        try:
            if control_kind(control, backend) not in CAPTURE_CONTROL_TYPES:
                continue
            record = control_record(control, backend)
            if record["control_type"] == "Text" and not record["name"]:
                continue
            controls.append(record)
        except Exception as exc:
            inspection_errors.append(type(exc).__name__)
            record_inspection_error(diagnostics, backend, "control", exc, top_level_handle(window))
    buttons = [
        item["canonical_button"] for item in controls
        if item["control_type"] == "Button" and item["canonical_button"]
    ]
    process_id = int(info.process_id)
    result = {
        "backend": backend,
        "elapsed_seconds": round(elapsed_seconds, 3),
        "window_handle": top_level_handle(window),
        "title": sanitize_text(window.window_text() if backend == "win32" else info.name, 240),
        "automation_id": sanitize_text(getattr(info, "automation_id", ""), 160),
        "control_type": sanitize_text(getattr(info, "control_type", "Window"), 80),
        "class_name": sanitize_text(info.class_name, 160),
        "enabled": safe_bool(window.is_enabled),
        "visible": safe_bool(window.is_visible),
        "workflow_buttons": buttons,
        "controls": controls,
        "process": process_record(process_id, process_cache),
        "inspection_errors": sorted(set(inspection_errors)),
    }
    try:
        result["rect"] = rect_record(window.rectangle())
    except Exception:
        result["rect"] = None
    return result


def snapshot_fingerprint(snapshot):
    stable = {
        "window_handle": snapshot["window_handle"],
        "title": snapshot["title"],
        "automation_id": snapshot["automation_id"],
        "class_name": snapshot["class_name"],
        "workflow_buttons": snapshot["workflow_buttons"],
        "controls": [
            {
                "name": item["name"],
                "canonical_button": item["canonical_button"],
                "automation_id": item["automation_id"],
                "control_type": item["control_type"],
                "class_name": item["class_name"],
                "enabled": item["enabled"],
                "visible": item["visible"],
            }
            for item in snapshot["controls"]
        ],
    }
    return hashlib.sha256(
        json.dumps(stable, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def is_primary_candidate(snapshot):
    return bool(PRIMARY_WORKFLOW_BUTTONS & set(snapshot["workflow_buttons"]))


def quick_workflow_buttons(window, backend="uia", diagnostics=None):
    """Inspect button names only; do not inventory/hash unrelated windows."""
    buttons = []
    try:
        descendants = (window.descendants(control_type="Button") if backend == "uia"
                       else window.descendants())
    except Exception as exc:
        record_inspection_error(diagnostics, backend, "button_descendants", exc, top_level_handle(window))
        return buttons
    for control in descendants[:500]:
        try:
            if control_kind(control, backend) != "Button":
                continue
            name = control.window_text() if backend == "win32" else control.element_info.name
            canonical = canonical_button_name(name)
            if canonical:
                buttons.append(canonical)
        except Exception as exc:
            record_inspection_error(diagnostics, backend, "button_name", exc, top_level_handle(window))
            continue
    return buttons


def observed_workflow_buttons(snapshots):
    observed = []
    for snapshot in snapshots:
        for button in snapshot.get("workflow_buttons", []):
            if button in PRIMARY_WORKFLOW_BUTTONS and button not in observed:
                observed.append(button)
    return observed


def expected_sequence_observed(snapshots):
    # Do not combine unrelated windows/backends into a synthetic sequence.
    if any("backend" in s for s in snapshots):
        groups = {}
        for snapshot in snapshots:
            key = (snapshot.get("backend"), snapshot.get("process", {}).get("process_id"))
            groups.setdefault(key, []).append({"workflow_buttons": snapshot.get("workflow_buttons", [])})
        return any(expected_sequence_observed(group) for key, group in groups.items() if key[1])
    position = 0
    for snapshot in snapshots:
        buttons = snapshot.get("workflow_buttons", [])
        if WORKFLOW_ORDER[position] in buttons:
            position += 1
            if position == len(WORKFLOW_ORDER):
                return True
    return False


def enumerate_windows(desktop, diagnostics=None, backend="uia", fail_on_error=False):
    try:
        return desktop.windows()
    except Exception as exc:
        record_inspection_error(diagnostics, backend, "enumerate_windows", exc)
        if fail_on_error:
            raise
        return []


def window_identity(window):
    return (top_level_handle(window), int(window.element_info.process_id))


def diagnostic_window_record(window, backend, elapsed, buttons):
    info = window.element_info
    return {
        "backend": backend,
        "elapsed_seconds": round(elapsed, 3),
        "window_handle": top_level_handle(window),
        "process_id": int(info.process_id),
        "title": sanitize_text(window.window_text() if backend == "win32" else info.name, 240),
        "class_name": sanitize_text(info.class_name, 160),
        "workflow_buttons": buttons,
    }


def candidate_reason(metadata):
    if PRIMARY_WORKFLOW_BUTTONS & set(metadata["workflow_buttons"]):
        return "recognized_workflow_button"
    if metadata["class_name"] == "#32770":
        return "new_native_dialog"
    if re.search(r"kv804|kiotviet|driver|setup|install|wizard|cài đặt", metadata["title"], re.I):
        return "new_installer_title"
    return None


def write_report(path, report):
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def finish(report, output_path, exit_code=0):
    output = write_report(output_path, report)
    print(f"KV804 wizard calibration evidence written: {output}")
    print(f"Result: {report['result']}")
    if "installation_verification" in report:
        print(f"Windows verification: {report['installation_verification']['result']}")
    if exit_code:
        raise SystemExit(exit_code)


def main():
    parser = argparse.ArgumentParser(
        description="Observe a manually operated KV804 driver wizard; never click wizard controls"
    )
    parser.add_argument("--endpoint", default="http://127.0.0.1:9222/json/list")
    parser.add_argument("--title", default="Hardware Manager")
    parser.add_argument("--device-type", required=True, choices=[EXPECTED_DEVICE_TYPE])
    parser.add_argument("--expected-model", required=True, choices=[EXPECTED_MODEL])
    parser.add_argument("--expected-connection", required=True, choices=[EXPECTED_CONNECTION])
    parser.add_argument("--expected-driver", required=True, choices=[EXPECTED_DRIVER_PACKAGE])
    parser.add_argument("--scan-evidence", required=True)
    parser.add_argument("--confirm-lab", required=True)
    parser.add_argument(
        "--output", default="runtime/installer-lab/kv804-driver-wizard-calibration.json"
    )
    parser.add_argument("--max-evidence-age-minutes", type=float, default=30.0)
    parser.add_argument("--observation-timeout-seconds", type=float, default=300.0)
    args = parser.parse_args()

    if os.name != "nt":
        raise SystemExit("Run this calibration only on the Windows lab machine")
    if args.confirm_lab != LAB_CONFIRMATION:
        raise SystemExit(f"Refusing action: --confirm-lab must equal {LAB_CONFIRMATION}")
    if not 1 <= args.max_evidence_age_minutes <= 120:
        raise SystemExit("--max-evidence-age-minutes must be between 1 and 120")
    if not 60 <= args.observation_timeout_seconds <= 600:
        raise SystemExit("--observation-timeout-seconds must be between 60 and 600")

    report = {
        "runner_version": RUNNER_VERSION,
        "collected_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "mode": "guarded_manual_driver_wizard_calibration",
        "scope": "local_machine_kv804_usb_lab_only",
        "profile": {
            "device_type": EXPECTED_DEVICE_TYPE,
            "expected_model": EXPECTED_MODEL,
            "expected_connection": EXPECTED_CONNECTION,
            "expected_driver": EXPECTED_DRIVER_PACKAGE,
        },
        "action": "launch_installer_and_observe_manual_wizard",
        "lab_confirmation_accepted": True,
        "hardware_manager_install_click_limit": 1,
        "wizard_control_actions_dispatched": False,
        "manual_operator_actions_expected": list(WORKFLOW_ORDER),
        "automatic_retry_allowed": False,
        "uac_interaction_attempted": False,
        "print_action_dispatched": False,
        "physical_print_verified": False,
        "sensitive_edit_and_document_controls_excluded": True,
        "inspection_backends": ["uia", "win32"],
        "installer_identity_verified": False,
        "inspection_diagnostics": {"error_count": 0, "error_samples": [], "new_windows": []},
    }

    try:
        evidence, evidence_sha256, evidence_name = load_scan_evidence(args.scan_evidence)
        evidence_errors, age_seconds = validate_scan_evidence(
            evidence, args.max_evidence_age_minutes
        )
        report["scan_evidence"] = {
            "filename": evidence_name,
            "sha256": evidence_sha256,
            "age_seconds": None if age_seconds is None else round(age_seconds, 3),
            "accepted": not evidence_errors,
            "validation_errors": evidence_errors,
        }
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        report["scan_evidence"] = {
            "accepted": False,
            "validation_errors": ["scan_evidence_unreadable"],
        }
        report["error_type"] = type(exc).__name__
        report["install_action_dispatched"] = False
        report["result"] = "SCAN_EVIDENCE_REJECTED_NO_CLICK"
        finish(report, args.output, 2)
        return

    if evidence_errors:
        report["install_action_dispatched"] = False
        report["result"] = "SCAN_EVIDENCE_REJECTED_NO_CLICK"
        finish(report, args.output, 2)
        return

    try:
        from pywinauto import Desktop
        desktops = {backend: Desktop(backend=backend) for backend in ("uia", "win32")}
        baseline_identities = {}
        process_cache = {}
        baseline_candidates = []
        for backend, desktop in desktops.items():
            baseline_windows = enumerate_windows(desktop, report["inspection_diagnostics"], backend, True)
            baseline_identities[backend] = {window_identity(w) for w in baseline_windows}
            for window in baseline_windows:
                buttons = quick_workflow_buttons(window, backend, report["inspection_diagnostics"])
                if PRIMARY_WORKFLOW_BUTTONS & set(buttons):
                    baseline_candidates.append(diagnostic_window_record(window, backend, 0, buttons))
        report["baseline"] = {
            "top_level_window_count_by_backend": {k: len(v) for k, v in baseline_identities.items()},
            "existing_wizard_candidates": baseline_candidates,
        }
    except Exception as exc:
        report["error_type"] = type(exc).__name__
        report["install_action_dispatched"] = False
        report["result"] = "WINDOW_INSPECTION_BASELINE_FAILED_NO_CLICK"
        finish(report, args.output, 2)
        return

    if baseline_candidates:
        report["install_action_dispatched"] = False
        report["result"] = "EXISTING_INSTALLER_WINDOW_DETECTED_NO_CLICK"
        finish(report, args.output, 2)
        return

    report["windows_before"] = collect_windows_state()

    try:
        target = select_target(fetch_targets(args.endpoint, 10), args.title)
        socket = open_cdp_socket(target, 10)
        report["target"] = sanitized_target(target)
    except Exception as exc:
        report["error_type"] = type(exc).__name__
        report["install_action_dispatched"] = False
        report["result"] = "CALIBRATION_SETUP_FAILED_NO_CLICK"
        finish(report, args.output, 2)
        return

    exit_code = 0
    action_attempt_started = False
    try:
        client = CDPClient(socket)
        client.command("Runtime.enable")
        before_inventory = evaluate_expression(client, DOM_INVENTORY_EXPRESSION)
        passed, before_summary = live_precondition(before_inventory)
        report["before"] = before_summary
        report["precondition_passed"] = passed
        if not passed:
            report["install_action_dispatched"] = False
            report["result"] = "LIVE_PRECONDITION_FAILED_NO_CLICK"
            exit_code = 2
        else:
            print("Calibration started: one Hardware Manager install click will be sent.")
            print("Pause about two seconds on each wizard page, then manually choose Next, Install and Finish.")
            print("This recorder will not operate any wizard or UAC control.")
            action_attempt_started = True
            action_result = evaluate_expression(client, INSTALL_CLICK_EXPRESSION)
            report["action_result"] = action_result
            clicked = action_result.get("clicked") is True
            report["install_action_dispatched"] = clicked
            if not clicked:
                report["result"] = "IN_PAGE_GUARD_REJECTED_NO_CLICK"
                exit_code = 2
            else:
                started = time.monotonic()
                wizard_snapshots = []
                known_candidates = set()
                diagnostic_fingerprints = set()
                fingerprints = {}
                dom_observations = []
                final_state = "INDETERMINATE"
                terminal_streak = 0
                after_inventory = None
                while True:
                    elapsed = time.monotonic() - started
                    for backend, desktop in desktops.items():
                        for window in enumerate_windows(desktop, report["inspection_diagnostics"], backend):
                            try:
                                identity = window_identity(window)
                                key = (backend, *identity)
                                if identity in baseline_identities[backend] and key not in known_candidates:
                                    continue
                                buttons = quick_workflow_buttons(window, backend, report["inspection_diagnostics"])
                                metadata = diagnostic_window_record(window, backend, elapsed, buttons)
                                diag_key = (*key, metadata["title"], tuple(buttons))
                                if diag_key not in diagnostic_fingerprints:
                                    diagnostic_fingerprints.add(diag_key)
                                    if len(report["inspection_diagnostics"]["new_windows"]) < 200:
                                        report["inspection_diagnostics"]["new_windows"].append(metadata)
                                reason = candidate_reason(metadata)
                                if not reason and key not in known_candidates:
                                    continue
                                known_candidates.add(key)
                                snapshot = window_snapshot(window, elapsed, process_cache, backend,
                                                           report["inspection_diagnostics"])
                                snapshot["candidate_reason"] = reason or "previously_observed_candidate"
                                fingerprint = snapshot_fingerprint(snapshot)
                                if fingerprints.get(key) != fingerprint and len(wizard_snapshots) < 300:
                                    snapshot["sequence"] = len(wizard_snapshots) + 1
                                    wizard_snapshots.append(snapshot)
                                    fingerprints[key] = fingerprint
                                    buttons_text = ", ".join(snapshot["workflow_buttons"]) or "no workflow button"
                                    print(f"Captured {backend} wizard state {snapshot['sequence']}: {buttons_text}")
                            except Exception as exc:
                                record_inspection_error(report["inspection_diagnostics"], backend,
                                                        "window_snapshot", exc)

                    try:
                        after_inventory = evaluate_expression(client, DOM_INVENTORY_EXPRESSION)
                        dom_summary = install_state_summary(after_inventory, elapsed)
                        final_state = classify_install_state(dom_summary)
                        dom_summary["classified_state"] = final_state
                        dom_observations.append(dom_summary)
                        terminal = final_state in {"REPORTED_SUCCESS", "REPORTED_FAILURE"}
                        terminal_streak = terminal_streak + 1 if terminal else 0
                    except Exception as exc:
                        report["dom_observation_error_type"] = type(exc).__name__
                        final_state = "DOM_OBSERVATION_LOST"
                        terminal_streak = 0

                    if terminal_streak >= 3 or elapsed >= args.observation_timeout_seconds:
                        break
                    time.sleep(0.4)

                report["wizard_snapshots"] = wizard_snapshots
                report["wizard_snapshot_count"] = len(wizard_snapshots)
                report["observed_workflow_buttons"] = observed_workflow_buttons(wizard_snapshots)
                report["expected_sequence_observed"] = expected_sequence_observed(wizard_snapshots)
                report["dom_observations"] = dom_observations
                report["final_dom_state"] = final_state
                # Give spooler registration a bounded settling interval. This is
                # independent evidence, not a retry of the installer.
                time.sleep(3)
                report["windows_after"] = collect_windows_state()
                report["installation_verification"] = verify_windows_installation(
                    report["windows_after"], final_state == "REPORTED_SUCCESS"
                )
                if after_inventory is not None:
                    report["after"] = install_state_summary(after_inventory)
                    report["after_inventory"] = after_inventory

                windows_verified = report["installation_verification"]["result"] == "WINDOWS_DRIVER_AND_QUEUE_VERIFIED_UNPRINTED"
                if final_state == "REPORTED_SUCCESS" and not windows_verified:
                    report["result"] = "CALIBRATION_APP_SUCCESS_WINDOWS_INSTALLATION_UNCONFIRMED"
                    report["requires_manual_review"] = True
                    exit_code = 3
                elif final_state == "REPORTED_SUCCESS" and report["expected_sequence_observed"]:
                    report["result"] = "CALIBRATION_CAPTURED_DRIVER_INSTALL_REPORTED_SUCCESS"
                elif final_state == "REPORTED_SUCCESS":
                    report["result"] = "CALIBRATION_PARTIAL_DRIVER_INSTALL_REPORTED_SUCCESS"
                    report["requires_manual_review"] = True
                    exit_code = 3
                elif final_state == "REPORTED_FAILURE":
                    report["result"] = "CALIBRATION_CAPTURED_DRIVER_INSTALL_REPORTED_FAILURE"
                    report["requires_manual_review"] = True
                    exit_code = 3
                else:
                    report["result"] = "CALIBRATION_CAPTURED_OUTCOME_UNCONFIRMED"
                    report["requires_manual_review"] = True
                    exit_code = 3
    except Exception as exc:
        report["error_type"] = type(exc).__name__
        if action_attempt_started:
            report["install_action_dispatched"] = None
            report["result"] = "CALIBRATION_ACTION_OUTCOME_UNKNOWN_REVIEW_REQUIRED"
            report["requires_manual_review"] = True
            exit_code = 3
        else:
            report["install_action_dispatched"] = False
            report["result"] = "CALIBRATION_INSPECTION_FAILED_NO_CLICK"
            exit_code = 2
    finally:
        socket.close()

    finish(report, args.output, exit_code)


if __name__ == "__main__":
    main()
