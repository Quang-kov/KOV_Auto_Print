"""Guarded LOCAL lab automation of the pinned native KV804 installer.

INSPECT opens/reads the inner setup; INSTALL acts only on that same inspected
process. Windows dependencies are lazy imports, so guards can be tested on Linux.
No remote control, outer installer execution, UAC automation or printing here.
"""
import argparse
import ctypes
import datetime as dt
import hashlib
import json
import os
import platform
import re
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

from scripts.kv804_windows_verification import collect_windows_state

ROOT = Path(__file__).resolve().parents[1]
CONFIRM = "INSTALL-KV804-INNER-LAB"


class LabBlocked(RuntimeError):
    pass


def require(condition, reason):
    if not condition:
        raise LabBlocked(reason)


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def label_key(text):
    return " ".join(str(text).replace("&", "").split()).casefold()


def verify_payload(exe, profile):
    exe = Path(exe).resolve(strict=True)
    require(exe.name == profile["exe_name"], "INNER_EXE_NAME_MISMATCH")
    require(sha256_file(exe) == profile["exe_sha256"], "INNER_EXE_HASH_MISMATCH")
    records = []
    for item in profile["payload_files"]:
        relative = Path(item["relative_path"])
        require(not relative.is_absolute() and ".." not in relative.parts,
                "PROFILE_PAYLOAD_PATH_INVALID")
        file = (exe.parent / relative).resolve(strict=True)
        require(file.is_relative_to(exe.parent), "PAYLOAD_OUTSIDE_INSTALL_DIRECTORY")
        digest = sha256_file(file)
        require(digest in item["sha256_allowed"], "PAYLOAD_HASH_MISMATCH:" + relative.name)
        records.append({"relative_path": item["relative_path"], "sha256": digest})
    return {"exe_sha256": profile["exe_sha256"], "payload_files": records}


def validate_snapshot(snapshot, profile, allow_disabled=False, enabled_keys=None):
    require(snapshot.get("window_class") == profile["window_class"], "MAIN_WINDOW_CLASS_MISMATCH")
    require(label_key(snapshot.get("title", "")) in
            [label_key(x) for x in profile["window_titles"]], "MAIN_WINDOW_TITLE_MISMATCH")
    require(snapshot.get("visible") is True, "MAIN_WINDOW_NOT_VISIBLE")
    require(allow_disabled or snapshot.get("enabled") is True, "MAIN_WINDOW_DISABLED")
    controls = snapshot.get("controls", [])
    required_enabled = set(profile["controls"]) if enabled_keys is None else set(enabled_keys)
    require(required_enabled <= set(profile["controls"]), "ENABLED_CONTROL_POLICY_INVALID")
    result = {}
    for key, expected in profile["controls"].items():
        matches = [c for c in controls if c.get("id") == expected["id"]]
        require(len(matches) == 1, "CONTROL_MISSING_OR_AMBIGUOUS:" + key)
        control = matches[0]
        require(control.get("kind") == expected["kind"], "CONTROL_TYPE_MISMATCH:" + key)
        require(label_key(control.get("label", "")) in [label_key(x) for x in expected["labels"]],
                "CONTROL_LABEL_MISMATCH:" + key)
        require(control.get("visible") is True, "CONTROL_HIDDEN:" + key)
        require(type(control.get("enabled")) is bool, "CONTROL_ENABLE_STATE_UNKNOWN:" + key)
        require(allow_disabled or key not in required_enabled or control["enabled"] is True,
                "CONTROL_DISABLED:" + key)
        if expected["kind"] in ("RadioButton", "CheckBox"):
            require(type(control.get("checked")) is int and control["checked"] in (0, 1),
                    "CONTROL_CHECK_STATE_UNKNOWN:" + key)
        result[key] = control
    return result


def validate_inspection(evidence, identity, profile, now=None):
    require(evidence.get("result") == "INNER_INSPECTION_READY", "INSPECTION_NOT_READY")
    require(evidence.get("profile_sha256") == sha256_file(ROOT / "config/kv804-inner-driver-profile.json"),
            "INSPECTION_PROFILE_MISMATCH")
    require(evidence.get("exe_sha256") == profile["exe_sha256"], "INSPECTION_EXE_MISMATCH")
    try:
        collected = dt.datetime.fromisoformat(evidence["collected_at_utc"])
        age = ((now or dt.datetime.now(dt.timezone.utc)) - collected).total_seconds()
    except (ValueError, KeyError, TypeError):
        raise LabBlocked("INSPECTION_TIMESTAMP_INVALID")
    require(0 <= age <= 1800, "INSPECTION_STALE_OR_FUTURE")
    require(evidence.get("identity") == identity, "INSPECTED_PROCESS_CHANGED")
    validate_snapshot(evidence.get("snapshot", {}), profile, enabled_keys={"usb_probe", "install"})


