"""Barcode Scanner (Máy quét mã vạch) diagnostics and configuration catalog for KiotViet.

Hỗ trợ các dòng máy quét 1D và 2D phổ biến nhất của KiotViet:
Honeywell (Orbit 7120, Voyager 1450g, 1470g, Youjie YJ5900)
Zebra (Symbol LS2208, DS2208)
Datalogic (QuickScan Lite QW2100)
KPOS (XL-6800, XL-9610)
"""

SUPPORTED_SCANNERS = {
    "HONEYWELL_7120": {
        "name": "Honeywell Orbit 7120 / MK7120",
        "type": "1D_LASER_OMNIDIRECTIONAL",
        "form_factor": "DESKTOP",
        "can_scan_qr": False,
        "can_scan_screen": False,
        "default_mode": "USB_HID_KEYBOARD",
        "reset_guide": "Quét mã 'Recall Defaults' trong tài liệu hướng dẫn Orbit 7120",
        "enter_suffix_guide": "Quét mã 'Enter Suffix (CR)' để tự động nhảy dòng sau khi quét"
    },
    "HONEYWELL_1450G": {
        "name": "Honeywell Voyager 1450g / 1470g",
        "type": "2D_AREA_IMAGER",
        "form_factor": "HANDHELD",
        "can_scan_qr": True,
        "can_scan_screen": True,
        "default_mode": "USB_HID_KEYBOARD",
        "reset_guide": "Quét mã 'DEFALT' (Standard Product Default Settings)",
        "enter_suffix_guide": "Quét mã 'Add CR Suffix' trong phần Suffix Selection"
    },
    "YOUJIE_YJ5900": {
        "name": "Youjie YJ5900",
        "type": "1D_LASER_OMNIDIRECTIONAL",
        "form_factor": "DESKTOP",
        "can_scan_qr": False,
        "can_scan_screen": False,
        "default_mode": "USB_HID_KEYBOARD",
        "reset_guide": "Quét mã vạch 'Recall Defaults'",
        "enter_suffix_guide": "Quét mã vạch 'Enter' trong bảng Programming Chart"
    },
    "ZEBRA_LS2208": {
        "name": "Zebra Symbol LS2208",
        "type": "1D_LASER_SINGLE_LINE",
        "form_factor": "HANDHELD",
        "can_scan_qr": False,
        "can_scan_screen": False,
        "default_mode": "USB_HID_KEYBOARD",
        "reset_guide": "Quét mã 'SET DEFAULTS'",
        "enter_suffix_guide": "Quét liên tiếp 3 mã: 1. Scan Options -> 2. <DATA><SUFFIX> -> 3. Enter"
    },
    "ZEBRA_DS2208": {
        "name": "Zebra DS2208 2D",
        "type": "2D_ARRAY_IMAGER",
        "form_factor": "HANDHELD",
        "can_scan_qr": True,
        "can_scan_screen": True,
        "default_mode": "USB_HID_KEYBOARD",
        "reset_guide": "Quét mã 'Restore Defaults'",
        "enter_suffix_guide": "Quét mã 'Scan Options' -> '<DATA><SUFFIX>' -> 'Enter'"
    },
    "DATALOGIC_QW2100": {
        "name": "Datalogic QuickScan Lite QW2100",
        "type": "1D_LINEAR_IMAGER",
        "form_factor": "HANDHELD",
        "can_scan_qr": False,
        "can_scan_screen": True,
        "default_mode": "USB_HID_KEYBOARD",
        "reset_guide": "Quét mã 'Restore European / USA Factory Default'",
        "enter_suffix_guide": "Quét mã 'Set Global Suffix' -> 'CR (0D)'"
    },
    "KPOS_XL6800": {
        "name": "KPOS XL-6800 / XL-9610",
        "type": "2D_CMOS_IMAGER",
        "form_factor": "DESKTOP_OR_HANDHELD",
        "can_scan_qr": True,
        "can_scan_screen": True,
        "default_mode": "USB_HID_KEYBOARD",
        "reset_guide": "Quét mã 'Reset Factory Defaults'",
        "enter_suffix_guide": "Quét mã 'Apply Enter (CR) Suffix'"
    }
}

