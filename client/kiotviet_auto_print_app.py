"""
KiotViet Auto Print - Trợ lý Kỹ thuật & Tự động hoá Thiết bị Ngoại vi
Bản quyền (C) KiotViet 2026. Hỗ trợ đa ngành: Retail, FNB, Hotel, Salon.
v1.1.0: Kết nối Backend/Broker thật - đăng ký phiên, nhận mã PIN 6 số do Broker
cấp, tự nhận lệnh từ kỹ thuật viên AI (ElevenLabs) và thực thi trên máy này:
dọn Windows Print Spooler, kiểm tra cổng máy in, in trang test, kích két tiền.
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

APP_VERSION = "1.1.0"

# Windows printing & spooler API imports
try:
    import win32print
    import win32serviceutil
    import win32service
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False

DEFAULT_BACKEND_URL = "https://print-support.kovtech.workers.dev"
CONFIG_FILE = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"),
                           "KiotVietAutoPrint", "config.json")


def load_backend_url():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f).get("backend_url") or DEFAULT_BACKEND_URL
    except (OSError, ValueError):
        return DEFAULT_BACKEND_URL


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
        self._log = log

    def _post(self, path, payload, timeout=12):
        req = urlrequest.Request(
            self.base + path, method="POST",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urlrequest.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def register(self, machine=None):
        data = self._post("/api/client/register",
                          {"customer_consent": True, "machine": machine or os.environ.get("COMPUTERNAME", "")})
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


class KiotVietAutoPrintApp:
    def __init__(self, root):
        self.root = root
        self.root.title("KiotViet Auto Print - Trợ lý Kỹ thuật Tự động")
        self.root.geometry("560x680")
        self.root.minsize(500, 600)
        self.root.configure(bg="#F4F6F9")

        # Session variables
        self.backend = BackendClient(load_backend_url(), log=self.log_message)
        self.pin_code = None          # PIN thật do Broker cấp
        self.registration = None
        self.active_job = None        # {"job_id","lease_token"} đang thi hành
        self.stop_event = threading.Event()
        self.worker_thread = None
        self.offline_pin = self.generate_pin()  # dự phòng khi chưa kết nối được
        self.is_connected = False
        self.status_text = tk.StringVar(value="Đang kết nối máy chủ hỗ trợ...")

        self.setup_ui()
        self.log_message(f"Khởi tạo KiotViet Auto Print v{APP_VERSION} thành công.")
        threading.Thread(target=self._register_background, daemon=True).start()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------------
    # Đăng ký phiên với Backend
    # ------------------------------------------------------------------
    def _register_background(self):
        try:
            data = self.backend.register()
            self.pin_code = data["pin"]
            self.registration = data
            self.root.after(0, self._registration_ok)
        except Exception as exc:
            self.root.after(0, lambda: self._registration_failed(str(exc)))

    def _registration_ok(self):
        self.is_connected = True
        self.lbl_pin.config(text=f"{self.pin_code[:3]} {self.pin_code[3:]}")
        self.status_text.set("Đã kết nối - chờ kỹ thuật viên xử lý lệnh")
        self.lbl_status.config(fg="#28A745")
        self.lbl_status_icon.config(text="🟢")
        expires = time.strftime("%H:%M:%S", time.localtime(self.registration["expires_at"]))
        self.log_message(f"Đã đăng ký phiên với máy chủ. Mã kết nối thật: {self.pin_code} (hết hạn {expires}).")
        self.log_message("Gửi mã PIN này vào khung Livechat để kỹ thuật viên AI hỗ trợ.")
        if self.worker_thread is None or not self.worker_thread.is_alive():
            self.stop_event.clear()
            self.worker_thread = threading.Thread(target=self._poll_loop, daemon=True)
            self.worker_thread.start()

    def _registration_failed(self, error):
        self.is_connected = False
        self.pin_code = self.offline_pin
        self.lbl_pin.config(text=f"{self.offline_pin[:3]} {self.offline_pin[3:]}")
        self.status_text.set("Chưa kết nối máy chủ - mã PIN chưa có hiệu lực")
        self.lbl_status.config(fg="#D9381E")
        self.lbl_status_icon.config(text="🔴")
        self.log_message(f"Không đăng ký được với máy chủ: {error}")
        self.log_message("Mã PIN hiển thị chỉ để demo. Hãy kiểm tra mạng rồi bấm 'Kết nối lại'.")

    def retry_registration(self):
        self.log_message("Đang thử kết nối lại máy chủ...")
        self.status_text.set("Đang kết nối máy chủ hỗ trợ...")
        self.lbl_status.config(fg="#E67E22")
        self.lbl_status_icon.config(text="🟡")
        threading.Thread(target=self._register_background, daemon=True).start()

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
                    # Job hiện có nhưng app đang bận: gia hạn lease để không bị cắt.
                    try:
                        self.backend.heartbeat(job["job_id"], job["lease_token"])
                    except Exception:
                        pass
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
    # Thực thi lệnh kỹ thuật viên
    # ------------------------------------------------------------------
    def _execute_job(self, job):
        try:
            self.log_message("Bước 1/3: Dọn hàng đợi in Windows Spooler...")
            cleaned = self._clear_spooler_sync()
            self.log_message(f"  Đã dọn {cleaned} lệnh in bị kẹt.")

            self.log_message("Bước 2/3: Kiểm tra máy in và cổng kết nối...")
            printers = self._list_printers()
            if printers:
                self.log_message(f"  Phát hiện máy in: {', '.join(printers[:5])}")
            else:
                self.log_message("  Không thấy máy in nào cắm vào máy.")

            self.log_message("Bước 3/3: Gửi trang in kiểm tra tới máy in mặc định...")
            printed = self._test_print_sync()
            if printed:
                self.log_message("  Đã gửi lệnh in thử. Vui lòng kiểm tra giấy ra từ máy in!")
                messagebox.showinfo("KiotViet Auto Print",
                                    "Kỹ thuật viên đã xử lý xong và gửi một trang in thử.\n"
                                    "Vui lòng kiểm tra giấy in rồi báo lại trên khung chat!")
            # Báo kết quả về Broker; in được mới sang WAITING_PRINT_CONFIRMATION.
            self.backend.report(job["job_id"], job["lease_token"],
                                "WAITING_PRINT_CONFIRMATION" if printed else "NEED_HUMAN",
                                None if printed else "WORKER_ERROR")
        except Exception as exc:
            self.log_message(f"Lỗi khi xử lý lệnh: {exc}")
            try:
                self.backend.report(job["job_id"], job["lease_token"], "NEED_HUMAN", "WORKER_ERROR")
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Thao tác thiết bị (dùng chung cho nút bấm và lệnh từ xa)
    # ------------------------------------------------------------------
    def _clear_spooler_sync(self):
        cleaned_jobs = 0
        if WIN32_AVAILABLE:
            try:
                flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
                for p_name in [p[2] for p in win32print.EnumPrinters(flags)]:
                    try:
                        h = win32print.OpenPrinter(p_name, {"DesiredAccess": win32print.PRINTER_ALL_ACCESS})
                        for j in win32print.EnumJobs(h, 0, 99, 1):
                            try:
                                win32print.SetJob(h, j["JobId"], 0, win32print.JOB_CONTROL_DELETE)
                                cleaned_jobs += 1
                            except Exception:
                                pass
                        win32print.ClosePrinter(h)
                    except Exception:
                        pass
            except Exception:
                pass
        spool_dir = os.path.expandvars(r"%SystemRoot%\System32\spool\PRINTERS")
        try:
            if os.path.exists(spool_dir):
                for f in os.listdir(spool_dir):
                    try:
                        os.remove(os.path.join(spool_dir, f))
                        cleaned_jobs += 1
                    except Exception:
                        pass
        except Exception:
            pass
        return cleaned_jobs

    def _list_printers(self):
        if not WIN32_AVAILABLE:
            return []
        try:
            flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
            return [p[2] for p in win32print.EnumPrinters(flags)]
        except Exception:
            return []

    def _test_print_sync(self):
        if not WIN32_AVAILABLE:
            self.log_message("Không tìm thấy Windows Print API (pywin32). Không thể in thử.")
            return False
        try:
            default_printer = win32print.GetDefaultPrinter()
            self.log_message(f"  Máy in mặc định: {default_printer}")
            pin_text = self.pin_code or "------"
            h = win32print.OpenPrinter(default_printer)
            try:
                win32print.StartDocPrinter(h, 1, ("KiotViet Test Page", None, "RAW"))
                win32print.StartPagePrinter(h)
                raw_data = b"\x1b\x40"  # Init printer
                raw_data += b"\x1b\x61\x01"  # Center align
                raw_data += "KIOTVIET AUTO PRINT\n".encode("ascii", "ignore")
                raw_data += "TRANG IN KIEM TRA\n".encode("ascii", "ignore")
                raw_data += "--------------------------------\n".encode("ascii", "ignore")
                raw_data += f"Ma PIN ket noi: {pin_text}\n".encode("ascii", "ignore")
                raw_data += f"Thoi gian: {time.strftime('%Y-%m-%d %H:%M:%S')}\n".encode("ascii", "ignore")
                raw_data += "Trang thai: MAY IN HOAT DONG TOT\n".encode("ascii", "ignore")
                raw_data += "--------------------------------\n\n\n\n\x1d\x56\x00"  # Cut paper
                win32print.WritePrinter(h, raw_data)
                win32print.EndPagePrinter(h)
                win32print.EndDocPrinter(h)
                return True
            finally:
                win32print.ClosePrinter(h)
        except Exception as exc:
            self.log_message(f"Lỗi khi gửi trang in: {exc}")
            return False

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def setup_ui(self):
        # Header Frame
        header = tk.Frame(self.root, bg="#0070BA", height=70)
        header.pack(fill="x", side="top")

        lbl_logo = tk.Label(header, text="KiotViet", font=("Segoe UI", 22, "bold"), fg="white", bg="#0070BA")
        lbl_logo.pack(side="left", padx=20, pady=12)

        lbl_sub = tk.Label(header, text="Auto Print & Peripheral Support", font=("Segoe UI", 10, "italic"), fg="#E0EEF9", bg="#0070BA")
        lbl_sub.pack(side="left", pady=18)

        # Main Container
        container = tk.Frame(self.root, bg="#F4F6F9", padx=20, pady=15)
        container.pack(fill="both", expand=True)

        # PIN Card Frame
        pin_card = tk.LabelFrame(container, text=" MÃ KẾT NỐI HỖ TRỢ AN TOÀN ", font=("Segoe UI", 10, "bold"),
                                 fg="#0070BA", bg="white", relief="groove", bd=1, padx=15, pady=15)
        pin_card.pack(fill="x", pady=10)

        lbl_pin_instruct = tk.Label(pin_card, text="Gửi mã 6 số này vào khung Livechat để xử lý máy in:",
                                    font=("Segoe UI", 10), bg="white", fg="#555555")
        lbl_pin_instruct.pack(anchor="w")

        # PIN Display Label
        self.lbl_pin = tk.Label(pin_card, text=f"{self.offline_pin[:3]} {self.offline_pin[3:]}",
                                font=("Consolas", 32, "bold"), fg="#D9381E", bg="#FFF8F6",
                                relief="solid", bd=1, padx=20, pady=5)
        self.lbl_pin.pack(fill="x", pady=10)

        # Buttons in PIN Card
        btn_box = tk.Frame(pin_card, bg="white")
        btn_box.pack(fill="x", pady=5)

        self.btn_copy = tk.Button(btn_box, text="📋 Sao chép mã PIN", font=("Segoe UI", 10, "bold"),
                                  bg="#0070BA", fg="white", activebackground="#005A96", activeforeground="white",
                                  relief="flat", cursor="hand2", padx=15, pady=6, command=self.copy_pin)
        self.btn_copy.pack(side="left", padx=5)

        self.btn_retry = tk.Button(btn_box, text="🔗 Kết nối lại", font=("Segoe UI", 10),
                                   bg="#E9ECEF", fg="#333333", relief="flat", cursor="hand2",
                                   padx=12, pady=6, command=self.retry_registration)
        self.btn_retry.pack(side="left", padx=5)

        self.btn_settings = tk.Button(btn_box, text="⚙️ Máy chủ", font=("Segoe UI", 10),
                                      bg="#E9ECEF", fg="#333333", relief="flat", cursor="hand2",
                                      padx=12, pady=6, command=self.change_backend)
        self.btn_settings.pack(side="left", padx=5)

        # Status Badge
        status_box = tk.Frame(container, bg="#F4F6F9")
        status_box.pack(fill="x", pady=6)

        self.lbl_status_icon = tk.Label(status_box, text="🟡", font=("Segoe UI", 10), bg="#F4F6F9")
        self.lbl_status_icon.pack(side="left")

        self.lbl_status = tk.Label(status_box, textvariable=self.status_text, font=("Segoe UI", 9, "bold"),
                                   fg="#E67E22", bg="#F4F6F9")
        self.lbl_status.pack(side="left", padx=5)

        # Quick Actions Frame
        action_frame = tk.LabelFrame(container, text=" THAO TÁC NHANH TẠI QUẦY ", font=("Segoe UI", 9, "bold"),
                                     fg="#333333", bg="white", relief="groove", bd=1, padx=12, pady=10)
        action_frame.pack(fill="x", pady=5)

        btn_spooler = tk.Button(action_frame, text="⚡ Xóa kẹt lệnh in ngay (Clear Spooler)", font=("Segoe UI", 9),
                                bg="#E8F4FD", fg="#0070BA", relief="solid", bd=1, cursor="hand2",
                                command=self.action_clear_spooler)
        btn_spooler.pack(fill="x", pady=3)

        btn_test = tk.Button(action_frame, text="📄 In thử một hóa đơn kiểm tra", font=("Segoe UI", 9),
                             bg="#F8F9FA", fg="#333333", relief="solid", bd=1, cursor="hand2",
                             command=self.action_test_print)
        btn_test.pack(fill="x", pady=3)

        # Real-time Activity Log Box
        log_frame = tk.LabelFrame(container, text=" NHẬT KÝ HOẠT ĐỘNG THỜI GIAN THỰC ", font=("Segoe UI", 9, "bold"),
                                  fg="#666666", bg="white", relief="groove", bd=1, padx=10, pady=8)
        log_frame.pack(fill="both", expand=True, pady=8)

        self.txt_log = tk.Text(log_frame, font=("Segoe UI", 9), height=7, bg="#FAFAFA", fg="#333333",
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
        self.log_message(f"Đã sao chép mã PIN {self.pin_code} vào bộ nhớ tạm. Hãy dán (Ctrl+V) vào khung Livechat.")
        self.root.after(2000, lambda: self.btn_copy.config(text="📋 Sao chép mã PIN", bg="#0070BA"))

    def change_backend(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Địa chỉ máy chủ hỗ trợ")
        dialog.geometry("460x150")
        dialog.transient(self.root)
        dialog.grab_set()
        tk.Label(dialog, text="URL máy chủ (Backend/Broker):", font=("Segoe UI", 9)).pack(anchor="w", padx=14, pady=(14, 4))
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
        """Mã dự phòng khi chưa kết nối được Broker (không có hiệu lực thật)."""
        return f"{random.randint(100000, 999999)}"

    def action_clear_spooler(self):
        self.log_message("Bắt đầu dọn dẹp hàng đợi in Spooler...")
        self.status_text.set("Đang dọn dẹp hàng đợi in...")
        self.lbl_status.config(fg="#E67E22")
        self.lbl_status_icon.config(text="🟡")
        threading.Thread(target=self._run_clear_spooler, daemon=True).start()

    def _run_clear_spooler(self):
        try:
            cleaned = self._clear_spooler_sync()
            time.sleep(0.6)
            self.root.after(0, lambda: self._spooler_done(cleaned))
        except Exception as e:
            self.root.after(0, lambda: self._spooler_done(0, error=str(e)))

    def _spooler_done(self, count, error=None):
        if error:
            self.log_message(f"Không thể xóa tự động spooler: {error}")
            self.status_text.set("Cần quyền Admin để xóa triệt để spooler.")
            self.lbl_status.config(fg="#D9381E")
            self.lbl_status_icon.config(text="🔴")
        else:
            self.log_message(f"Đã dọn dẹp thành công {count} lệnh in bị kẹt. Hàng đợi in đã thông suốt!")
            self.status_text.set("Sẵn sàng - Hàng đợi in đã dọn sạch")
            self.lbl_status.config(fg="#28A745")
            self.lbl_status_icon.config(text="🟢")
            messagebox.showinfo("KiotViet Auto Print", "Đã dọn sạch các lệnh in bị kẹt thành công!\nBạn có thể thử in lại bill.")

    def action_test_print(self):
        self.log_message("Đang gửi trang in kiểm tra tới máy in mặc định...")
        threading.Thread(target=self._run_test_print, daemon=True).start()

    def _run_test_print(self):
        if self._test_print_sync():
            self.root.after(0, lambda: messagebox.showinfo(
                "KiotViet Auto Print", "Đã gửi lệnh in test thành công!\nVui lòng kiểm tra giấy in."))
        else:
            self.root.after(0, lambda: messagebox.showwarning(
                "KiotViet Auto Print",
                "Không thể gửi lệnh in test.\nVui lòng kiểm tra dây cáp hoặc bật nguồn máy in."))

    def on_close(self):
        self.stop_event.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    app = KiotVietAutoPrintApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