def validate_windows_baseline(state):
    require(state.get("printer_query_succeeded") is True and
            state.get("driver_query_succeeded") is True, "WINDOWS_QUERY_FAILED")
    require(isinstance(state.get("drivers"), list) and isinstance(state.get("printers"), list),
            "WINDOWS_QUERY_FORMAT_INVALID")
    require(state.get("spooler_status") == "Running", "SPOOLER_NOT_RUNNING")
    # Collector includes partial/name-only matches. Do not install over uncertain leftovers.
    require(not state["drivers"] and not state["printers"], "EXISTING_KV804_DRIVER_OR_QUEUE_REVIEW_REQUIRED")
    require(state.get("usb_query_succeeded") is True, "USB_QUERY_FAILED")
    devices = state.get("usb_devices")
    require(isinstance(devices, list) and len(devices) == 1, "USB_DEVICE_MISSING_OR_AMBIGUOUS")
    require(devices[0].get("status") == "OK" and
            re.fullmatch(r"[0-9a-f]{64}", str(devices[0].get("instance_sha256", ""))),
            "USB_DEVICE_NOT_READY")
    return devices[0]["instance_sha256"]


def parse_probe_dialog(dialog, profile):
    spec = profile["usb_probe_dialog"]
    require(dialog.get("owned") is True and dialog.get("window_class") == spec["window_class"],
            "USB_PROBE_DIALOG_NOT_OWNED")
    require(dialog.get("title") in spec["titles"], "USB_PROBE_DIALOG_TITLE_MISMATCH")
    text = "\n".join(dialog.get("texts", []))
    match = re.fullmatch(spec["message_pattern"], text.strip(), re.IGNORECASE)
    require(match is not None, "USB_PROBE_MESSAGE_OR_PORT_UNRECOGNIZED")
    buttons = dialog.get("buttons", [])
    ack = spec["ack"]
    require(len(buttons) == 1 and buttons[0].get("id") == ack["id"] and
            buttons[0].get("kind") == ack["kind"] and
            label_key(buttons[0].get("label", "")) in [label_key(x) for x in ack["labels"]] and
            buttons[0].get("visible") is True and buttons[0].get("enabled") is True,
            "USB_PROBE_ACK_UNRECOGNIZED")
    return match.group(1).upper()


def verify_usb_install(state, expected_port):
    result = {"result": "WINDOWS_INSTALLATION_UNCONFIRMED", "physical_print_verified": False,
              "expected_port": expected_port, "expected_driver_registered": False,
              "matching_usb_queues": []}
    if (state.get("printer_query_succeeded") is not True or
            state.get("driver_query_succeeded") is not True or
            not isinstance(state.get("printers"), list) or not isinstance(state.get("drivers"), list)):
        return result
    result["expected_driver_registered"] = any(
        str(d.get("Name", "")).strip().casefold() == "kv804" for d in state["drivers"])
    queues = [p for p in state["printers"] if
              str(p.get("DriverName", "")).strip().casefold() == "kv804"]
    result["matching_usb_queues"] = [p for p in queues if
                                    str(p.get("PortName", "")).strip().upper() == expected_port]
    if (result["expected_driver_registered"] and len(queues) == 1
            and len(result["matching_usb_queues"]) == 1 and state.get("spooler_status") == "Running"):
        result["result"] = "WINDOWS_KV804_DRIVER_AND_USB_QUEUE_VERIFIED_UNPRINTED"
    elif queues:
        result["result"] = "WINDOWS_QUEUE_DRIVER_OR_PORT_REVIEW_REQUIRED"
    elif result["expected_driver_registered"]:
        result["result"] = "WINDOWS_DRIVER_REGISTERED_QUEUE_MISSING"
    return result


