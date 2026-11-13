"""Time Attendance (Máy chấm công) diagnostic and connectivity module for KiotViet.

Hỗ trợ các dòng máy chấm công vân tay, thẻ từ và khuôn mặt phổ biến:
- Ronald Jack (X628Plus, DG600, X628-C, K14 Pro, RJ550)
- ZKTeco (K40, K20, MB20, IN01)
- Wise Eye, KPOS

Cơ chế hoạt động của KiotViet:
1. Ứng dụng trung gian 'KiotViet_Ketnoi.exe' (KiotViet Chấm công vân tay) chạy nền trên Windows.
2. Giao tiếp với máy chấm công qua mạng LAN giao thức ZKTeco cổng TCP 4370 (hoặc USB Client).
3. Đẩy dữ liệu check-in/check-out đồng bộ lên KiotViet Cloud qua REST API.
"""

import socket
import ipaddress

DEFAULT_ZK_PORT = 4370

SUPPORTED_TIME_RECORDERS = {
    "RONALD_JACK_X628PLUS": {
        "name": "Ronald Jack X628-Plus",
        "methods": ["LAN_TCPIP", "USB_CLIENT"],
        "default_ip": "192.168.1.201",
        "default_port": 4370,
        "default_comm_key": 0,
        "capacity_fingerprints": 3000
    },
    "RONALD_JACK_DG600": {
        "name": "Ronald Jack DG-600",
        "methods": ["LAN_TCPIP", "USB_CLIENT"],
        "default_ip": "192.168.1.201",
        "default_port": 4370,
        "default_comm_key": 0,
        "capacity_fingerprints": 1000
    },
    "ZKTECO_K40": {
        "name": "ZKTeco K40",
        "methods": ["LAN_TCPIP"],
        "default_ip": "192.168.1.201",
        "default_port": 4370,
        "default_comm_key": 0,
        "capacity_fingerprints": 1000
    },
    "KPOS_ATTENDANCE": {
        "name": "KPOS Time Recorder Series",
        "methods": ["LAN_TCPIP", "USB_CLIENT"],
        "default_ip": "192.168.1.201",
        "default_port": 4370,
        "default_comm_key": 0,
        "capacity_fingerprints": 2000
    }
}


def check_same_subnet(ip1_str, ip2_str, netmask="255.255.255.0"):
    """Check if two IP addresses are in the same local subnet."""
    try:
        net1 = ipaddress.IPv4Network(f"{ip1_str}/{netmask}", strict=False)
        ip2 = ipaddress.IPv4Address(ip2_str)
        return ip2 in net1
    except (ValueError, TypeError):
        return False


def probe_time_attendance_tcp(device_ip, port=DEFAULT_ZK_PORT, timeout_sec=2.0):
    """Test TCP socket reachability to the time attendance device on port 4370."""
    try:
        with socket.create_connection((device_ip, port), timeout=timeout_sec):
            return {"reachable": True, "error": None}
    except Exception as e:
        return {"reachable": False, "error": str(e)}


def diagnose_time_attendance(device_ip=None, local_pc_ip=None,
                             port=DEFAULT_ZK_PORT,
                             is_app_running=True,
                             comm_key=0,
                             tcp_reachable=None):
    """Perform diagnostic analysis for KiotViet time attendance connectivity."""
    issues = []
    actions = []

    # 1. KiotViet Connector App Process Check
    if not is_app_running:
        issues.append("KIOTVIET_CONNECTOR_APP_STOPPED")
        actions.append(
            "Ứng dụng 'KiotViet Kết Nối' (KiotViet_Ketnoi.exe) chưa được khởi động trên máy tính. "
            "Dữ liệu quẹt vân tay không thể đồng bộ lên hệ thống nếu ứng dụng này bị tắt. "
            "Khắc phục: Mở ứng dụng 'KiotViet Chấm công' trên màn hình Desktop và đăng nhập tài khoản KiotViet."
        )

    # 2. IP configuration & Subnet check
    if not device_ip:
        issues.append("DEVICE_IP_MISSING")
        actions.append("Chưa cấu hình địa chỉ IP máy chấm công trong ứng dụng KiotViet Kết Nối.")
    elif local_pc_ip and not check_same_subnet(local_pc_ip, device_ip):
        issues.append("SUBNET_MISMATCH")
        actions.append(
            f"Máy tính ({local_pc_ip}) và máy chấm công ({device_ip}) đang khác lớp mạng LAN! "
            "Hai thiết bị không thể nhìn thấy nhau. "
            "Khắc phục: Vào menu máy chấm công (Mục Thiết lập mạng / Network / Ethernet), "
            "đổi địa chỉ IP máy chấm công cùng dải với mạng máy tính (ví dụ đổi thành cùng lớp với Router)."
        )

    # 3. Port & Reachability check
    if port != 4370:
        issues.append("NON_STANDARD_PORT")
        actions.append(f"Cổng liên kết hiện tại là {port}. Cổng kết nối chuẩn của các dòng Ronald Jack / ZKTeco là 4370.")

    if tcp_reachable is False:
        issues.append("DEVICE_UNREACHABLE_PORT_4370")
        actions.append(
            f"Không thể kết nối tới máy chấm công tại {device_ip}:{port}. "
            "Khắc phục: 1. Kiểm tra dây mạng LAN cắm vào máy chấm công (đèn xanh cổng mạng phải sáng). "
            "2. Kiểm tra tường lửa Windows Firewall có đang chặn cổng 4370 hay không. "
            "3. Kiểm tra xem máy chấm công có bị nhảy IP khác hay không."
        )

    # 4. Comm Key (Mật mã kết nối)
    if comm_key not in (0, "0", None, ""):
        actions.append(
            f"Lưu ý: Thiết bị đang sử dụng mật mã liên kết Comm Key = {comm_key}. "
            "Nếu máy chấm công bị đổi mật mã, ứng dụng sẽ bị từ chối quyền truy cập."
        )

    is_healthy = len(issues) == 0
    return {
        "status": "READY" if is_healthy else "NEEDS_ATTENTION",
        "protocol": "ZKTECO_TCP_4370",
        "issues": issues,
        "resolution_steps": actions or [
            "Kết nối máy chấm công hoàn toàn bình thường. Dữ liệu quẹt thẻ/vân tay sẽ tự động đồng bộ lên KiotViet."
        ]
    }
