"""
KiotViet Auto Print - Trợ lý Kỹ thuật & Tự động hoá Thiết bị Ngoại vi
Bản quyền (C) KiotViet 2026. Hỗ trợ đa ngành: Retail, FNB, Hotel, Salon.
v2.0.0 (SCAN -> CONFIRM -> EXECUTE):
- Tự quét phần cứng đa cổng (USB chưa cài driver + Windows Printers + LAN 9100 + COM).
- Gửi detected_devices khi đăng ký PIN; agent đọc trước khi bắt đầu (READY_TO_START).
- Checklist 5 bước trực quan, lý do tiếng Việt dễ hiểu (không bao giờ hiện lỗi Python).
- Nút "Tự sửa lỗi 1 chạm": dọn Spooler + xử lý nhảy cổng USB + in hóa đơn thử 80mm.
"""
import sys
import os
import json
import time
import random
import threading
import tkinter as tk
from tkinter import ttk, messagebox
from urllib import request as urlrequest
from urllib import error as urlerror

from printer_support.hardware_scanner import scan_all, classify_queue
from printer_support.receipt_fix import (
    clear_spooler, list_windows_printers, build_test_print_payload,
    build_label_test_payload, detect_usb_port_jumps, send_raw_print,
    send_lan_raw_print, kick_cash_drawer, get_default_printer_name,
)
from printer_support import client_driver_install, silent_driver_install

APP_VERSION = "3.1.0"

# Windows printing & spooler API imports
try:
    import win32print
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False

DEFAULT_BACKEND_URL = "https://kov-autoprint-api.onrender.com"
# Build-time override: Build-Client-Exe.ps1 injects via --backend-url; a
# backend_url.txt next to the exe wins over the compiled default, and the
# per-user config file wins over both. The customer never types a URL.
_BUNDLED_BACKEND_URL = getattr(sys, "_KOV_BACKEND_URL", None) or DEFAULT_BACKEND_URL
CONFIG_FILE = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"),
                           "KiotVietAutoPrint", "config.json")


def load_backend_url():
    try:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False)
                                                  else __file__))
        sidecar = os.path.join(exe_dir, "backend_url.txt")
        if os.path.exists(sidecar):
            with open(sidecar, "r", encoding="utf-8") as f:
                url = f.read().strip()
                if url:
                    return url
    except OSError:
        pass
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f).get("backend_url") or _BUNDLED_BACKEND_URL
    except (OSError, ValueError):
        return _BUNDLED_BACKEND_URL


def save_backend_url(url):
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"backend_url": url}, f)