class AttemptJournal:
    """Persistent exclusive claim across project versions; failures never clear it."""
    def __init__(self, path):
        self.path = Path(path)
        self.record = None

    def claim(self, identity):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        require(not self.path.with_suffix(".rearm.lock").exists(), "REARM_IN_PROGRESS")
        record = {"created_at_utc": utc_now(), "identity": identity,
                  "stage": "CLAIMED_BEFORE_UI_ACTIONS", "install_click_planned": False}
        try:
            with self.path.open("x", encoding="utf-8") as stream:
                json.dump(record, stream, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            raise LabBlocked("PREVIOUS_INNER_ATTEMPT_REVIEW_REQUIRED")
        self.record = record

    def update(self, stage, **fields):
        require(self.record is not None, "ATTEMPT_NOT_CLAIMED")
        self.record.update(stage=stage, updated_at_utc=utc_now(), **fields)
        # Use a sibling temporary file and atomic replace. A crash keeps the old claim.
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(self.record, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.path)


def execute_install(ui, profile, inspection, journal, report, state_reader=collect_windows_state,
                    clock=time.monotonic, pause=time.sleep, timeout=120):
    """Core is adapter-driven for guard tests; no retry of UI actions."""
    ui.verify_integrity()
    validate_inspection(inspection, ui.identity(), profile)
    require(ui.is_elevated(), "INSTALLER_ADMIN_REQUIRED")
    require(not ui.dialogs(), "UNEXPECTED_DIALOG_BEFORE_INSTALL")
    validate_snapshot(ui.snapshot(), profile, enabled_keys={"usb_probe", "install"})
    before = state_reader()
    report["windows_before"] = before
    device = validate_windows_baseline(before)
    journal.claim(ui.identity())
    report["attempt_claimed"] = True
    try:
        for key, wanted in (("os", 1), ("connection", 1), ("model", 1), ("default_printer", 0)):
            ui.verify_integrity()
            require(ui.identity() == inspection["identity"], "INSPECTED_PROCESS_CHANGED")
            require(not ui.dialogs(), "UNEXPECTED_DIALOG_DURING_SELECTION")
            controls = validate_snapshot(ui.snapshot(), profile, enabled_keys=set())
            if controls[key]["checked"] != wanted:
                require(controls[key]["enabled"] is True, "CONTROL_DISABLED:" + key)
                journal.update("SELECTING:" + key)
                ui.click_control(profile["controls"][key]["id"])
                report["actions"].append("select:" + key if wanted else "uncheck:" + key)
                require(validate_snapshot(ui.snapshot(), profile, enabled_keys=set())[key]["checked"] == wanted,
                        "SELECTION_NOT_CONFIRMED:" + key)
        report["snapshot_after_selection"] = ui.snapshot()
        journal.update("USB_PROBE_CLICK_PLANNED")
        ui.verify_integrity()
        require(ui.identity() == inspection["identity"], "INSPECTED_PROCESS_CHANGED")
        require(not ui.dialogs(), "UNEXPECTED_DIALOG_BEFORE_PROBE")
        validate_snapshot(ui.snapshot(), profile, enabled_keys={"usb_probe"})
        ui.click_control(profile["controls"]["usb_probe"]["id"])
        report["actions"].append("check_usb_port")
        deadline = clock() + 10
        dialogs = ui.dialogs()
        while not dialogs and clock() < deadline:
            pause(0.25)
            dialogs = ui.dialogs()
        report["usb_probe_dialogs"] = dialogs
        require(len(dialogs) == 1, "USB_PROBE_DIALOG_MISSING_OR_AMBIGUOUS")
        port = parse_probe_dialog(dialogs[0], profile)
        report["expected_port"] = port
        # Adapter re-reads the same owned dialog immediately before acknowledging it.
        ui.acknowledge_probe(dialogs[0], port)
        report["actions"].append("acknowledge_usb_probe")
        # A used probe button may become disabled. Wait for the next action only,
        # while still validating all identities, labels, types and selected values.
        ready_deadline = clock() + 5
        while True:
            report["snapshot_after_probe"] = ui.snapshot()
            require(not ui.dialogs(), "UNEXPECTED_DIALOG_AFTER_PROBE")
            ui.verify_integrity()
            require(ui.identity() == inspection["identity"] and ui.is_elevated(),
                    "INSTALLER_IDENTITY_OR_ELEVATION_CHANGED")
            try:
                controls = validate_snapshot(report["snapshot_after_probe"], profile,
                                             enabled_keys={"install"})
            except LabBlocked as exc:
                if str(exc) in ("MAIN_WINDOW_DISABLED", "CONTROL_DISABLED:install") and clock() < ready_deadline:
                    pause(0.1)
                    continue
                raise
            require(all(controls[k]["checked"] == 1 for k in ("os", "connection", "model"))
                    and controls["default_printer"]["checked"] == 0, "INSTALL_SELECTIONS_CHANGED")
            break
        fresh = state_reader()
        require(validate_windows_baseline(fresh) == device, "USB_DEVICE_CHANGED")
        report["windows_immediately_before_install"] = fresh
        report["snapshot_immediately_before_install"] = ui.snapshot()
        require(not ui.dialogs(), "UNEXPECTED_DIALOG_BEFORE_INSTALL_CLICK")
        ui.verify_integrity()
        require(ui.identity() == inspection["identity"] and ui.is_elevated(),
                "INSTALLER_IDENTITY_OR_ELEVATION_CHANGED")
        controls = validate_snapshot(report["snapshot_immediately_before_install"], profile,
                                     enabled_keys={"install"})
        require(all(controls[k]["checked"] == 1 for k in ("os", "connection", "model"))
                and controls["default_printer"]["checked"] == 0, "INSTALL_SELECTIONS_CHANGED")
        journal.update("INSTALL_CLICK_PLANNED", install_click_planned=True, expected_port=port)
        # Planned is persisted first. A native-call exception is an uncertain dispatch,
        # never permission to click again. No generic Next/Finish or popup acceptance.
        report["install_click_planned"] = True
        ui.click_control(profile["controls"]["install"]["id"])
        report["install_click_returned"] = True
        report["actions"].append("install_now")
        journal.update("INSTALL_CLICK_RETURNED")
        deadline = clock() + timeout
        while True:
            after = state_reader()
            report["windows_after"] = after
            verification = verify_usb_install(after, port)
            report["windows_verification"] = verification
            dialogs = ui.dialogs()
            report["pending_dialogs"] = dialogs
            if verification["result"] == "WINDOWS_KV804_DRIVER_AND_USB_QUEUE_VERIFIED_UNPRINTED":
                require(after.get("usb_query_succeeded") is True and
                        after.get("usb_devices") == fresh.get("usb_devices"),
                        "USB_DEVICE_CHANGED_AFTER_INSTALL")
                report["result"] = verification["result"]
                journal.update("WINDOWS_VERIFIED_UNPRINTED")
                return
            if dialogs:
                raise LabBlocked("INSTALLER_DIALOG_REQUIRES_REVIEW")
            if clock() >= deadline:
                raise LabBlocked("INSTALL_OUTCOME_UNCONFIRMED_NO_RETRY")
            pause(2)
    except Exception as exc:
        journal.update("REVIEW_REQUIRED", reason=str(exc) if isinstance(exc, LabBlocked) else type(exc).__name__)
        # Always preserve the error-state snapshot and dialogs, including pre-install failures.
        try:
            report["snapshot_at_failure"] = ui.snapshot()
            report["pending_dialogs_at_failure"] = ui.dialogs()
        except Exception as snapshot_error:
            report["failure_snapshot_error_type"] = type(snapshot_error).__name__
        # Preserve evidence even when a native call timed out after dispatch.
        if report.get("install_click_planned"):
            try:
                after = state_reader()
                report["windows_after"] = after
                report["windows_verification"] = verify_usb_install(after, report["expected_port"])
            except Exception as evidence_error:
                report["post_error_windows_evidence_error"] = type(evidence_error).__name__
        raise


def canonical_report_sha256(report):
    return hashlib.sha256(json.dumps(report, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def read_journal(path):
    path = Path(path)
    require(path.is_file(), "PREVIOUS_ATTEMPT_JOURNAL_MISSING")
    require(path.stat().st_size <= 65536, "ATTEMPT_JOURNAL_TOO_LARGE")
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    require(isinstance(value, dict), "ATTEMPT_JOURNAL_FORMAT_INVALID")
    return value


def validate_preinstall_recovery(evidence, journal, approved, profile):
    """Only the exact reviewed pre-install failure may be rearmed; no force/reset path."""
    require(isinstance(evidence, dict), "PREVIOUS_REPORT_FORMAT_INVALID")
    require(canonical_report_sha256(evidence) == approved["approved_report_canonical_sha256"],
            "PREVIOUS_REPORT_NOT_THE_REVIEWED_FAILURE")
    require(evidence.get("runner_version") == approved["previous_runner_version"] and evidence.get("action") == "INSTALL" and
            evidence.get("result") == "INNER_LAB_BLOCKED" and
            evidence.get("reason") == approved["failure_reason"], "PREVIOUS_FAILURE_NOT_RECOVERABLE")
    require(evidence.get("install_click_planned") is False and
            evidence.get("install_click_returned") is False and
            evidence.get("attempt_claimed") is True and
            evidence.get("actions") == approved["previous_actions"],
            "PREVIOUS_INSTALL_DISPATCH_NOT_EXCLUDED")
    require(evidence.get("profile_sha256") == approved["previous_profile_sha256"] and
            evidence.get("exe_sha256") == approved["exe_sha256"] == profile["exe_sha256"],
            "RECOVERY_BINARY_OR_PREVIOUS_PROFILE_MISMATCH")
    require(evidence.get("identity") == approved["identity"] == journal.get("identity"),
            "RECOVERY_JOURNAL_IDENTITY_MISMATCH")
    require(journal.get("stage") == "REVIEW_REQUIRED" and
            journal.get("reason") == approved["failure_reason"] and
            journal.get("install_click_planned") is False,
            "JOURNAL_INSTALL_DISPATCH_NOT_EXCLUDED")
    try:
        age = (dt.datetime.fromisoformat(journal["created_at_utc"]) -
               dt.datetime.fromisoformat(evidence["collected_at_utc"])).total_seconds()
    except (KeyError, ValueError, TypeError):
        raise LabBlocked("RECOVERY_JOURNAL_TIMESTAMP_INVALID")
    require(0 <= age <= 120, "RECOVERY_JOURNAL_DOES_NOT_MATCH_REPORT_TIME")
    require(validate_windows_baseline(evidence.get("windows_before", {})) ==
            approved["usb_instance_sha256"], "RECOVERY_PREVIOUS_USB_MISMATCH")
    dialogs = evidence.get("usb_probe_dialogs", [])
    require(len(dialogs) == 1 and parse_probe_dialog(dialogs[0], profile) == approved["expected_port"],
            "RECOVERY_PREVIOUS_PROBE_MISMATCH")


def rearm_preinstall_attempt(evidence, approved, profile, journal_path, ui, report,
                            state_reader=collect_windows_state, pause=time.sleep, process_guard=lambda: None):
    path = Path(journal_path)
    lock = path.with_suffix(".rearm.lock")
    owned_lock = False
    try:
        try:
            with lock.open("x", encoding="utf-8") as stream:
                owned_lock = True
                stream.write(utc_now())
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            raise LabBlocked("PREVIOUS_REARM_REQUIRES_REVIEW")
        original_hash = sha256_file(path)
        journal = read_journal(path)
        validate_preinstall_recovery(evidence, journal, approved, profile)
        report["previous_report_verified"] = True
        before = state_reader()
        report["windows_before"] = before
        require(validate_windows_baseline(before) == approved["usb_instance_sha256"],
                "RECOVERY_CURRENT_USB_MISMATCH")
        if ui is not None:
            ui.verify_integrity()
            require(ui.identity() == approved["identity"], "RECOVERY_CURRENT_PROCESS_CHANGED")
            require(ui.is_elevated(), "INSTALLER_ADMIN_REQUIRED")
            report["identity"] = ui.identity()
            dialogs = ui.dialogs()
            report["pending_dialogs_before_rearm"] = dialogs
            # A known modal disables the main dialog. Still validate its complete controls.
            validate_snapshot(ui.snapshot(), profile, allow_disabled=bool(dialogs), enabled_keys=set())
            if dialogs:
                require(len(dialogs) == 1 and parse_probe_dialog(dialogs[0], profile) ==
                        approved["expected_port"], "RECOVERY_PENDING_DIALOG_UNRECOGNIZED")
                ui.acknowledge_probe(dialogs[0], approved["expected_port"])
                report["actions"].append("acknowledge_existing_usb_probe")
                deadline = time.monotonic() + 2
                while (not ui.snapshot().get("enabled") or ui.dialogs()) and time.monotonic() < deadline:
                    pause(0.1)
            require(not ui.dialogs(), "RECOVERY_PENDING_DIALOG_REMAINS")
            controls = validate_snapshot(ui.snapshot(), profile, enabled_keys=set())
            require(all(controls[k]["checked"] == 1 for k in ("os", "connection", "model")) and
                    controls["default_printer"]["checked"] == 0, "RECOVERY_SELECTIONS_CHANGED")
            require(ui.identity() == approved["identity"], "RECOVERY_CURRENT_PROCESS_CHANGED")
            report["snapshot_after_rearm"] = ui.snapshot()
            # Begin the next lab with a fresh probe-enabled window. Cancel is pinned
            # and used only after this reviewed claim excludes any install dispatch.
            ui.close_preinstall()
            report["actions"].append("close_preinstall_window")
            report["previous_installer_closed"] = True
        else:
            report["previous_installer_not_running"] = True
        # Query again after UI acknowledgement; do not archive over manual/external installation.
        after = state_reader()
        report["windows_after"] = after
        require(validate_windows_baseline(after) == approved["usb_instance_sha256"],
                "RECOVERY_CURRENT_USB_MISMATCH")
        if ui is not None and not report.get("previous_installer_closed"):
            ui.verify_integrity()
            require(ui.identity() == approved["identity"] and not ui.dialogs(),
                    "RECOVERY_CURRENT_PROCESS_CHANGED")
        process_guard()
        require(sha256_file(path) == original_hash, "ATTEMPT_JOURNAL_CHANGED_DURING_REARM")
        archive = path.with_name(path.stem + ".preinstall-v010-" + uuid.uuid4().hex + ".json")
        os.rename(path, archive)
        report.update(result="INNER_PREINSTALL_ATTEMPT_ARCHIVED", previous_attempt_archived=True,
                      archived_journal_name=archive.name, fresh_inspection_required=True)
        # No launch, install click, driver removal, app-state edit or print here.
    finally:
        if owned_lock:
            lock.unlink()


def process_identity(pid):
    """Image, creation FILETIME and TokenElevation via limited read handles."""
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.CloseHandle.restype = w.BOOL
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = w.BOOL
    kernel.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    kernel.GetProcessTimes.restype = w.BOOL
    advapi.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    advapi.OpenProcessToken.restype = w.BOOL
    advapi.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD)]
    advapi.GetTokenInformation.restype = w.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    token = w.HANDLE()
    try:
        image, length = ctypes.create_unicode_buffer(32768), w.DWORD(32768)
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(length)):
            raise ctypes.WinError(ctypes.get_last_error())
        times = [w.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not advapi.OpenProcessToken(handle, 8, ctypes.byref(token)):
            raise ctypes.WinError(ctypes.get_last_error())
        elevated, returned = w.DWORD(), w.DWORD()
        if not advapi.GetTokenInformation(token, 20, ctypes.byref(elevated), 4, ctypes.byref(returned)):
            raise ctypes.WinError(ctypes.get_last_error())
        return {"pid": pid, "creation_filetime": (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime,
                "image": image.value, "elevated": bool(elevated.value)}
    finally:
        if token:
            kernel.CloseHandle(token)
        kernel.CloseHandle(handle)


def same_image_processes(exe):
    # Pinned basename, quoted as PowerShell data. No executable shell command from the user.
    name = exe.name.replace("'", "''")
    command = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
               "$ErrorActionPreference='Stop'; "
               f"$p=@(Get-CimInstance Win32_Process -Filter \"Name='{name}'\" | "
               "Select-Object ProcessId,ExecutablePath); ConvertTo-Json -InputObject $p -Compress")
    completed = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                               capture_output=True, check=True, timeout=30)
    processes = json.loads(completed.stdout.decode("utf-8-sig"))
    require(isinstance(processes, list), "PROCESS_QUERY_FORMAT_INVALID")
    matches = []
    for p in processes:
        require(p.get("ExecutablePath"), "INSTALLER_PROCESS_PATH_NOT_READABLE")
        if Path(p["ExecutablePath"]).resolve() == exe:
            matches.append(int(p["ProcessId"]))
    return matches


