"""Soundbox KV66 (Loa thông báo thanh toán QR động KiotViet KV66) diagnostic and configuration module.

Đặc tính thiết bị KV66:
- Tích hợp màn hình 3.5 inch hiển thị mã QR động theo từng hóa đơn bán hàng.
- Loa 3W phát giọng nói tiếng Việt tức thì khi nhận tiền: 'Đã nhận [số tiền] đồng'.
- Pin 2.600mAh, sạc Type-C, kết nối không dây qua Wi-Fi cục bộ tại cửa hàng.
- Nút 'Repeat' (mũi tên quay tròn) ở mặt sau: Bấm để nghe lại giao dịch gần nhất, nhấn giữ để cấu hình Wi-Fi.
- Yêu cầu môi trường: Trình duyệt Google Chrome trên máy tính PC/Laptop cùng mạng Wi-Fi với loa.
"""

import ipaddress
import re

KV66_SPECS = {
    "model": "KIOTVIET_KV66",
    "name": "Loa thông báo thanh toán QR động KV66",
    "display": "3.5 inch LCD Dynamic QR",
    "speaker_power": "3W",
    "connectivity": "Wi-Fi 2.4GHz",
    "battery": "2600mAh Li-Polymer",
    "charging_port": "USB Type-C",
    "recommended_browser": "Google Chrome",
    "hotkey": "Repeat button (Mũi tên tròn mặt sau)"
}


def check_same_local_network(pc_ip_str, device_ip_str, netmask="255.255.255.0"):
    """Verify if cashier PC and Soundbox KV66 are on the exact same Wi-Fi subnet."""
    try:
        net1 = ipaddress.IPv4Network(f"{pc_ip_str}/{netmask}", strict=False)
        ip2 = ipaddress.IPv4Address(device_ip_str)
        return ip2 in net1
    except (ValueError, TypeError):
        return False


def validate_kv66_serial(serial):
    """Validate format of KV66 device serial printed on the bottom label."""
    if not serial or not isinstance(serial, str):
        return False
    clean = serial.strip().upper()
    return bool(re.fullmatch(r"KV66[A-Z0-9]{6,16}", clean) or len(clean) >= 8)


def diagnose_soundbox_kv66(pc_ip=None, kv66_ip=None,
                           serial_number=None,
                           browser_name="Google Chrome",
                           local_network_allowed=True,
                           bank_qr_linked=True):
    """Diagnose KV66 soundbox connectivity, pairing, and audio announcement issues."""
    issues = []
    actions = []

    # 1. Browser Compatibility Check
    browser_clean = (browser_name or "").strip().lower()
    if "chrome" not in browser_clean:
        issues.append("UNSUPPORTED_BROWSER")
        actions.append(
            f"Trình duyệt hiện tại ('{browser_name}') có thể chặn quyền truy cập thiết bị mạng cục bộ. "
            "Khuyến nghị: Mở phần mềm KiotViet trên trình duyệt Google Chrome để đảm bảo khả năng kết nối Wi-Fi với loa KV66."
        )

    # 2. Chrome Local Network Access Permission
    if not local_network_allowed:
        issues.append("LOCAL_NETWORK_PERMISSION_BLOCKED")
        actions.append(
            "Trình duyệt Chrome chưa được cấp quyền truy cập mạng nội bộ ('Access other devices on your local network'). "
            "Khắc phục: Bấm vào biểu tượng ổ khóa bên trái thanh địa chỉ trình duyệt Chrome -> "
            "Chọn 'Cài đặt trang web' (Site settings) -> Cho phép quyền truy cập thiết bị mạng cục bộ."
        )

    # 3. Wi-Fi Subnet & IP Reachability Check
    if not kv66_ip:
        issues.append("KV66_IP_MISSING")
        actions.append("Chưa nhập địa chỉ IP hiển thị trên màn hình LCD của loa KV66 vào phần mềm KiotViet.")
    elif pc_ip and not check_same_local_network(pc_ip, kv66_ip):
        issues.append("WIFI_SUBNET_MISMATCH")
        actions.append(
            f"Máy tính thu ngân ({pc_ip}) và Loa KV66 ({kv66_ip}) đang bắt 2 mạng Wi-Fi khác nhau! "
            "Khắc phục: Nhấn giữ nút Repeat (mũi tên quay tròn ở mặt sau loa KV66) để cấu hình lại Wi-Fi "
            "cho loa bắt đúng tên mạng Wi-Fi mà máy tính đang sử dụng."
        )

    # 4. Bank Account Integration Check
    if not bank_qr_linked:
        issues.append("BANK_INTEGRATION_NOT_CONFIGURED")
        actions.append(
            "Tài khoản ngân hàng của cửa hàng chưa được liên kết dịch vụ thông báo thanh toán tự động trên KiotViet. "
            "Loa chỉ phát âm thanh 'Ting Ting' khi giao dịch thanh toán thành công được ngân hàng gửi webhook xác nhận về hệ thống."
        )

    # 5. Serial number check (if provided)
    if serial_number and not validate_kv66_serial(serial_number):
        issues.append("INVALID_SERIAL_FORMAT")
        actions.append("Số Serial của loa không hợp lệ. Vui lòng kiểm tra lại tem in ở mặt dưới đáy thiết bị.")

    is_healthy = len(issues) == 0
    return {
        "status": "READY" if is_healthy else "NEEDS_ATTENTION",
        "device_model": "KIOTVIET_KV66",
        "issues": issues,
        "resolution_steps": actions or [
            "Loa KV66 sẵn sàng hoạt động. Mã QR động sẽ hiển thị trên màn hình LCD 3.5 inch và loa sẽ đọc số tiền ngay khi khách chuyển khoản."
        ],
        "quick_tip": "Bấm nút 'Repeat' (mũi tên tròn mặt sau) nếu cần nghe lại số tiền của giao dịch gần nhất."
    }
