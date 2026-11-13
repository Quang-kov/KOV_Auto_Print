"""Actual GUI driver for a *technician-validated* UltraViewer visual profile.

pywinauto controls ONLY local UltraViewer controls. Remote controls are matched
in the remote viewer's pixels. No assumption of a remote UIA tree or app API.
Default profile is disabled; no guessed Hardware Manager selectors are shipped.
"""
import hashlib
import importlib.util
import json
import os
import re
import tempfile
import time
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler
from .client import NoRedirect


class DriverStop(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class CustomerAction(DriverStop):
    pass


def remote_runtime_available(profile_path):
    """Worker environment probe only; not proof that remote customer input works."""
    if os.name != 'nt':
        return False
    try:
        profile = json.loads(Path(profile_path).read_text(encoding='utf-8-sig'))
        executable = Path(profile['connection']['ultraviewer_exe'])
        return (executable.is_absolute() and executable.is_file() and
                all(importlib.util.find_spec(name) is not None
                    for name in ['pywinauto', 'pyautogui', 'cv2', 'numpy']))
    except (OSError, ValueError, KeyError, TypeError, ImportError):
        return False


def contained_file(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise DriverStop("PROFILE_NOT_VALIDATED")
    return path


def validate_profile(profile, root, printer_type):
    try:
        if profile["enabled"] is not True or profile["validated"] is not True:
            raise ValueError()
        proof = profile["validation"]
        if proof.get("remote_input_delivery_verified") is not True:
            raise ValueError()
        if proof.get("installer_transfer_verified") is not True:
            raise ValueError()
        if proof["printer_type"] != printer_type or proof["connection_type"] != "USB":
            raise ValueError()
        for key in ["test_record", "windows_version", "ultraviewer_version", "hardware_manager_version", "printer_model", "printer_port", "print_surface"]:
            if not isinstance(proof[key], str) or not proof[key].strip() or "REPLACE" in proof[key]:
                raise ValueError()
        connection = profile["connection"]
        if "{partner_id}" not in connection["remote_window_title_regex"]:
            raise ValueError()
        if len(connection["expected_window_size"]) != 2 or any(type(n) is not int or n < 100 for n in connection["expected_window_size"]):
            raise ValueError()
        for key in ["partner_id_selector", "password_selector", "connect_selector"]:
            selector = connection[key]
            if not selector or set(selector) - {"auto_id", "title", "control_type", "class_name", "found_index"}:
                raise ValueError()
        for name in ["app_ready", "app_missing", "device_bound", "print_submitted"]:
            contained_file(root, profile["markers"][name])
        for name in ["probe_app", "install_app", "check_printer", "print_test"]:
            steps = profile["actions"][name]
            if not isinstance(steps, list) or not steps or len(steps) > 50:
                raise ValueError()
            for step in steps:
                op = step["op"]
                if op in {"wait_image", "click_image"}:
                    contained_file(root, step["image"])
                    if not 0.90 <= step.get("confidence", 0.96) <= 0.999:
                        raise ValueError()
                    if not 1 <= step.get("timeout_seconds", 15) <= 120:
                        raise ValueError()
                    if step.get("on_timeout", "UI_NOT_RECOGNIZED") not in {"UI_NOT_RECOGNIZED", "ADMIN_APPROVAL", "RECONNECT_USB"}:
                        raise ValueError()
                    if name == "install_app" and step.get("on_timeout") == "RECONNECT_USB":
                        raise ValueError()
                elif op == "type_text":
                    if not isinstance(step["text"], str) or len(step["text"]) > 2000:
                        raise ValueError()
                elif op == "press_keys":
                    if not isinstance(step["keys"], list) or not 1 <= len(step["keys"]) <= 3 or any(not isinstance(k, str) or not k for k in step["keys"]):
                        raise ValueError()
                elif op == "local_uia":
                    if name != "install_app" or step["action"] not in {"invoke", "set_verified_installer_path", "wait_visible", "wait_gone"}:
                        raise ValueError()
                    if not isinstance(step["window_title_regex"], str) or not step["window_title_regex"] or step["window_title_regex"] in {".*", ".+"}:
                        raise ValueError()
                    selector = step["selector"]
                    if not selector or set(selector) - {"auto_id", "title", "control_type", "class_name", "found_index"}:
                        raise ValueError()
                    if not 1 <= step.get("timeout_seconds", 15) <= 120:
                        raise ValueError()
                else:
                    raise ValueError()
        if not any(s["op"] == "local_uia" and s["action"] == "set_verified_installer_path" for s in profile["actions"]["install_app"]):
            raise ValueError()
        installer = profile["installer"]
        has_url = isinstance(installer.get("url"), str)
        has_local = isinstance(installer.get("local_path"), str)
        if has_url == has_local:
            raise ValueError()
        if has_url:
            url = urlsplit(installer["url"])
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise ValueError()
        elif not PureWindowsPath(installer["local_path"]).is_absolute() or PureWindowsPath(installer["local_path"]).suffix.lower() != ".exe":
            raise ValueError()
        if not re.fullmatch(r"[a-f0-9]{64}", installer["sha256"]):
            raise ValueError()
    except (KeyError, TypeError, ValueError, OSError):
        raise DriverStop("PROFILE_NOT_VALIDATED") from None


class RemoteDriver:
    def __init__(self, job, profile_path, checkpoint):
        self.job, self.checkpoint = job, checkpoint
        self.window, self.app, self.local_installer = None, None, None
        self.temp_directory = None
        self.connect_invoked = False
        self.connection_uncertain = False
        if not profile_path:
            raise DriverStop("PROFILE_NOT_VALIDATED")
        try:
            self.path = Path(profile_path).resolve()
            raw = self.path.read_bytes()
            expected = job.get('expected_profile_sha256')
            if expected and hashlib.sha256(raw).hexdigest() != expected:
                raise DriverStop('PROFILE_NOT_VALIDATED')
            self.profile = json.loads(raw.decode('utf-8-sig'))
        except (OSError, ValueError):
            raise DriverStop("PROFILE_NOT_VALIDATED") from None
        validate_profile(self.profile, self.path.parent, job["printer_type"])
        if os.name != "nt":
            raise DriverStop("WINDOWS_REQUIRED")
        try:
            from pywinauto import Application
            import pyautogui
            import cv2
            import numpy as np
        except ImportError:
            raise DriverStop("PROFILE_NOT_VALIDATED") from None
        self.Application, self.gui, self.cv, self.np = Application, pyautogui, cv2, np
        self.gui.FAILSAFE = True
        self.gui.PAUSE = 0.2

    def connect(self):
        connection = self.profile["connection"]
        executable = Path(connection["ultraviewer_exe"])
        if not executable.is_absolute() or not executable.is_file():
            raise DriverStop("PROFILE_NOT_VALIDATED")
        try:
            try:
                self.app = self.Application(backend="uia").connect(path=str(executable))
            except Exception:
                # Password is filled through UIA; never passed on the process command line.
                self.app = self.Application(backend="uia").start('"' + str(executable) + '"')
            main = self.app.window(title_re=connection["main_window_title_regex"])
            main.wait("visible enabled ready", timeout=15)
            credentials = self.job["connection"]
            main.child_window(**connection["partner_id_selector"]).wrapper_object().set_edit_text(credentials["partner_id"])
            main.child_window(**connection["password_selector"]).wrapper_object().set_edit_text(credentials["password"])
            self.connect_invoked = True
            main.child_window(**connection["connect_selector"]).wrapper_object().invoke()
            title_re = connection["remote_window_title_regex"].replace("{partner_id}", re.escape(credentials["partner_id"]))
            specification = self.app.window(title_re=title_re)
            specification.wait("visible enabled", timeout=20)
            self.window = specification.wrapper_object()
            self._focus()
        except DriverStop:
            self.connection_uncertain = self.connect_invoked
            raise
        except Exception:
            self.connection_uncertain = self.connect_invoked
            raise DriverStop("CONNECTION_FAILED") from None

    def _focus(self):
        try:
            self.window.set_focus()
            rect = self.window.rectangle()
            if [rect.width(), rect.height()] != self.profile["connection"]["expected_window_size"]:
                raise DriverStop("UI_NOT_RECOGNIZED")
            partner_id = self.job["connection"]["partner_id"]
            if partner_id not in self.window.window_text():
                raise DriverStop("UI_NOT_RECOGNIZED")
            import ctypes
            if ctypes.windll.user32.GetForegroundWindow() != self.window.handle:
                raise DriverStop("UI_NOT_RECOGNIZED")
            return rect
        except DriverStop:
            raise
        except Exception:
            raise DriverStop("UI_NOT_RECOGNIZED") from None

    def _matches(self, image, confidence=0.96):
        rect = self._focus()
        screen = self.np.array(self.gui.screenshot(region=(rect.left, rect.top, rect.width(), rect.height())))
        screen = self.cv.cvtColor(screen, self.cv.COLOR_RGB2GRAY)
        template = self.cv.imread(str(contained_file(self.path.parent, image)), self.cv.IMREAD_GRAYSCALE)
        if template is None or float(template.std()) < 3 or template.shape[0] > screen.shape[0] or template.shape[1] > screen.shape[1]:
            raise DriverStop("PROFILE_NOT_VALIDATED")
        result = self.cv.matchTemplate(screen, template, self.cv.TM_CCOEFF_NORMED)
        mask = (result >= confidence).astype("uint8")
        count, labels, _, _ = self.cv.connectedComponentsWithStats(mask, connectivity=8)
        matches = []
        for component in range(1, count):
            scores = self.np.where(labels == component, result, -1)
            y, x = self.np.unravel_index(scores.argmax(), scores.shape)
            matches.append((rect.left + int(x) + template.shape[1]//2,
                            rect.top + int(y) + template.shape[0]//2))
        if len(matches) > 1:
            raise DriverStop("UI_NOT_RECOGNIZED")
        return matches

    def _run_steps(self, name, protected=False):
        for step in self.profile["actions"][name]:
            self.checkpoint(allow_cancel=not protected)
            op = step["op"]
            if op == "local_uia":
                self._local_uia(step)
                continue
            self._focus()
            if op in {"wait_image", "click_image"}:
                deadline = time.monotonic() + step.get("timeout_seconds", 15)
                match = []
                while time.monotonic() < deadline:
                    self.checkpoint(allow_cancel=not protected)
                    match = self._matches(step["image"], step.get("confidence", 0.96))
                    if match:
                        break
                    time.sleep(0.5)
                if not match:
                    code = step.get("on_timeout", "UI_NOT_RECOGNIZED")
                    if code in {"ADMIN_APPROVAL", "RECONNECT_USB"}:
                        raise CustomerAction(code)
                    raise DriverStop(code)
                if op == "click_image":
                    self._focus()
                    self.gui.click(*match[0])
            elif op == "press_keys":
                self.gui.hotkey(*step["keys"])
            elif op == "type_text":
                # ASCII-only typing avoids changing the customer's clipboard.
                if not step["text"].isascii():
                    raise DriverStop("PROFILE_NOT_VALIDATED")
                self.gui.write(step["text"], interval=0.025)

    def _local_uia(self, step):
        """Operate a calibrated UltraViewer file transfer dialog on support PC.

        The support-side file path must never be typed into the customer's Run
        dialog. Native controls are restricted to this UltraViewer process.
        """
        try:
            spec = self.app.window(title_re=step["window_title_regex"])
            control = spec.child_window(**step["selector"])
            timeout = step.get("timeout_seconds", 15)
            action = step["action"]
            if action == "wait_gone":
                control.wait_not("visible", timeout=timeout)
                return
            spec.wait("visible enabled", timeout=timeout)
            spec.wrapper_object().set_focus()
            control.wait("visible enabled ready", timeout=timeout)
            if action == "invoke":
                control.wrapper_object().invoke()
            elif action == "set_verified_installer_path":
                if self.local_installer is None:
                    raise DriverStop("PROFILE_NOT_VALIDATED")
                control.wrapper_object().set_edit_text(str(self.local_installer))
        except DriverStop:
            raise
        except Exception:
            raise DriverStop("UI_NOT_RECOGNIZED") from None

    def probe_app(self):
        self._run_steps("probe_app")
        ready = self._matches(self.profile["markers"]["app_ready"])
        missing = self._matches(self.profile["markers"]["app_missing"])
        # A timeout is NOT evidence that the application is absent.
        if bool(ready) == bool(missing):
            raise DriverStop("UI_NOT_RECOGNIZED")
        return bool(ready)

    def _prepare_installer(self):
        installer = self.profile["installer"]
        self.temp_directory = tempfile.TemporaryDirectory(prefix="kv_verified_installer_")
        path = Path(self.temp_directory.name) / "KiotVietHardwareManager_setup.exe"
        digest, size = hashlib.sha256(), 0
        def copy_verified(source, output):
            nonlocal size
            while block := source.read(1024*1024):
                self.checkpoint()
                size += len(block)
                if size > 128*1024*1024:
                    raise DriverStop("PROFILE_NOT_VALIDATED")
                digest.update(block)
                output.write(block)
        try:
            with path.open("wb") as output:
                if "local_path" in installer:
                    source_path = Path(installer["local_path"])
                    if not source_path.is_absolute() or not source_path.is_file():
                        raise DriverStop("PROFILE_NOT_VALIDATED")
                    with source_path.open("rb") as source:
                        copy_verified(source, output)
                else:
                    opener = build_opener(ProxyHandler({}), NoRedirect())
                    with opener.open(Request(installer["url"]), timeout=30) as response:
                        copy_verified(response, output)
            if digest.hexdigest() != installer["sha256"] or size == 0:
                raise DriverStop("PROFILE_NOT_VALIDATED")
        except DriverStop:
            raise
        except Exception:
            raise DriverStop("DRIVER_FAILED") from None
        self.local_installer = path

    def install_app(self):
        self._prepare_installer()
        # Profile must transfer this verified local file through UltraViewer and
        # run it on the customer machine. These steps are NOT guessed by the LLM.
        self._run_steps("install_app", protected=True)

    def check_printer(self):
        self._run_steps("check_printer")
        # Marker must include exact model + port selected during profile validation.
        return bool(self._matches(self.profile["markers"]["device_bound"]))

    def print_test(self):
        self._run_steps("print_test", protected=True)
        return bool(self._matches(self.profile["markers"]["print_submitted"]))

    def close(self):
        failed = self.connection_uncertain
        try:
            if self.window is not None:
                self.window.close()  # Close viewer, not customer app or driver installer.
                self.window = None
            if self.connect_invoked and not self.connection_uncertain:
                pattern = self.profile["connection"]["remote_window_title_regex"].replace("{partner_id}", re.escape(self.job["connection"]["partner_id"]))
                if self.app.windows(title_re=pattern):
                    failed = True
        except Exception:
            failed = True
        finally:
            if self.temp_directory:
                self.temp_directory.cleanup()
                self.temp_directory = None
        if failed:
            # Uncertain connection may finish opening asynchronously. Quarantine
            # the desktop rather than connecting the next customer.
            raise DriverStop("WORKER_ERROR") from None