class NativeInstaller:
    def __init__(self, exe, profile, launch):
        from pywinauto import Desktop
        self.exe, self.profile = Path(exe).resolve(), profile
        self.desktop = Desktop(backend="win32")
        verify_payload(self.exe, profile)
        matches = same_image_processes(self.exe)
        require(len(matches) <= 1, "MULTIPLE_INNER_INSTALLER_PROCESSES")
        if not matches:
            require(launch, "INSPECTED_INSTALLER_NOT_RUNNING")
            # No RunAs, no outer installer, no silent flags. CWD supplies bundled driver files.
            self.child = subprocess.Popen([str(self.exe)], cwd=str(self.exe.parent))
            self.pid = self.child.pid
        else:
            self.pid = matches[0]
        deadline = time.monotonic() + 15
        while True:
            windows = self.desktop.windows(process=self.pid, visible_only=True)
            candidates = [x for x in windows if x.class_name() == profile["window_class"] and
                          label_key(x.window_text()) in [label_key(t) for t in profile["window_titles"]]]
            if candidates:
                require(len(candidates) == 1, "MAIN_WINDOW_AMBIGUOUS")
                self.main = candidates[0]
                break
            require(time.monotonic() < deadline, "MAIN_WINDOW_NOT_FOUND")
            time.sleep(0.25)
        self.identity()  # Check process path before any UI read/action.

    def identity(self):
        p = process_identity(self.pid)
        require(Path(p["image"]).resolve() == self.exe, "PROCESS_IMAGE_PATH_MISMATCH")
        require(self.main.process_id() == self.pid, "MAIN_WINDOW_PROCESS_CHANGED")
        return {"pid": self.pid, "creation_filetime": p["creation_filetime"],
                "window_handle": self.main.handle, "exe_sha256": self.profile["exe_sha256"]}

    def is_elevated(self):
        return process_identity(self.pid)["elevated"]

    def verify_integrity(self):
        self.identity()
        verify_payload(self.exe, self.profile)
        require(same_image_processes(self.exe) == [self.pid], "INSTALLER_PROCESS_SET_CHANGED")

    @staticmethod
    def control_record(control):
        kind = control.friendly_class_name()
        record = {"id": control.control_id(), "kind": kind,
                  "label": control.window_text()[:240], "visible": control.is_visible(),
                  "enabled": control.is_enabled(), "handle": control.handle}
        if kind in ("RadioButton", "CheckBox"):
            record["checked"] = control.get_check_state()
        return record

    def snapshot(self):
        return {"window_class": self.main.class_name(), "title": self.main.window_text()[:240],
                "visible": self.main.is_visible(), "enabled": self.main.is_enabled(),
                "controls": [self.control_record(c) for c in self.main.children()][:160]}

    def click_control(self, control_id):
        self.verify_integrity()
        require(not self.dialogs(), "UNEXPECTED_DIALOG_BEFORE_NATIVE_CLICK")
        keys = [k for k, spec in self.profile["controls"].items() if spec["id"] == control_id]
        require(len(keys) == 1, "ACTION_CONTROL_NOT_IN_PROFILE")
        controls = validate_snapshot(self.snapshot(), self.profile, enabled_keys={keys[0]})
        if control_id == self.profile["controls"]["install"]["id"]:
            require(self.is_elevated(), "INSTALLER_ADMIN_REQUIRED")
            require(all(controls[k]["checked"] == 1 for k in ("os", "connection", "model"))
                    and controls["default_printer"]["checked"] == 0, "INSTALL_SELECTIONS_CHANGED")
        matches = [c for c in self.main.children() if c.control_id() == control_id]
        require(len(matches) == 1, "CONTROL_CHANGED_BEFORE_CLICK")
        require(matches[0].is_visible() and matches[0].is_enabled(), "CONTROL_NOT_CLICKABLE")
        matches[0].click()  # Native button messages; never global click_input/keyboard.

    def close_preinstall(self):
        self.click_control(self.profile["controls"]["cancel"]["id"])
        deadline = time.monotonic() + 5
        while True:
            matches = same_image_processes(self.exe)
            if not matches:
                return
            require(matches == [self.pid], "RECOVERY_PROCESS_SET_CHANGED")
            require(time.monotonic() < deadline, "PREINSTALL_WINDOW_DID_NOT_CLOSE")
            time.sleep(0.1)

    def owned_by_main(self, hwnd):
        from ctypes import wintypes as w
        user = ctypes.WinDLL("user32", use_last_error=True)
        user.GetWindow.argtypes = [w.HWND, w.UINT]
        user.GetWindow.restype = w.HWND
        seen = set()
        while hwnd and hwnd not in seen:
            seen.add(hwnd)
            hwnd = user.GetWindow(hwnd, 4)  # GW_OWNER, not caption-only matching.
            if hwnd == self.main.handle:
                return True
        return False

    def dialogs(self):
        result = []
        for window in self.desktop.windows(process=self.pid, visible_only=True):
            if window.handle == self.main.handle:
                continue
            if window.class_name() != "#32770":
                continue
            controls = [self.control_record(c) for c in window.children()][:100]
            result.append({"handle": window.handle, "title": window.window_text()[:240],
                           "window_class": window.class_name(), "owned": self.owned_by_main(window.handle),
                           "texts": [c["label"] for c in controls if c["kind"] == "Static" and c["label"]],
                           "buttons": [c for c in controls if c["kind"] == "Button" and c["visible"]]})
        return result

    def acknowledge_probe(self, dialog, port):
        self.verify_integrity()
        require(self.is_elevated(), "INSTALLER_ADMIN_REQUIRED")
        fresh = self.dialogs()
        require(len(fresh) == 1 and fresh[0]["handle"] == dialog["handle"], "USB_PROBE_DIALOG_CHANGED")
        require(parse_probe_dialog(fresh[0], self.profile) == port, "USB_PROBE_PORT_CHANGED")
        window = self.desktop.window(handle=dialog["handle"]).wrapper_object()
        ack_id = self.profile["usb_probe_dialog"]["ack"]["id"]
        matches = [c for c in window.children() if c.control_id() == ack_id]
        require(len(matches) == 1, "USB_PROBE_ACK_CHANGED")
        current = self.control_record(matches[0])
        recheck = dict(fresh[0], buttons=[current])
        require(parse_probe_dialog(recheck, self.profile) == port, "USB_PROBE_ACK_CHANGED")
        require(window.process_id() == self.pid and self.owned_by_main(window.handle),
                "USB_PROBE_DIALOG_NOT_OWNED")
        matches[0].click()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--action", choices=("INSPECT", "INSTALL", "REARM"), required=True)
    parser.add_argument("--exe-path", default=None)
    parser.add_argument("--confirm-lab", default="")
    parser.add_argument("--inspection", default=str(ROOT / "runtime/installer-lab/kv804-inner-inspection.json"))
    parser.add_argument("--previous-install-evidence", default=None)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    profile_path = ROOT / "config/kv804-inner-driver-profile.json"
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    journal_path = Path(os.environ.get("LOCALAPPDATA", str(ROOT / "runtime"))) / "KiotVietPrinterPoC/lab-attempts/kv804-inner-install.json"
    report = {"runner_version": "0.1.11", "action": args.action, "collected_at_utc": utc_now(),
              "profile_sha256": sha256_file(profile_path), "exe_sha256": profile["exe_sha256"],
              "runtime_selectors_validated": False, "actions": [], "attempt_claimed": False,
              "install_click_planned": False, "install_click_returned": False,
              "print_action_dispatched": False, "physical_print_verified": False,
              "result": "INNER_LAB_BLOCKED"}
    exit_code = 3
    try:
        require(sys.platform == "win32", "WINDOWS_REQUIRED")
        require(struct.calcsize("P") == 8 and platform.machine().lower() in ("amd64", "x86_64")
                and sys.getwindowsversion().build >= 19041
                and sys.getwindowsversion().product_type == 1, "WINDOWS_11_X64_REQUIRED")
        report["windows_build"] = sys.getwindowsversion().build
        report["python_pointer_bits"] = struct.calcsize("P") * 8
        if args.action == "INSTALL":
            require(args.confirm_lab == CONFIRM, "INSTALL_CONFIRMATION_MISMATCH")
            require(not journal_path.exists(), "PREVIOUS_INNER_ATTEMPT_REVIEW_REQUIRED")
        if args.action == "REARM":
            require(args.confirm_lab == "REARM-KV804-PREINSTALL-LAB", "REARM_CONFIRMATION_MISMATCH")
            require(args.previous_install_evidence is not None, "PREVIOUS_INSTALL_EVIDENCE_REQUIRED")
            evidence = json.loads(Path(args.previous_install_evidence).read_text(encoding="utf-8-sig"))
            approved = json.loads((ROOT / "config/kv804-preinstall-recovery.json").read_text())
            exe = Path(args.exe_path or profile["default_exe_path"]).resolve()
            verify_payload(exe, profile)
            validate_preinstall_recovery(evidence, read_journal(journal_path), approved, profile)
            matches = same_image_processes(exe)
            require(len(matches) <= 1, "MULTIPLE_INNER_INSTALLER_PROCESSES")
            ui = NativeInstaller(exe, profile, launch=False) if matches else None
            rearm_preinstall_attempt(evidence, approved, profile, journal_path, ui, report,
                process_guard=lambda: require(same_image_processes(exe) ==
                                               ([] if report.get("previous_installer_closed") else matches),
                                               "RECOVERY_PROCESS_SET_CHANGED"))
        else:
            ui = NativeInstaller(args.exe_path or profile["default_exe_path"], profile,
                                 launch=args.action == "INSPECT")
            report.update(identity=ui.identity(), elevated=ui.is_elevated(), snapshot=ui.snapshot(),
                          pending_dialogs=ui.dialogs(), previous_attempt_present=journal_path.exists())
            validate_snapshot(report["snapshot"], profile, enabled_keys={"usb_probe", "install"})
            require(not report["pending_dialogs"], "UNEXPECTED_DIALOG_DURING_INSPECTION")
            report["runtime_selectors_validated"] = True
            if args.action == "INSPECT":
                report["windows_before"] = collect_windows_state()
                validate_windows_baseline(report["windows_before"])
                require(ui.is_elevated(), "INSTALLER_ADMIN_REQUIRED")
                require(not journal_path.exists(), "PREVIOUS_INNER_ATTEMPT_REVIEW_REQUIRED")
                report["result"] = "INNER_INSPECTION_READY"
            else:
                inspection = json.loads(Path(args.inspection).read_text(encoding="utf-8-sig"))
                execute_install(ui, profile, inspection, AttemptJournal(journal_path), report)
        exit_code = 0
    except LabBlocked as exc:
        report["reason"] = str(exc)
    except Exception as exc:
        report["reason"] = "UNEXPECTED_ERROR_REVIEW_REQUIRED"
        report["error_type"] = type(exc).__name__
        if isinstance(exc, FileNotFoundError):
            report["reason"] = "INNER_EXE_OR_PAYLOAD_MISSING"
        if isinstance(exc, ModuleNotFoundError):
            report["reason"] = "INNER_LAB_DEPENDENCY_MISSING"
        if isinstance(exc, OSError):
            report["winerror"] = getattr(exc, "winerror", None)
            if report["winerror"] == 740:
                report["reason"] = "INSTALLER_ADMIN_REQUIRED"
        # Do not publish arbitrary exception strings containing customer paths/data.
    finally:
        output = Path(args.output).resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("KV804 inner lab evidence written:", output)
        print("Result:", report["result"])
        if report.get("reason"):
            print("Reason:", report["reason"])
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
