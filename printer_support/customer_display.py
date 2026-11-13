"""Customer Display (Màn hình phụ khách hàng - VFD Pole Display & LCD QR Screen) module for KiotViet.

Hỗ trợ 2 phân loại chính của màn hình hiển thị khách hàng:
1. VFD Pole Display (Màn hình hiển thị 2 dòng x 20 ký tự xanh qua cổng Virtual COM/RS232).
2. LCD Extended Display (Màn hình phụ hiển thị giỏ hàng và Mã QR thanh toán VietQR động).
"""

import re
import unicodedata

VFD_COMMANDS = {
    "EPSON": {
        "INIT": b"\x1b\x40",
        "CLEAR": b"\x0c",
        "LINE1": b"\x1b\x51\x41",
        "LINE2": b"\x1b\x51\x42",
        "BRIGHTNESS": b"\x1b\x2a\x04",
    },
    "DSP800": {
        "INIT": b"\x1b\x40",
        "CLEAR": b"\x04\x01\x43\x31\x58\x17",
        "LINE1": b"\x04\x01\x50\x31\x58",
        "LINE2": b"\x04\x01\x50\x32\x58",
    }
}

COMMON_SERIAL_CHIPS = {
    "PL2303": "Prolific USB-to-Serial Comm Port (Cần driver PL2303 phiên bản phù hợp Windows 10/11)",
    "CH340": "WCH CH340 / CH341 USB to Serial (Phổ biến trên màn hình VFD giá rẻ)",
    "FTDI": "FTDI USB Serial Port (Tính tương thích cao, tự nhận driver trên Windows Update)",
    "CP210X": "Silicon Labs CP210x USB to UART Bridge"
}


def strip_vietnamese_accents(text):
    """Remove Vietnamese diacritics to ensure clean ASCII display on 2-line VFD screens."""
    if not text:
        return ""
    text = unicodedata.normalize("NFD", str(text))
    text = "".join(char for char in text if unicodedata.category(char) != "Mn")
    text = text.replace("đ", "d").replace("Đ", "D")
    return text


def format_vfd_text(line1="", line2="", width=20, remove_accents=True):
    """Format and pad text strictly to fit 2-line x 20-character VFD displays."""
    if remove_accents:
        line1 = strip_vietnamese_accents(line1)
        line2 = strip_vietnamese_accents(line2)

    line1 = line1[:width].ljust(width)
    line2 = line2[:width].ljust(width)
    return line1, line2


def build_vfd_display_payload(line1="", line2="", protocol="EPSON"):
    """Generate raw binary command sequence to display text on a 2-line VFD."""
    proto = VFD_COMMANDS.get(protocol.upper(), VFD_COMMANDS["EPSON"])
    l1, l2 = format_vfd_text(line1, line2, width=20, remove_accents=True)

    payload = bytearray()
    payload.extend(proto["INIT"])
    payload.extend(proto["CLEAR"])
    payload.extend(proto["LINE1"])
    payload.extend(l1.encode("ascii", errors="replace"))
    payload.extend(proto["LINE2"])
    payload.extend(l2.encode("ascii", errors="replace"))
    return bytes(payload)


def diagnose_vfd_display(com_port=None, available_ports=None, baud_rate=9600,
                         driver_status="OK", text_has_accents=False):
    """Diagnose VFD Pole Display connectivity and configuration issues."""
    issues = []
    actions = []

    # 1. Driver and Port Check
    if not com_port:
        issues.append("COM_PORT_NOT_CONFIGURED")
        actions.append("Chưa chỉ định cổng COM trong thiết lập KiotViet. Vui lòng mở Device Manager (Mục Ports COM & LPT) để kiểm tra cổng kết nối của màn hình.")
    elif available_ports is not None and com_port not in available_ports:
        issues.append("COM_PORT_MISMATCH")
        actions.append(f"Cổng {com_port} không tồn tại trên máy tính (Các cổng hiện có: {available_ports or 'Không có'}). Khách hàng cần cập nhật lại cổng COM trong phần Cài đặt thiết bị KiotViet.")

    if driver_status != "OK":
        issues.append("SERIAL_DRIVER_ERROR")
        actions.append("Driver USB-to-Serial báo lỗi hoặc có chấm than vàng (Code 10 / Code 28). Cần cài đặt lại driver chip chuyển đổi (Prolific PL2303 hoặc CH340).")

    # 2. Baud Rate Check
    if baud_rate not in (9600, 19200, 2400):
        issues.append("INVALID_BAUD_RATE")
        actions.append(f"Tốc độ Baud rate '{baud_rate}' không phải chuẩn phổ biến của VFD. Vui lòng đặt về 9600 bps (mặc định) hoặc 19200 bps.")

    # 3. Vietnamese Diacritics Warning
    if text_has_accents:
        issues.append("UNSUPPORTED_VIETNAMESE_ACCENTS")
        actions.append("Màn hình VFD 2 dòng chỉ hỗ trợ bảng mã ASCII tiêu chuẩn. Khi KiotViet gửi chữ tiếng Việt có dấu, màn hình sẽ hiển thị ký tự rác (như ?, #, ~). Cần bật tính năng chuyển đổi tiếng Việt không dấu trước khi gửi sang VFD.")

    is_healthy = len(issues) == 0
    return {
        "status": "READY" if is_healthy else "NEEDS_ATTENTION",
        "display_type": "VFD_POLE_2X20",
        "issues": issues,
        "resolution_steps": actions or ["Màn hình VFD 2 dòng sẵn sàng hiển thị."]
    }


def diagnose_lcd_qr_display(monitor_count=1, is_extended_mode=False, kiotviet_qr_enabled=False):
    """Diagnose secondary LCD Customer Display (Màn hình phụ hiển thị mã VietQR)."""
    issues = []
    actions = []

    if monitor_count < 2:
        issues.append("SECONDARY_MONITOR_NOT_DETECTED")
        actions.append("Máy tính chưa nhận diện màn hình phụ thứ 2. Kiểm tra cáp HDMI / VGA / Type-C nối từ máy tính POS sang màn hình phụ của khách.")
    elif not is_extended_mode:
        issues.append("DISPLAY_MODE_NOT_EXTENDED")
        actions.append("Chế độ hiển thị màn hình đang ở 'Duplicate' (Nhân bản) thay vì 'Extend' (Mở rộng). Bấm tổ hợp phím Windows + P trên bàn phím -> Chọn chế độ 'Extend' để màn hình phụ chạy độc lập với màn hình thu ngân.")

    if not kiotviet_qr_enabled:
        issues.append("KIOTVIET_QR_FEATURE_DISABLED")
        actions.append("Chưa bật tính năng 'Màn hình phụ hiển thị giỏ hàng & Mã QR VietQR' trong Thiết lập cửa hàng trên KiotViet.")

    is_healthy = len(issues) == 0
    return {
        "status": "READY" if is_healthy else "NEEDS_ATTENTION",
        "display_type": "LCD_SECONDARY_VIETQR",
        "issues": issues,
        "resolution_steps": actions or ["Màn hình phụ LCD sẵn sàng hiển thị hóa đơn và mã VietQR thanh toán."]
    }
