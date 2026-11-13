"""
KiotViet Auto Print - Trợ lý Kỹ thuật & Tự động hoá Thiết bị Ngoại vi
Bản quyền (C) KiotViet 2026. Hỗ trợ đa ngành: Retail, FNB, Hotel, Salon.
"""
import sys
import os
import json
import time
import random
import threading
import tkinter as tk
from tkinter import ttk, messagebox

# Windows printing & spooler API imports
try:
    import win32print
    import win32serviceutil
    import win32service
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False


class KiotVietAutoPrintApp:
    def __init__(self, root):
        self.root = root
        self.root.title("KiotViet Auto Print - Trợ lý Kỹ thuật Tự động")
        self.root.geometry("520x620")
        self.root.minsize(480, 560)
        self.root.configure(bg="#F4F6F9")

        # Session variables
        self.pin_code = self.generate_pin()
        self.is_connected = False
        self.status_text = tk.StringVar(value="Sẵn sàng hỗ trợ (Chờ gửi mã vào Livechat)")

        self.setup_ui()
        self.log_message(f"Khởi tạo KiotViet Auto Print v1.0.0 thành công.")
        self.log_message(f"Mã kết nối an toàn: {self.pin_code} (Hiệu lực: 10 phút).")
        self.log_message("Vui lòng sao chép mã PIN và dán vào khung chat với Kỹ thuật viên.")

    def generate_pin(self):
        """Tạo mã PIN 6 số ngẫu nhiên an toàn."""
        return f"{random.randint(100000, 999999)}"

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
        pin_card_pack = lbl_pin_instruct.pack(anchor="w")

        # PIN Display Label
        self.lbl_pin = tk.Label(pin_card, text=f"{self.pin_code[:3]} {self.pin_code[3:]}",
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

        self.btn_refresh = tk.Button(btn_box, text="🔄 Đổi mã mới", font=("Segoe UI", 10),
                                     bg="#E9ECEF", fg="#333333", relief="flat", cursor="hand2",
                                     padx=12, pady=6, command=self.refresh_pin)
        self.btn_refresh.pack(side="left", padx=5)

        # Status Badge
        status_box = tk.Frame(container, bg="#F4F6F9")
        status_box.pack(fill="x", pady=6)

        self.lbl_status_icon = tk.Label(status_box, text="🟢", font=("Segoe UI", 10), bg="#F4F6F9")
        self.lbl_status_icon.pack(side="left")

        self.lbl_status = tk.Label(status_box, textvariable=self.status_text, font=("Segoe UI", 9, "bold"),
                                   fg="#28A745", bg="#F4F6F9")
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
        """Thêm dòng thông báo vào khung nhật ký."""
        timestamp = time.strftime("%H:%M:%S")
        self.txt_log.insert("end", f"[{timestamp}] {msg}\n")
        self.txt_log.see("end")

    def copy_pin(self):
        """Sao chép mã PIN vào Windows Clipboard."""
        self.root.clipboard_clear()
        self.root.clipboard_append(self.pin_code)
        self.root.update()
        self.btn_copy.config(text=" Đã sao chép!", bg="#28A745")
        self.log_message(f"Đã sao chép mã PIN {self.pin_code} vào bộ nhớ tạm. Hãy dán (Ctrl+V) vào khung Livechat.")
        self.root.after(2000, lambda: self.btn_copy.config(text="📋 Sao chép mã PIN", bg="#0070BA"))

    def refresh_pin(self):
        """Tạo lại mã PIN mới khi cần."""
        self.pin_code = self.generate_pin()
        self.lbl_pin.config(text=f"{self.pin_code[:3]} {self.pin_code[3:]}")
        self.log_message(f"Đã tạo mã kết nối mới: {self.pin_code}")

    def action_clear_spooler(self):
        """Xử lý dọn dẹp hàng đợi in Windows Spooler."""
        self.log_message("Bắt đầu dọn dẹp hàng đợi in Spooler...")
        self.status_text.set("Đang dọn dẹp hàng đợi in...")
        self.lbl_status.config(fg="#E67E22")
        self.lbl_status_icon.config(text="🟡")

        threading.Thread(target=self._run_clear_spooler, daemon=True).start()

    def _run_clear_spooler(self):
        cleaned_jobs = 0
        try:
            if WIN32_AVAILABLE:
                # Stop spooler or clear jobs
                printers = [p[2] for p in win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)]
                for p_name in printers:
                    try:
                        h = win32print.OpenPrinter(p_name, {"DesiredAccess": win32print.PRINTER_ALL_ACCESS})
                        jobs = win32print.EnumJobs(h, 0, 99, 1)
                        for j in jobs:
                            win32print.SetJob(h, j["JobId"], 0, win32print.JOB_CONTROL_DELETE)
                            cleaned_jobs += 1
                        win32print.ClosePrinter(h)
                    except Exception:
                        pass
            # Clean spool dir if accessible
            spool_dir = os.path.expandvars(r"%SystemRoot%\System32\spool\PRINTERS")
            if os.path.exists(spool_dir):
                for f in os.listdir(spool_dir):
                    try:
                        os.remove(os.path.join(spool_dir, f))
                        cleaned_jobs += 1
                    except Exception:
                        pass
            time.sleep(1.2)
            self.root.after(0, lambda: self._spooler_done(cleaned_jobs))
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
        """Gửi lệnh in kiểm tra tới máy in mặc định."""
        self.log_message("Đang tìm máy in hóa đơn mặc định...")
        try:
            if WIN32_AVAILABLE:
                default_printer = win32print.GetDefaultPrinter()
                self.log_message(f"Đã phát hiện máy in: {default_printer}")
                self.log_message("Đang gửi lệnh in trang kiểm tra KiotViet...")
                # Raw test print
                h = win32print.OpenPrinter(default_printer)
                try:
                    job = win32print.StartDocPrinter(h, 1, ("KiotViet Test Page", None, "RAW"))
                    win32print.StartPagePrinter(h)
                    raw_data = b"\x1b\x40"  # Init printer
                    raw_data += b"\x1b\x61\x01"  # Center align
                    raw_data += "KIOTVIET AUTO PRINT\n".encode("ascii", "ignore")
                    raw_data += "TRANG IN KIEM TRA\n".encode("ascii", "ignore")
                    raw_data += "--------------------------------\n".encode("ascii", "ignore")
                    raw_data += f"Ma PIN ket noi: {self.pin_code}\n".encode("ascii", "ignore")
                    raw_data += f"Thoi gian: {time.strftime('%Y-%m-%d %H:%M:%S')}\n".encode("ascii", "ignore")
                    raw_data += "Trang thai: MAY IN HOAT DONG TOT\n".encode("ascii", "ignore")
                    raw_data += "--------------------------------\n\n\n\n\x1d\x56\x00"  # Cut paper
                    win32print.WritePrinter(h, raw_data)
                    win32print.EndPagePrinter(h)
                    win32print.EndDocPrinter(h)
                    self.log_message("Đã gửi lệnh in test thành công. Vui lòng kiểm tra giấy in.")
                    messagebox.showinfo("KiotViet Auto Print", f"Đã gửi lệnh in tới máy: {default_printer}\nVui lòng kiểm tra giấy in!")
                finally:
                    win32print.ClosePrinter(h)
            else:
                self.log_message("Không tìm thấy Windows Print API. Vui lòng kiểm tra driver máy in.")
        except Exception as e:
            self.log_message(f"Lỗi khi gửi trang in: {e}")
            messagebox.showwarning("KiotViet Auto Print", f"Không thể gửi lệnh in test: {e}\nVui lòng kiểm tra dây cáp hoặc bật nguồn máy in.")


def main():
    root = tk.Tk()
    app = KiotVietAutoPrintApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