class BackendClient:
    """HTTP client cho kênh /api/client/* của Broker. Thread-safe, không giữ state nhạy cảm."""

    def __init__(self, base_url, log=lambda msg: None):
        self.base = base_url.rstrip("/")
        self.client_id = None
        self.pin = None
        self.session_code = None
        self.poll_interval = 3
        self.connected = False
        self.detected_devices = []
        self._log = log

    def _post(self, path, payload, timeout=12):
        req = urlrequest.Request(
            self.base + path, method="POST",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urlrequest.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def register(self, machine=None, detected_devices=None):
        payload = {"customer_consent": True,
                   "machine": machine or os.environ.get("COMPUTERNAME", "")}
        if detected_devices is not None:
            payload["detected_devices"] = detected_devices
        data = self._post("/api/client/register", payload, timeout=55)
        self.client_id = data["client_id"]
        self.pin = data["pin"]
        self.session_code = data.get("support_session_code")
        self.poll_interval = int(data.get("poll_interval_seconds", 3))
        self.connected = True
        return data

    def poll(self):
        return self._post("/api/client/poll",
                          {"client_id": self.client_id, "client_pin": self.pin})

    def report(self, job_id, lease_token, status, reason_code=None):
        body = {"client_id": self.client_id, "client_pin": self.pin,
                "job_id": job_id, "lease_token": lease_token, "status": status}
        if reason_code:
            body["reason_code"] = reason_code
        return self._post("/api/client/report", body)

    def heartbeat(self, job_id, lease_token):
        return self._post("/api/client/heartbeat",
                          {"client_id": self.client_id, "client_pin": self.pin,
                           "job_id": job_id, "lease_token": lease_token})


# Checklist 5 bước chuẩn Support Hub AI.
CHECKLIST_STEPS = [
    "Kết nối máy tính quầy thu ngân",
    "Xác nhận thiết bị",          # + ": <display_name>"
    "Cài đặt driver chuẩn & kiểm tra cổng USB/LAN",
    "Thiết lập khổ giấy & dọn hàng đợi in",
    "In trang hóa đơn thử thực tế",
]

SYMBOL_WAIT = "○"
SYMBOL_RUN = "⏳"
SYMBOL_DONE = "✓"
SYMBOL_FAIL = "✗"


class KiotVietAutoPrintApp:
    def __init__(self, root):
        self.root = root
        self.root.title("KiotViet Auto Print - Trợ lý Kỹ thuật Tự động")
        self.root.geometry("640x760")
        self.root.minsize(560, 680)
        self.root.configure(bg="#F4F6F9")

        self.backend = BackendClient(load_backend_url(), log=self.log_message)
        self.pin_code = None
        self.registration = None
        self.active_job = None
        self.kicked_events = set()
        self.stop_event = threading.Event()
        self.worker_thread = None
        self.scan_lock = threading.Lock()
        self.detected_devices = []
        self.offline_pin = self.generate_pin()
        self.is_connected = False
        self.status_text = tk.StringVar(value="Đang kết nối máy chủ hỗ trợ...")

        self.setup_ui()
        self.log_message(f"Khởi tạo KiotViet Auto Print v{APP_VERSION} thành công.")
        self.reset_checklist()
        # Scan hardware first (never blocks the UI), then register with results.
        threading.Thread(target=self._scan_then_register, daemon=True).start()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------------
    # SCAN -> đăng ký phiên
    # ------------------------------------------------------------------
    def _scan_then_register(self):
        self._set_step(0, SYMBOL_RUN, "Đang kiểm tra kết nối máy chủ...")
        devices = []
        try:
            devices, recommended, plan = self._scan_hardware()
            self.detected_devices = devices
            self.root.after(0, lambda: self.render_device_list(devices))
        except Exception:
            devices = []
        try:
            self._set_step(0, SYMBOL_RUN)
            data = self.backend.register(
                machine=os.environ.get("COMPUTERNAME", ""),
                detected_devices=devices or None)
            self.pin_code = data["pin"]
            self.registration = data
            self.root.after(0, lambda: self._registration_ok(data))
        except Exception as exc:
            self.root.after(0, lambda: self._registration_failed(self._friendly_error(exc)))

    def _scan_hardware(self):
        """Quét đa cổng; không bao giờ làm sập UI."""
        try:
            return scan_all()
        except Exception:
            return [], None, ""

    def _registration_ok(self, data):
        self.is_connected = True
        self.lbl_pin.config(text=f"{self.pin_code[:3]} {self.pin_code[3:]}")
        self.status_text.set("Đã kết nối - chờ kỹ thuật viên xử lý lệnh")
        self.lbl_status.config(fg="#28A745")
        self.lbl_status_icon.config(text="🟢")
        expires = time.strftime("%H:%M:%S", time.localtime(data["expires_at"]))
        self.log_message(f"Đã đăng ký phiên với máy chủ. Mã kết nối thật: {self.pin_code} (hết hạn {expires}).")
        self.log_message("Gửi mã PIN này vào khung Livechat để kỹ thuật viên AI hỗ trợ.")
        self._set_step(0, SYMBOL_DONE)
        step2_name = CHECKLIST_STEPS[1]
        devices = self.detected_devices
        if devices:
            thermal = [d for d in devices
                       if d.get("category") in ("thermal_receipt", "label_barcode")]
            if thermal:
                chosen = next((d for d in thermal if d.get("recommended")), thermal[0])
                self.log_message(f"Đã nhận diện: {chosen['display_name']} ({chosen.get('connection', 'USB')}).")
                self.lbl_step2_detail.config(text=f"{step2_name}: {chosen['display_name']}")
            else:
                self.lbl_step2_detail.config(text=f"{step2_name}: Chưa thấy máy in hóa đơn/tem nào")
        else:
            self.lbl_step2_detail.config(text=f"{step2_name}: Không quét được thiết bị (không ảnh hưởng hỗ trợ)")
        if self.worker_thread is None or not self.worker_thread.is_alive():
            self.stop_event.clear()
            self.worker_thread = threading.Thread(target=self._poll_loop, daemon=True)
            self.worker_thread.start()

    def _registration_failed(self, error_text):
        self.is_connected = False
        self.pin_code = self.offline_pin
        self.lbl_pin.config(text=f"{self.offline_pin[:3]} {self.offline_pin[3:]}")
        self.status_text.set("Chưa kết nối máy chủ - mã PIN chưa có hiệu lực")
        self.lbl_status.config(fg="#D9381E")
        self.lbl_status_icon.config(text="🔴")
        self._set_step(0, SYMBOL_FAIL, error_text)
        self.log_message(f"Không đăng ký được với máy chủ: {error_text}")
        self.log_message("Mã PIN hiển thị chỉ để demo. Kiểm tra mạng rồi bấm 'Kết nối lại'.")

    def retry_registration(self):
        self.log_message("Đang thử kết nối lại máy chủ...")
        self.status_text.set("Đang kết nối máy chủ hỗ trợ...")
        self.lbl_status.config(fg="#E67E22")
        self.lbl_status_icon.config(text="🟡")
        self.reset_checklist()
        threading.Thread(target=self._scan_then_register, daemon=True).start()

    @staticmethod
    def _friendly_error(exc):
        """Chuyển lỗi kỹ thuật thành tiếng Việt dễ hiểu - không bao giờ traceback."""
        text = str(exc)
        if "urlopen error" in text or "getaddrinfo failed" in text or "Name or service" in text:
            return "Không truy cập được Internet. Vui lòng kiểm tra mạng/Wi-Fi."
        if "timed out" in text.lower():
            return "Máy chủ phản hồi chậm. Vui lòng thử lại sau ít phút."
        if "CERTIFICATE" in text.upper() or "SSL" in text.upper():
            return "Lỗi chứng bảo mật kết nối. Vui lòng kiểm tra ngày giờ của máy tính."
        if "HTTP Error 409" in text or "WORKER_UNAVAILABLE" in text:
            return "Trung tâm hỗ trợ đang bận hoặc bảo trì. Vui lòng thử lại sau."
        if "HTTP Error" in text:
            return "Máy chủ từ chối kết nối. Vui lòng thử 'Kết nối lại' hoặc gọi kỹ thuật viên."
        return "Kết nối không thành công. Vui lòng kiểm tra mạng rồi thử lại."

    # ------------------------------------------------------------------
    # Vòng lặp nhận lệnh từ Broker
    # ------------------------------------------------------------------
    def _poll_loop(self):
        while not self.stop_event.is_set():
            try:
                data = self.backend.poll()
                job = data.get("job")
                if job and self.active_job is None:
                    self.active_job = job
                    self.root.after(0, lambda j=job: self.log_message(
                        f"Nhận lệnh từ kỹ thuật viên (phiên {j['job_id'][:16]}...). Bắt đầu xử lý."))
                    self._execute_job(job)
                    self.active_job = None
                elif job:
                    try:
                        self.backend.heartbeat(job["job_id"], job["lease_token"])
                    except Exception:
                        pass
                for cmd in (data.get("commands") or []):
                    if cmd.get("type") == "DRAWER_KICK":
                        key = (cmd.get("job_id"), cmd.get("kick_at"))
                        if key not in self.kicked_events:
                            self.kicked_events.add(key)
                            ok, pname = kick_cash_drawer()
                            msg = (f"Đã gửi xung mở két tiền qua máy in: {pname}"
                                   if ok else "Không gửi được lệnh mở két tiền. Kiểm tra máy in bill & dây RJ11.")
                            self.root.after(0, lambda m=msg: self.log_message(m))
                session = data.get("session") or {}
                self._update_session_ui(session)
            except Exception:
                self.root.after(0, lambda: self._mark_offline())
            self.stop_event.wait(self.backend.poll_interval or 3)

    def _update_session_ui(self, session):
        status = session.get("status")
        if not status:
            return
        mapping = {
            "AUTHORIZED_NOT_STARTED": ("Sẵn sàng - chờ kỹ thuật viên yêu cầu xử lý", "#28A745", "🟢"),
            "READY_TO_START": ("Sẵn sàng - chờ kỹ thuật viên yêu cầu xử lý", "#28A745", "🟢"),
            "QUEUED": ("Kỹ thuật viên đã yêu cầu - chờ nhận lệnh...", "#E67E22", "🟡"),
            "CONNECTING": ("Đang nhận lệnh xử lý từ kỹ thuật viên...", "#E67E22", "🟡"),
            "WAITING_PRINT_CONFIRMATION": ("Đã xử lý xong - chờ bạn xác nhận kết quả trên Livechat", "#0070BA", "🔵"),
            "COMPLETED": ("Hoàn tất! Máy in hoạt động tốt.", "#28A745", "🟢"),
            "NEED_HUMAN": ("Cần kỹ thuật viên hỗ trợ thêm - đã báo về trung tâm", "#D9381E", "🔴"),
            "FAILED": ("Xử lý không thành công - đã báo về trung tâm", "#D9381E", "🔴"),
            "CANCELLED": ("Yêu cầu đã được dừng.", "#666666", "⚪"),
        }
        if status in mapping:
            text, color, icon = mapping[status]
            self.root.after(0, lambda: (self.status_text.set(text),
                                        self.lbl_status.config(fg=color),
                                        self.lbl_status_icon.config(text=icon)))

    def _mark_offline(self):
        self.lbl_status_icon.config(text="🟡")
        self.lbl_status.config(fg="#E67E22")
        self.status_text.set("Mất kết nối máy chủ - đang thử lại...")

    # ------------------------------------------------------------------
    # EXECUTE: checklist 5 bước trên máy khách
    # ------------------------------------------------------------------
    def _resolve_target(self, job):
        """Đích thiết bị: ưu tiên target gửi kèm job (commit 4de7930), fallback scan."""
        for key in ("target_device", "target_device_id"):
            value = job.get(key)
            if not value:
                continue
            if isinstance(value, dict) and value.get("device_id"):
                return value
            match = next((d for d in (self.detected_devices or [])
                          if d.get("device_id") == value), None)
            if match:
                return match
        devices = self.detected_devices or []
        thermal = [d for d in devices if d.get("category") in ("thermal_receipt", "label_barcode")]
        return next((d for d in thermal if d.get("recommended")), thermal[0] if thermal else None)

    def _execute_job(self, job):
        step3_failed = None
        try:
            self.root.after(0, lambda: self.reset_checklist(running=True))
            # Bước 1-2: kết nối & xác nhận thiết bị (đích danh máy khách đã chốt)
            self._set_step(0, SYMBOL_DONE)
            target = self._resolve_target(job)
            if target:
                self.root.after(0, lambda: self.lbl_step2_detail.config(
                    text=f"{CHECKLIST_STEPS[1]}: {target['display_name']}"))
                self._set_step(1, SYMBOL_DONE)
            else:
                self._set_step(1, SYMBOL_FAIL, "Không tìm thấy máy in hóa đơn/tem nào. "
                                               "Vui lòng kiểm tra nguồn máy in và cắm lại dây USB.")
            # Bước 3: cài driver chuẩn & kiểm tra cổng USB/LAN (chạy ngầm 100%,
            # v2.3 universal engine: KV804/POS-80/Xprinter/LAN 9100, không pnputil)
            self._set_step(2, SYMBOL_RUN, "Đang cài driver tự động (chạy ngầm)...")
            installed, reason, detail = silent_driver_install.silent_install_device(
                target, printers=list_windows_printers())
            if not installed and reason in ('PAYLOAD_MISSING', 'WIN32_UNAVAILABLE'):
                # Fallback: backend download + legacy elevation path (vẫn ẩn).
                installed, reason, detail = client_driver_install.install_kv804_driver(
                    backend_base_url=self.backend.base,
                    printers=list_windows_printers())
            if installed:
                self.root.after(0, lambda d=detail: self.log_message(d))
                jumps = detect_usb_port_jumps()
                if jumps:
                    self.root.after(0, lambda: self.log_message(
                        "Phát hiện cổng máy in thay đổi (như USB001 → USB002). Đã ghi nhận để sửa khổ giấy/kết nối."))
                self._set_step(2, SYMBOL_DONE)
            else:
                step3_failed = detail
                self._set_step(2, SYMBOL_FAIL, detail)
                self.log_message(f"Bước 3 chưa hoàn tất: {reason}")
            # Bước 4: dọn hàng đợi in (chạy dù Bước 3 lỗi — dọn dẹp luôn có lợi)
            self._set_step(3, SYMBOL_RUN, "Đang dọn hàng đợi in...")
            cleaned = clear_spooler()
            self.root.after(0, lambda: self.log_message(f"Đã dọn {cleaned} lệnh in bị kẹt."))
            self._set_step(3, SYMBOL_DONE if not step3_failed else SYMBOL_FAIL)
            # Bước 5: in thử — chỉ khi driver đã cài, KHÔNG in khi Bước 3 lỗi
            printed = False
            if not step3_failed:
                self._set_step(4, SYMBOL_RUN, "Đang gửi trang in thử 80mm...")
                printed = self._print_test_to_thermal(target)
                if printed:
                    self._set_step(4, SYMBOL_DONE)
                    self.root.after(0, lambda: messagebox.showinfo(
                        "KiotViet Auto Print",
                        "Kỹ thuật viên đã xử lý xong và gửi một trang in thử.\n"
                        "Vui lòng kiểm tra giấy in rồi báo lại trên khung chat!"))
                else:
                    self._set_step(4, SYMBOL_FAIL,
                                   "Không in được trang thử. Vui lòng kiểm tra nguồn máy in, nắp máy, "
                                   "giấy in và dây kết nối rồi thử lại.")
            else:
                self._set_step(4, SYMBOL_FAIL,
                               "Bỏ qua in thử vì Bước 3 chưa hoàn tất (driver chưa sẵn sàng).")
            if step3_failed:
                self.backend.report(job["job_id"], job["lease_token"], "NEED_HUMAN", "WORKER_ERROR")
            else:
                self.backend.report(job["job_id"], job["lease_token"],
                                    "WAITING_PRINT_CONFIRMATION" if printed else "NEED_HUMAN",
                                    None if printed else "WORKER_ERROR")
        except Exception:
            self._set_step(4, SYMBOL_FAIL,
                           "Xảy ra lỗi không xác định khi xử lý. Đã báo kỹ thuật viên hỗ trợ thêm.")
            try:
                self.backend.report(job["job_id"], job["lease_token"], "NEED_HUMAN", "WORKER_ERROR")
            except Exception:
                pass

    def _print_test_to_thermal(self, target_device):
        """In thử trên máy in nhiệt đã chốt; cấm in nhầm máy A4/virtual."""
        printers = list_windows_printers()
        candidates = []
        for p in printers:
            category = classify_queue(p.get("name", ""), p.get("driver", ""), p.get("port", ""))
            if category in ("thermal_receipt", "label_barcode"):
                candidates.append(p)
        if target_device:
            by_port = [p for p in candidates
                       if (p.get("port") or "").upper() == str(target_device.get("port") or "").upper()
                       and target_device.get("port")]
            if by_port:
                candidates = by_port
            else:
                entry = silent_driver_install.resolve_catalog_entry(target_device)
                wanted_names = {
                    str(entry.get("printer_name", "")).lower(),
                    str(entry.get("driver_name", "")).lower(),
                    str(target_device.get("display_name", "")).lower(),
                } - {""}
                by_name = [p for p in candidates
                           if str(p.get("name", "")).lower() in wanted_names
                           or str(p.get("driver", "")).lower() in wanted_names]
                if by_name:
                    candidates = by_name
        if not candidates:
            if target_device and str(target_device.get("connection") or "").upper() == "LAN":
                ip = str(target_device.get("port") or "").replace("IP_", "")
                if ip:
                    is_label = target_device.get("category") == "label_barcode"
                    payload = (build_label_test_payload if is_label else build_test_print_payload)(
                        self.pin_code or "------", time.strftime("%Y-%m-%d %H:%M:%S"))
                    if send_lan_raw_print(ip, payload):
                        self.root.after(0, lambda ip=ip: self.log_message(
                            f"Đã gửi trang in thử trực tiếp qua LAN {ip}:9100"))
                        return True
            return False
        is_label = bool(target_device and target_device.get("category") == "label_barcode")
        payload_fn = build_label_test_payload if is_label else build_test_print_payload
        payload = payload_fn(self.pin_code or "------",
                             time.strftime("%Y-%m-%d %H:%M:%S"))
        for printer in candidates:
            if send_raw_print(printer["name"], payload):
                self.root.after(0, lambda name=printer["name"]: self.log_message(
                    f"Đã gửi trang in thử tới: {name}"))
                return True
        return False

    # ------------------------------------------------------------------
    # Checklist UI helpers
    # ------------------------------------------------------------------
    def _set_step(self, index, symbol, detail=None):
        def apply():
            labels, details = self.checklist_labels, self.checklist_details
            labels[index].config(text=symbol,
                                 fg={"✓": "#28A745", "✗": "#D9381E",
                                     "⏳": "#E67E22", "○": "#999999"}.get(symbol, "#333333"))
            if detail is not None:
                details[index].config(text=detail)
            # reason text for failures also logged once
            if symbol == SYMBOL_FAIL and detail:
                self.log_message(f"Bước {index + 1} gặp vấn đề: {detail}")
        self.root.after(0, apply)

    def reset_checklist(self, running=False):
        for i, label in enumerate(self.checklist_labels):
            label.config(text=SYMBOL_RUN if running and i == 0 else SYMBOL_WAIT, fg="#999999")
        self.lbl_step2_detail.config(text=CHECKLIST_STEPS[1])

    # ------------------------------------------------------------------
    # Thiết bị UI
    # ------------------------------------------------------------------
    def render_device_list(self, devices):
        for child in self.devices_frame.winfo_children():
            child.destroy()
        thermal, peripherals, others = [], [], []
        for d in devices or []:
            cat = d.get("category")
            if cat in ("thermal_receipt", "label_barcode"):
                thermal.append(d)
            elif cat in ("barcode_scanner", "customer_display", "time_attendance", "soundbox_kv66"):
                peripherals.append(d)
            else:
                others.append(d)
        if not thermal and not peripherals and not others:
            tk.Label(self.devices_frame, text="Chưa quét được thiết bị nào.",
                     font=("Segoe UI", 9), bg="white", fg="#777777").pack(anchor="w", pady=2)
            return
        tk.Label(self.devices_frame, text="🖨 Máy in hóa đơn / tem:",
                 font=("Segoe UI", 9, "bold"), bg="white", fg="#0070BA").pack(anchor="w", pady=(2, 0))
        if thermal:
            for d in thermal:
                star = " ⭐" if d.get("recommended") else ""
                color = "#28A745" if d.get("recommended") else "#333333"
                tk.Label(self.devices_frame,
                         text=f"• {d['display_name']}{star} — {d.get('status_text', '')}",
                         font=("Segoe UI", 9), bg="white", fg=color, wraplength=480,
                         justify="left").pack(anchor="w")
        else:
            tk.Label(self.devices_frame, text="• Không thấy máy in hóa đơn/tem nào cắm vào máy.",
                     font=("Segoe UI", 9), bg="white", fg="#D9381E").pack(anchor="w")
        if peripherals:
            tk.Label(self.devices_frame, text="🔌 Thiết bị ngoại vi quầy (Quét mã / QR / Chấm công):",
                     font=("Segoe UI", 9, "bold"), bg="white", fg="#0070BA").pack(anchor="w", pady=(6, 0))
            for d in peripherals[:6]:
                st = d.get("status_text", "")
                color = "#D9381E" if "CẢNH BÁO" in st else "#28A745"
                tk.Label(self.devices_frame, text=f"• {d['display_name']} — {st}",
                         font=("Segoe UI", 8), bg="white", fg=color, wraplength=480,
                         justify="left").pack(anchor="w")
        if others:
            tk.Label(self.devices_frame, text="🖥 Máy in khác / văn phòng:",
                     font=("Segoe UI", 9, "bold"), bg="white", fg="#666666").pack(anchor="w", pady=(6, 0))
            for d in others[:6]:
                tk.Label(self.devices_frame, text=f"• {d['display_name']} — {d.get('status_text', '')}",
                         font=("Segoe UI", 8), bg="white", fg="#888888", wraplength=480,
                         justify="left").pack(anchor="w")

    # ------------------------------------------------------------------
    # Thao tác thiết bị
    # ------------------------------------------------------------------
    def action_one_click_fix(self):
        """Tự sửa lỗi 1 chạm: dọn Spooler + nhảy cổng USB + in hóa đơn thử 80mm."""
        self.log_message("Bắt đầu TỰ SỬA LỖI 1 CHẠM...")
        self.status_text.set("Đang tự sửa lỗi...")
        self.lbl_status.config(fg="#E67E22")
        self.lbl_status_icon.config(text="🟡")
        threading.Thread(target=self._run_one_click_fix, daemon=True).start()

    def _run_one_click_fix(self):
        try:
            cleaned = clear_spooler()
            self.log_message(f"1/3 Đã dọn {cleaned} lệnh in bị kẹt trong hàng đợi.")
            jumps = detect_usb_port_jumps()
            if jumps:
                self.log_message(f"2/3 Phát hiện cổng máy in thay đổi: {jumps}. Đã ghi nhận cấu hình mới.")
            else:
                self.log_message("2/3 Cổng máy in ổn định (không bị nhảy cổng).")
            target = None
            devices = self.detected_devices or []
            thermal = [d for d in devices if d.get("category") in ("thermal_receipt", "label_barcode")]
            target = next((d for d in thermal if d.get("recommended")), thermal[0] if thermal else None)
            printed = self._print_test_to_thermal(target)
            if printed:
                self.log_message("3/3 Đã gửi hóa đơn thử 80mm chuẩn KiotViet. Vui lòng kiểm tra giấy!")
                self.root.after(0, lambda: messagebox.showinfo(
                    "Tự sửa lỗi 1 chạm",
                    "Đã dọn hàng đợi in và gửi trang in thử.\n"
                    "Nếu giấy ra rõ nét là máy in đã hoạt động tốt!"))
                self.status_text.set("Tự sửa lỗi hoàn tất - hãy kiểm tra trang in thử")
                self.lbl_status.config(fg="#28A745")
                self.lbl_status_icon.config(text="🟢")
            else:
                self.log_message("3/3 Chưa in được trang thử. Kiểm tra nguồn máy in, nắp máy, giấy và dây cắm.")
                self.root.after(0, lambda: messagebox.showwarning(
                    "Tự sửa lỗi 1 chạm",
                    "Đã dọn hàng đợi in nhưng chưa in được trang thử.\n"
                    "Vui lòng kiểm tra nguồn máy in, giấy in và dây kết nối, "
                    "sau đó bấm lại 'Tự sửa lỗi 1 chạm'."))
                self.status_text.set("Cần kiểm tra thêm máy in (nguồn/giấy/dây)")
                self.lbl_status.config(fg="#D9381E")
                self.lbl_status_icon.config(text="🔴")
        except Exception:
            self.log_message("Tự sửa lỗi chưa hoàn tất. Vui lòng thử lại hoặc gọi kỹ thuật viên.")
            self.status_text.set("Tự sửa lỗi chưa hoàn tất - hãy thử lại")
            self.lbl_status.config(fg="#D9381E")
            self.lbl_status_icon.config(text="🔴")

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def setup_ui(self):
        header = tk.Frame(self.root, bg="#0070BA", height=64)
        header.pack(fill="x", side="top")

        tk.Label(header, text="KiotViet", font=("Segoe UI", 20, "bold"), fg="white", bg="#0070BA").pack(side="left", padx=20, pady=10)
        tk.Label(header, text="Auto Print & Peripheral Support", font=("Segoe UI", 10, "italic"),
                 fg="#E0EEF9", bg="#0070BA").pack(side="left", pady=16)

        container = tk.Frame(self.root, bg="#F4F6F9", padx=16, pady=10)
        container.pack(fill="both", expand=True)

        # PIN Card
        pin_card = tk.LabelFrame(container, text=" MÃ KẾT NỐI HỖ TRỢ AN TOÀN ", font=("Segoe UI", 10, "bold"),
                                 fg="#0070BA", bg="white", relief="groove", bd=1, padx=14, pady=10)
        pin_card.pack(fill="x", pady=6)
        tk.Label(pin_card, text="Gửi mã 6 số này vào khung Livechat để xử lý máy in:",
                 font=("Segoe UI", 9), bg="white", fg="#555555").pack(anchor="w")
        self.lbl_pin = tk.Label(pin_card, text=f"{self.offline_pin[:3]} {self.offline_pin[3:]}",
                                font=("Consolas", 28, "bold"), fg="#D9381E", bg="#FFF8F6",
                                relief="solid", bd=1, padx=18, pady=4)
        self.lbl_pin.pack(fill="x", pady=6)
        btn_box = tk.Frame(pin_card, bg="white")
        btn_box.pack(fill="x")
        self.btn_copy = tk.Button(btn_box, text="📋 Sao chép mã PIN", font=("Segoe UI", 9, "bold"),
                                  bg="#0070BA", fg="white", activebackground="#005A96",
                                  relief="flat", cursor="hand2", padx=12, pady=5, command=self.copy_pin)
        self.btn_copy.pack(side="left", padx=4)
        tk.Button(btn_box, text="🔗 Kết nối lại", font=("Segoe UI", 9), bg="#E9ECEF", fg="#333333",
                  relief="flat", cursor="hand2", padx=10, pady=5,
                  command=self.retry_registration).pack(side="left", padx=4)
        tk.Button(btn_box, text="⚙️ Máy chủ", font=("Segoe UI", 9), bg="#E9ECEF", fg="#333333",
                  relief="flat", cursor="hand2", padx=10, pady=5,
                  command=self.change_backend).pack(side="left", padx=4)

        # Status
        status_box = tk.Frame(container, bg="#F4F6F9")
        status_box.pack(fill="x", pady=3)
        self.lbl_status_icon = tk.Label(status_box, text="🟡", font=("Segoe UI", 10), bg="#F4F6F9")
        self.lbl_status_icon.pack(side="left")
        self.lbl_status = tk.Label(status_box, textvariable=self.status_text,
                                   font=("Segoe UI", 9, "bold"), fg="#E67E22", bg="#F4F6F9")
        self.lbl_status.pack(side="left", padx=5)

        # Checklist 5 bước
        check_card = tk.LabelFrame(container, text=" TIẾN TRÌNH XỬ LÝ MÁY IN ", font=("Segoe UI", 9, "bold"),
                                   fg="#333333", bg="white", relief="groove", bd=1, padx=12, pady=8)
        check_card.pack(fill="x", pady=6)
        self.checklist_labels = []
        self.checklist_details = []
        for i, step in enumerate(CHECKLIST_STEPS):
            row = tk.Frame(check_card, bg="white")
            row.pack(fill="x", pady=1)
            symbol = tk.Label(row, text=SYMBOL_WAIT, font=("Segoe UI", 11, "bold"),
                              fg="#999999", bg="white", width=3)
            symbol.pack(side="left")
            self.checklist_labels.append(symbol)
            name = step if i != 1 else f"{step}: (chờ quét thiết bị)"
            tk.Label(row, text=f"{i + 1}. {step if i != 1 else step}", font=("Segoe UI", 9),
                     bg="white", fg="#333333").pack(side="left")
            detail = tk.Label(row, text="", font=("Segoe UI", 8, "italic"),
                              bg="white", fg="#777777", wraplength=380, justify="left")
            detail.pack(side="left", padx=6)
            self.checklist_details.append(detail)
        # Step-2 dynamic name label
        self.lbl_step2_detail = self.checklist_details[1]
        self.lbl_step2_name = self.checklist_labels[1].master.winfo_children()[1]

        # Thiết bị quét được
        device_card = tk.LabelFrame(container, text=" THIẾT BỊ PHÁT HIỆN TRÊN MÁY ", font=("Segoe UI", 9, "bold"),
                                    fg="#333333", bg="white", relief="groove", bd=1, padx=12, pady=8)
        device_card.pack(fill="x", pady=6)
        self.devices_frame = tk.Frame(device_card, bg="white")
        self.devices_frame.pack(fill="x")

        # Nút Tự sửa lỗi 1 chạm
        fix_card = tk.Frame(container, bg="#F4F6F9")
        fix_card.pack(fill="x", pady=4)
        tk.Button(fix_card, text="🛠 TỰ SỬA LỖI 1 CHẠM (dọn hàng đợi + sửa cổng + in thử 80mm)",
                  font=("Segoe UI", 10, "bold"), bg="#28A745", fg="white",
                  activebackground="#1F7A34", relief="flat", cursor="hand2",
                  padx=14, pady=8, command=self.action_one_click_fix).pack(fill="x")

        # Log
        log_frame = tk.LabelFrame(container, text=" NHẬT KÝ HOẠT ĐỘNG ", font=("Segoe UI", 9, "bold"),
                                  fg="#666666", bg="white", relief="groove", bd=1, padx=10, pady=6)
        log_frame.pack(fill="both", expand=True, pady=4)
        self.txt_log = tk.Text(log_frame, font=("Segoe UI", 8), height=6, bg="#FAFAFA", fg="#333333",
                               relief="flat", wrap="word")
        self.txt_log.pack(side="left", fill="both", expand=True)
        scrollbar = tk.Scrollbar(log_frame, command=self.txt_log.yview)
        scrollbar.pack(side="right", fill="y")
        self.txt_log.config(yscrollcommand=scrollbar.set)

    def log_message(self, msg):
        timestamp = time.strftime("%H:%M:%S")
        self.txt_log.insert("end", f"[{timestamp}] {msg}\n")
        self.txt_log.see("end")

    def copy_pin(self):
        if not self.pin_code:
            messagebox.showwarning("KiotViet Auto Print", "Chưa có mã PIN hợp lệ. Hãy kết nối máy chủ trước.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.pin_code)
        self.root.update()
        self.btn_copy.config(text=" Đã sao chép!", bg="#28A745")
        self.log_message(f"Đã sao chép mã PIN {self.pin_code}. Hãy dán (Ctrl+V) vào khung Livechat.")
        self.root.after(2000, lambda: self.btn_copy.config(text="📋 Sao chép mã PIN", bg="#0070BA"))

    def change_backend(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Địa chỉ máy chủ hỗ trợ")
        dialog.geometry("460x150")
        dialog.transient(self.root)
        dialog.grab_set()
        tk.Label(dialog, text="URL máy chủ (thường đã cài sẵn, không cần chỉnh):",
                 font=("Segoe UI", 9)).pack(anchor="w", padx=14, pady=(14, 4))
        entry = tk.Entry(dialog, width=58)
        entry.pack(padx=14)
        entry.insert(0, self.backend.base)

        def save_and_retry():
            url = entry.get().strip()
            if url:
                save_backend_url(url)
                self.backend = BackendClient(url, log=self.log_message)
                self.log_message(f"Đã đổi máy chủ: {url}")
            dialog.destroy()
            self.retry_registration()

        tk.Button(dialog, text="Lưu & kết nối lại", command=save_and_retry,
                  bg="#0070BA", fg="white", relief="flat", padx=12, pady=4).pack(pady=14)

    def generate_pin(self):
        return f"{random.randint(100000, 999999)}"

    def on_close(self):
        self.stop_event.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    app = KiotVietAutoPrintApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
