"""Cash Drawer (Két thu ngân) diagnostic and kick integration module.

Két đựng tiền thu ngân kết nối qua cổng RJ11/RJ12 phía sau máy in hóa đơn.
Xung điện mở két sử dụng mã lệnh tiêu chuẩn ESC/POS: ESC p m t1 t2 (\x1b\x70\x00\x19\xfa).
"""

DRAWER_KICK_ESC_POS_PIN2 = b"\x1b\x70\x00\x19\xfa"
DRAWER_KICK_ESC_POS_PIN5 = b"\x1b\x70\x01\x19\xfa"

DRAWER_TROUBLESHOOTING_GUIDE = {
    "CABLE_RJ11_CHECK": "Kiểm tra đầu cáp RJ11 (giắc cắm giống dây điện thoại) đã cắm chặt vào cổng 'DK' (Drawer Kick) ở mặt sau máy in hóa đơn, không cắm nhầm sang cổng mạng LAN.",
    "KEY_LOCK_CHECK": "Kiểm tra ổ khóa két thu ngân: Ổ khóa phải ở vị trí THẲNG ĐỨNG (mở khóa điện tử). Nếu chìa khóa đang vặn ngang (khóa cơ) thì két sẽ không thể tự bật ra.",
    "PRINTER_POWER_CHECK": "Máy in hóa đơn phải đang BẬT NGUỒN và sáng đèn xanh thì mới cung cấp đủ điện áp 12V/24V để kích mở cuộn hút solenoid của két.",
    "DRAWER_JAM_CHECK": "Kiểm tra xem các ngăn kẹp tiền có bị kẹt tiền xu, hóa đơn dày hoặc lò xo đẩy bị vướng dị vật hay không."
}


def create_drawer_kick_command(pin=2, on_time_ms=50, off_time_ms=500):
    """Generate standard ESC/POS drawer kick byte sequence."""
    m = 0 if pin == 2 else 1
    t1 = max(1, min(255, int(on_time_ms / 2)))
    t2 = max(1, min(255, int(off_time_ms / 2)))
    return bytes([0x1B, 0x70, m, t1, t2])


def diagnose_cash_drawer(printer_ready=True, spooler_running=True, key_unlocked=True):
    """Diagnose cash drawer connectivity and potential failure causes."""
    issues = []
    advice = []

    if not printer_ready:
        issues.append("PRINTER_OFFLINE")
        advice.append(DRAWER_TROUBLESHOOTING_GUIDE["PRINTER_POWER_CHECK"])

    if not spooler_running:
        issues.append("SPOOLER_STOPPED")
        advice.append("Dịch vụ Print Spooler của Windows đang dừng, cần khởi động lại dịch vụ.")

    if not key_unlocked:
        issues.append("DRAWER_LOCKED_MANUALLY")
        advice.append(DRAWER_TROUBLESHOOTING_GUIDE["KEY_LOCK_CHECK"])

    is_healthy = len(issues) == 0
    return {
        "drawer_status": "READY" if is_healthy else "NEEDS_ATTENTION",
        "can_kick": is_healthy,
        "issues": issues,
        "troubleshooting_advice": advice or [DRAWER_TROUBLESHOOTING_GUIDE["CABLE_RJ11_CHECK"]]
    }