VIETNAMESE_IME_PROCESSES = {
    "UniKeyNT.exe": "UniKey",
    "unikey.exe": "UniKey",
    "EVKey.exe": "EVKey",
    "EVKey64.exe": "EVKey",
    "OpenKey.exe": "OpenKey",
    "GoTiengViet.exe": "Gõ Tiếng Việt"
}


def check_vietnamese_ime_conflict(running_processes):
    """Check if any Vietnamese IME is running that could corrupt scanned barcode digits."""
    detected = []
    proc_set = {p.strip().lower() for p in running_processes}
    for proc_name, display_name in VIETNAMESE_IME_PROCESSES.items():
        if proc_name.lower() in proc_set:
            detected.append(display_name)
    return {
        "has_conflict": len(detected) > 0,
        "detected_imes": list(set(detected)),
        "advice": (
            "Phát hiện bộ gõ tiếng Việt ({}) đang chạy. "
            "Khi quét mã vạch, các ký tự số hoặc chữ liền nhau (như 'dd', 'aa', '893...') "
            "dễ bị bộ gõ tự động thêm dấu hoặc biến dạng làm KiotViet không nhận diện được mặt hàng. "
            "Cách khắc phục: Tạm thời chuyển bộ gõ sang chế độ tiếng Anh (chữ E) hoặc bật tùy chọn 'Bật kiểm tra chính tả' trong Unikey."
        ).format(", ".join(set(detected))) if detected else None
    }


def diagnose_barcode_scanner(model_code=None, is_usb_connected=True,
                             target_is_qr_or_screen=False,
                             needs_manual_enter=False,
                             running_processes=None):
    """Diagnose common barcode scanner issues and provide resolution steps."""
    model_code = (model_code or "").upper().strip()
    profile = SUPPORTED_SCANNERS.get(model_code)
    issues = []
    actions = []

    # 1. Physical / USB Connection Check
    if not is_usb_connected:
        issues.append("SCANNER_DISCONNECTED")
        actions.append("Kiểm tra cáp USB của máy quét đã cắm chặt vào cổng USB máy tính. Thử chuyển sang cổng USB phía sau thùng máy (cổng onboard) để điện áp ổn định hơn.")

    # 2. 1D Scanner attempting to read 2D QR Code or Phone Screen
    if target_is_qr_or_screen and profile:
        if not profile.get("can_scan_qr") or not profile.get("can_scan_screen"):
            issues.append("SCANNER_CAPABILITY_LIMITATION")
            actions.append(
                f"Thiết bị '{profile['name']}' là máy quét công nghệ 1D Laser/Linear. "
                "Đặc tính quang học không thể quét được mã vuông 2D (mã QR, mã Căn cước công dân) "
                "hoặc mã hiển thị trên màn hình điện thoại do phản xạ ánh sáng. "
                "Giải pháp: Cần sử dụng máy quét công nghệ 2D Imager (như Zebra DS2208, Honeywell 1450g/1470g hoặc KPOS 2D)."
            )

    # 3. Missing Enter (CR) Suffix
    if needs_manual_enter:
        issues.append("MISSING_ENTER_SUFFIX")
        suffix_advice = profile.get("enter_suffix_guide") if profile else "Quét mã 'Add CR Suffix' (Enter) trong sách hướng dẫn kèm theo của máy quét."
        actions.append(f"Mã vạch hiện lên ô tìm kiếm nhưng không tự nhảy vào đơn: Cần cài đặt hậu tố Enter (CR Suffix). {suffix_advice}")

    # 4. Vietnamese IME Interference
    if running_processes:
        ime_check = check_vietnamese_ime_conflict(running_processes)
        if ime_check["has_conflict"]:
            issues.append("VIETNAMESE_IME_INTERFERENCE")
            actions.append(ime_check["advice"])

    is_healthy = len(issues) == 0
    return {
        "status": "HEALTHY" if is_healthy else "NEEDS_RESOLUTION",
        "model_identified": profile["name"] if profile else "GENERIC_USB_SCANNER",
        "issues": issues,
        "resolution_steps": actions or ["Máy quét hoạt động tốt ở chế độ mô phỏng bàn phím USB (HID Keyboard)."]
    }
