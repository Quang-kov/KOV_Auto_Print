"""Multi-port hardware scanner for the KiotViet Auto Print client.

Runs on the customer PC (client app) and classifies everything found:
- USB PnP devices incl. driverless thermal/label printers (VID/PID table).
- Windows printer queues (thermal_receipt / label_barcode / office_a4 / virtual).
- LAN printers on port 9100 (short timeout, never blocks the UI).
- COM ports.

Pure-collection helpers are platform independent and fully unit tested; the
Windows enumeration calls are isolated behind small probe functions that the
tests stub out.
"""
import re

# ---------------------------------------------------------------------------
# Device knowledge base
# ---------------------------------------------------------------------------

# USB VID/PID -> (vendor, default display name, category)
# KiotViet KV804 and most budget thermal/label engines share the QinHeng
# Electronics (1FC9) VID; POS-80/58-class boards frequently use 0483/0416/04b8.
USB_DEVICE_TABLE = {
    ('1FC9', '2016'): ('KiotViet', 'KiotViet KV804', 'thermal_receipt'),
    ('0483', '5720'): ('Generic', 'Thermal POS Printer', 'thermal_receipt'),
    ('0416', '5011'): ('Century', 'POS-80 Thermal Printer', 'thermal_receipt'),
    ('0483', '5743'): ('Generic', 'POS-58 Thermal Printer', 'thermal_receipt'),
    ('04B8', '0202'): ('Epson', 'Epson TM Series', 'thermal_receipt'),
    ('04B8', '0E15'): ('Epson', 'Epson TM-T82', 'thermal_receipt'),
    ('154F', '6422'): ('Xprinter', 'Xprinter XP-Q200', 'thermal_receipt'),
    ('154F', '6512'): ('Xprinter', 'Xprinter XP-365B', 'label_barcode'),
    ('164B', '0101'): ('KPOS', 'KPOS ZY307', 'thermal_receipt'),
    ('164B', '0203'): ('KPOS', 'KPOS ZY606', 'thermal_receipt'),
    ('0DD4', '00A0'): ('Godex', 'Godex G500', 'label_barcode'),
    ('154F', '6511'): ('Xprinter', 'Xprinter XP-350B', 'label_barcode'),
    ('1203', '0270'): ('TSC', 'TSC TE200', 'label_barcode'),
    ('0471', '0055'): ('Gprinter', 'Gprinter GP-3120TU', 'label_barcode'),
    ('1504', '0006'): ('Bixolon', 'Bixolon SRP-350', 'thermal_receipt'),
    ('0FE6', '811E'): ('Rongta', 'Rongta RP80', 'thermal_receipt'),
    ('03F0', '3B17'): ('HP', 'HP USB Printer', 'office_a4'),
}

# USB HID barcode scanners (VID -> vendor name)
BARCODE_SCANNER_VENDORS = {
    '0C2E': 'Honeywell',
    '05E0': 'Zebra / Symbol',
    '05F9': 'Datalogic',
    '065A': 'Opticon',
    '1EAB': 'Newland',
    '1A86': 'KPOS / Syble',
    '2DD6': 'Syble / Antech',
}

# USB vendors we cannot name per-model but that are thermal/label engines.
THERMAL_VENDORS = {'1FC9', '0483', '0416', '154F', '164B', '04B8', '0DD4', '1203', '1504', '0FE6'}

OFFICE_BRANDS = ('brother', 'canon', 'hewlett-packard', 'hp ', 'epson', 'lexmark',
                 'ricoh', 'samsung', 'xerox', 'konica', 'kyocera', 'sharp')

VIRTUAL_QUEUES = ('microsoft print to pdf', 'microsoft xps document writer',
                  'fax', 'onenote', 'anydesk printer', 'adobe pdf',
                  'pdf24', 'dopdf', 'cutepdf', 'foxit pdf')

LABEL_HINTS = ('label', 'barcode', 'tem', '365b', '350b', 'g500', 'g530', 'godex',
               'tsc', 'te200', 'ttp-', 'gprinter', 'gp-3120', 'zp ', 'gk888')

THERMAL_HINTS = ('thermal', 'receipt', 'pos-', 'pos ', '80c', 'q200', 'zy307',
                 'zy606', 'kv804', 'k80', 'k58', 'tm-', 'xp-', '58mm', '80mm',
                 'bill', 'rongta', 'rp80', 'rp58', 'bixolon', 'srp-', 'zywell', 'n160')


def classify_queue(name, driver='', port=''):
    """Classify a Windows printer queue name into a device category."""
    text = ' '.join([name or '', driver or '']).lower()
    if any(v in text for v in VIRTUAL_QUEUES):
        return 'virtual'
    if any(b in text for b in OFFICE_BRANDS):
        # Office brands are A4 unless the queue is explicitly a label/receipt.
        if any(h in text for h in LABEL_HINTS):
            return 'label_barcode'
        if any(h in text for h in THERMAL_HINTS):
            return 'thermal_receipt'
        return 'office_a4'
    if any(h in text for h in LABEL_HINTS):
        return 'label_barcode'
    if any(h in text for h in THERMAL_HINTS):
        return 'thermal_receipt'
    if re.search(r'\b(zpl|epl|dpl)\b', text):
        return 'label_barcode'
    return 'unknown'


def build_device_id(kind, ident):
    """Stable device_id from kind + raw identifier (ASCII safe)."""
    clean = re.sub(r'[^a-z0-9]+', '_', str(ident).lower()).strip('_')
    return f"{kind}_{clean}"[:80]


def usb_device_id(vid, pid):
    return f"usb_vid{str(vid).lower()}_pid{str(pid).lower()}"


def status_text_for(device, spooler_ok=True):
    """Human Vietnamese status text; never a raw error or code path."""
    category = device.get('category')
    if device.get('kind') == 'usb':
        if device.get('driver_installed'):
            return 'Đã cắm USB, driver sẵn sàng'
        return 'Đã cắm USB, chưa cài driver'
    if category == 'virtual':
        return 'Máy in ảo (PDF/XPS) - không dùng cho hóa đơn'
    if category == 'office_a4':
        return 'Máy in văn phòng A4 - không phải máy in hóa đơn'
    if device.get('offline'):
        return 'Máy in đang offline - kiểm tra nguồn và dây kết nối'
    if not spooler_ok:
        return 'Hàng đợi in Windows đang lỗi - dùng nút Tự sửa lỗi 1 chạm'
    return 'Sẵn sàng'


def make_device(kind, ident, display_name, category, connection, port=None,
                driver_installed=False, recommended=False, offline=False,
                spooler_ok=True):
    device = {
        'device_id': build_device_id(kind, ident),
        'display_name': display_name,
        'category': category,
        'connection': connection,
        'port': port,
        'driver_installed': bool(driver_installed),
        'recommended': bool(recommended),
        'status_text': None,
    }
    device['status_text'] = status_text_for(device, spooler_ok)
    return device


def recommended_order(devices):
    """Preference: USB driverless/ready thermal > installed thermal > label >
    everything else. Office/virtual never win recommendation."""
    rank = {'thermal_receipt': 0, 'label_barcode': 1}
    def sort_key(device):
        category = device.get('category')
        if category not in rank:
            return (2, 0)
        base = rank[category]
        # A driverless USB thermal that matches the KV table is the classic
        # "plugged in, needs install" case - put it first.
        bonus = 0 if device.get('driver_installed') else -1
        return (base, bonus, 0 if device.get('connection') == 'USB' else 1)
    return sorted(
        [d for d in devices if d.get('category') in rank], key=sort_key)


def pick_recommended(devices):
    ordered = recommended_order(devices)
    return ordered[0]['device_id'] if ordered else None


def build_plan(device):
    """Action plan text the agent reads to the customer."""
    if device is None:
        return ('Không tìm thấy máy in hóa đơn/tem nào. Vui lòng kiểm tra nguồn '
                'máy in, cắm lại dây USB hoặc dây mạng, sau đó mở lại app.')
    category = device.get('category')
    connection = device.get('connection', 'USB')
    name = device.get('display_name', 'máy in')
    if not device.get('driver_installed'):
        return (f'Cài driver chuẩn cho {name} (kết nối {connection}), '
                'đặt làm máy in mặc định và in 1 trang hóa đơn thử.')
    port = device.get('port') or connection
    return (f'Kiểm tra cổng {port} của {name}, dọn hàng đợi in nếu kẹt, '
            'sửa khổ giấy và in 1 trang hóa đơn thử.')


# ---------------------------------------------------------------------------
# Windows probes (isolated for test stubbing)
# ---------------------------------------------------------------------------

def scan_usb_pnp():
    """Driverless + installed USB printers via PnP. Returns list[dict]."""
    devices = []
    try:
        import win32com.client  # noqa: F401
    except ImportError:
        pass
    try:
        import subprocess, json as _json
        script = (
            "Get-PnpDevice -PresentOnly -Class Printer,USB -ErrorAction SilentlyContinue | "
            "Where-Object { $_.InstanceId -match 'VID_[0-9A-F]{4}&PID_[0-9A-F]{4}' } | "
            "ForEach-Object { $_.InstanceId } | ConvertTo-Json")
        done = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
            capture_output=True, timeout=25)
        if done.returncode != 0:
            return devices
        raw = done.stdout.decode('utf-8', 'ignore').strip()
        if not raw:
            return devices
        instance_ids = _json.loads(raw)
        if isinstance(instance_ids, str):
            instance_ids = [instance_ids]
    except Exception:
        return devices
    for instance in instance_ids or []:
        match = re.search(r'VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})', instance or '')
        if not match:
            continue
        vid, pid = match.group(1).upper(), match.group(2).upper()
        known = USB_DEVICE_TABLE.get((vid, pid))
        if known:
            vendor, name, category = known
            driverless = '&MI_' not in instance and 'PRINTQUEUE' not in instance.upper()
            devices.append(make_device(
                'usbdev', usb_device_id(vid, pid), name, category, 'USB',
                port=None, driver_installed=not driverless))
        elif vid in THERMAL_VENDORS:
            devices.append(make_device(
                'usbdev', usb_device_id(vid, pid),
                f'Thermal/Label USB (VID {vid}, PID {pid})',
                'thermal_receipt', 'USB', port=None, driver_installed=False))
    return devices


def scan_windows_printers():
    """Windows queues with category classification. Returns list[dict]."""
    devices = []
    try:
        import win32print
    except ImportError:
        return devices
    try:
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        for item in win32print.EnumPrinters(flags):
            name = str(item[2])
            driver = ''
            port = ''
            offline = False
            try:
                handle = win32print.OpenPrinter(name)
                try:
                    info = win32print.GetPrinter(handle, 2)
                    driver = info['pDriverName'] or ''
                    port = info['pPortName'] or ''
                    offline = bool(info.get('Attributes', 0) & 0x400)  # PRINTER_ATTRIBUTE_WORK_OFFLINE
                finally:
                    win32print.ClosePrinter(handle)
            except Exception:
                pass
            devices.append(make_device(
                'win', name, name, classify_queue(name, driver, port),
                'WSD' if port.upper().startswith('WSD') else
                ('LAN' if port.upper().startswith('IP_') else
                 ('COM' if port.upper().startswith('COM') else
                  ('USB' if port.upper().startswith('USB') else 'OTHER'))),
                port=port or None, driver_installed=True, offline=offline))
    except Exception:
        pass
    return devices


def scan_lan(timeout_seconds=1.0):
    """Probe port 9100 on the local /24 segment quickly. Returns list[dict]."""
    import socket
    import threading
    found = []
    try:
        import win32netcon  # noqa: F401  (presence hints we are on Windows)
        gateways = set()
        import subprocess, re as _re
        done = subprocess.run(['route', 'print', '-4'], capture_output=True, timeout=10)
        for line in done.stdout.decode('utf-8', 'ignore').splitlines():
            match = _re.match(r'\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)', line)
            if match:
                gateways.add(match.group(1))
    except Exception:
        gateways = {'192.168.1.1'}
    targets = set()
    for gateway in gateways:
        prefix = gateway.rsplit('.', 1)[0]
        for last in range(1, 255):
            targets.add(f'{prefix}.{last}')
    def probe(ip):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout_seconds)
        try:
            if sock.connect_ex((ip, 9100)) == 0:
                found.append(make_device(
                    'lan', f'9100_{ip.replace(".", "_")}',
                    f'Máy in mạng LAN ({ip}:9100)', 'thermal_receipt', 'LAN',
                    port=ip, driver_installed=True))
        except Exception:
            pass
        finally:
            sock.close()
    threads = [threading.Thread(target=probe, args=(ip,), daemon=True) for ip in sorted(targets)]
    for thread in threads[:254]:
        thread.start()
    for thread in threads[:254]:
        thread.join(3.0)
    return found


def scan_com_ports():
    """COM ports that look like printer/plotters. Returns list[dict]."""
    devices = []
    try:
        import win32print
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        for item in win32print.EnumPrinters(flags):
            _ = item[2]  # queues already covered by scan_windows_printers
    except Exception:
        pass
    try:
        import serial.tools.list_ports as list_ports
        for port in list_ports.comports():
            description = getattr(port, 'description', '') or ''
            devices.append(make_device(
                'com', f'com_{str(port.device).lower()}',
                f'{port.device}: {description}' if description else str(port.device),
                'unknown', 'COM', port=str(port.device), driver_installed=True))
    except Exception:
        pass
    return devices


def scan_barcode_scanners(pnp_probe=None, process_probe=None):
    """Detect USB HID barcode scanners and Vietnamese IME conflicts (UniKey/EVKey)."""
    from .barcode_scanner import check_vietnamese_ime_conflict
    devices = []
    # 1. Running processes -> check UniKey/EVKey conflict
    ime_info = {'has_conflict': False, 'detected_imes': [], 'advice': None}
    try:
        if process_probe is not None:
            procs = list(process_probe() or [])
        else:
            import subprocess
            cf = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            done = subprocess.run(
                ['tasklist', '/FO', 'CSV', '/NH'],
                capture_output=True, timeout=6, creationflags=cf)
            procs = []
            for line in done.stdout.decode('utf-8', 'ignore').splitlines():
                parts = line.strip().split('","')
                if parts:
                    procs.append(parts[0].strip('"'))
        ime_info = check_vietnamese_ime_conflict(procs)
    except Exception:
        pass

    # 2. USB HID barcode scanner PnP lookup
    raw_items = []
    try:
        if pnp_probe is not None:
            raw_items = list(pnp_probe() or [])
        else:
            import json, subprocess
            cf = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            ps = (
                "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
                "$d = Get-PnpDevice -PresentOnly -Class HIDClass,Keyboard,USB -ErrorAction SilentlyContinue "
                "| Where-Object { $_.Status -eq 'OK' -and $_.InstanceId -match 'VID_' } "
                "| Select-Object FriendlyName, InstanceId; "
                "if ($d) { $d | ConvertTo-Json -Compress } else { '[]' }"
            )
            done = subprocess.run(
                ['powershell', '-NoProfile', '-NonInteractive', '-Command', ps],
                capture_output=True, timeout=8, creationflags=cf)
            parsed = json.loads(done.stdout.decode('utf-8', 'ignore') or '[]')
            raw_items = [parsed] if isinstance(parsed, dict) else (parsed or [])
    except Exception:
        raw_items = []

    seen_vidpid = set()
    for item in raw_items:
        inst = str(item.get('InstanceId') or '')
        friendly = str(item.get('FriendlyName') or '')
        m = re.search(r'VID_([0-9A-F]{4})&PID_([0-9A-F]{4})', inst, re.IGNORECASE)
        if not m:
            continue
        vid, pid = m.group(1).upper(), m.group(2).upper()
        vendor = BARCODE_SCANNER_VENDORS.get(vid)
        if not vendor and not any(k in friendly.lower() for k in ('barcode', 'scanner', 'honeywell', 'zebra', 'datalogic', 'symbol')):
            continue
        key = (vid, pid)
        if key in seen_vidpid:
            continue
        seen_vidpid.add(key)
        label = f"Máy quét mã vạch {vendor or friendly or 'USB'}"
        status_note = (f"Sẵn sàng — CẢNH BÁO: đang bật {', '.join(ime_info['detected_imes'])} "
                       "(có thể gây lỗi dấu khi quét mã)"
                       if ime_info['has_conflict'] else 'Sẵn sàng (USB HID)')
        dev = make_device(
            'scanner', f'hid_vid{vid.lower()}_pid{pid.lower()}',
            label, 'barcode_scanner', 'USB',
            port=None, driver_installed=True)
        dev['status_text'] = status_note
        devices.append(dev)
    return devices


def _get_running_processes(process_probe=None):
    """Best-effort list of running Windows process image names (never raises)."""
    if process_probe is not None:
        return list(process_probe() or [])
    try:
        import subprocess
        cf = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        done = subprocess.run(
            ['tasklist', '/FO', 'CSV', '/NH'],
            capture_output=True, timeout=6, creationflags=cf)
        procs = []
        for line in done.stdout.decode('utf-8', 'ignore').splitlines():
            parts = line.strip().split('","')
            if parts:
                procs.append(parts[0].strip('"'))
        return procs
    except Exception:
        return []


def _get_local_ipv4(ip_probe=None):
    """Primary local LAN IPv4 address of this cashier PC (fast, no traffic)."""
    if ip_probe is not None:
        return ip_probe()
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(('8.8.8.8', 80))
        return sock.getsockname()[0]
    except Exception:
        return None
    finally:
        sock.close()


def scan_customer_displays(monitor_probe=None, com_probe=None):
    """Detect secondary LCD VietQR displays and VFD 2x20 COM pole displays."""
    from .customer_display import COMMON_SERIAL_CHIPS
    devices = []
    # 1. Secondary LCD / VietQR monitor count
    monitor_count = 1
    try:
        if monitor_probe is not None:
            monitor_count = int(monitor_probe() or 1)
        else:
            import ctypes
            monitor_count = int(ctypes.windll.user32.GetSystemMetrics(80))  # SM_CMONITORS
    except Exception:
        monitor_count = 1
    if monitor_count >= 2:
        dev = make_device(
            'display', 'lcd_secondary_qr',
            f'Màn hình phụ khách hàng LCD / QR ({monitor_count} màn hình)',
            'customer_display', 'OTHER', port=None, driver_installed=True)
        dev['status_text'] = 'Đã nhận diện màn hình phụ — dùng Windows+P chọn Extend để hiện mã VietQR'
        devices.append(dev)

    # 2. VFD 2x20 COM pole display (Prolific PL2303 / CH340 / FTDI / CP210x)
    com_items = []
    try:
        if com_probe is not None:
            com_items = list(com_probe() or [])
        else:
            import serial.tools.list_ports as list_ports
            com_items = [{'device': str(p.device), 'description': str(getattr(p, 'description', '') or '')}
                         for p in list_ports.comports()]
    except Exception:
        com_items = []
    for item in com_items:
        port_name = str(item.get('device') or '').strip()
        desc = str(item.get('description') or '')
        upper = desc.upper()
        matched_chip = next((chip for chip in COMMON_SERIAL_CHIPS
                             if chip in upper or (chip == 'CP210X' and 'CP210' in upper)), None)
        if matched_chip or 'VFD' in upper or 'DISPLAY' in upper or 'PROLIFIC' in upper:
            dev = make_device(
                'display', f'vfd_{port_name.lower()}',
                f'Màn hình hiển thị VFD ({port_name})',
                'customer_display', 'COM', port=port_name or None, driver_installed=True)
            dev['status_text'] = f'Cổng {port_name} ({matched_chip or "Serial"}) — sẵn sàng hiển thị 2 dòng không dấu'
            devices.append(dev)
    return devices


def scan_soundbox_kv66(ip_probe=None, process_probe=None):
    """Inspect cashier PC network/browser readiness for KiotViet Soundbox KV66 (QR)."""
    pc_ip = _get_local_ipv4(ip_probe=ip_probe)
    if not pc_ip:
        return []
    procs = {p.lower() for p in _get_running_processes(process_probe=process_probe)}
    chrome_running = 'chrome.exe' in procs
    dev = make_device(
        'soundbox', 'kv66_lan_env',
        f'Môi trường Loa QR KV66 (Wi-Fi/LAN {pc_ip})',
        'soundbox_kv66', 'LAN', port=pc_ip, driver_installed=True)
    dev['status_text'] = (
        f'IP máy thu ngân: {pc_ip} — Google Chrome đang chạy (sẵn sàng ghép loa KV66)'
        if chrome_running else
        f'IP máy thu ngân: {pc_ip} — Khuyến nghị mở KiotViet trên Google Chrome để kết nối loa KV66'
    )
    return [dev]


def scan_time_attendance(ip_probe=None, tcp_probe=None, process_probe=None):
    """Detect ZKTeco / Ronald Jack / KPOS time attendance devices (TCP 4370) & KiotViet_Ketnoi.exe."""
    from .time_attendance import DEFAULT_ZK_PORT, probe_time_attendance_tcp
    devices = []
    procs = {p.lower() for p in _get_running_processes(process_probe=process_probe)}
    ketnoi_running = any('kiotviet_ketnoi' in p or 'ketnoi' in p for p in procs)
    pc_ip = _get_local_ipv4(ip_probe=ip_probe)
    candidates = []
    if pc_ip and '.' in pc_ip:
        prefix = pc_ip.rsplit('.', 1)[0]
        candidates.append(f'{prefix}.201')
    if '192.168.1.201' not in candidates:
        candidates.append('192.168.1.201')

    for ip in candidates:
        try:
            if tcp_probe is not None:
                res = tcp_probe(ip, DEFAULT_ZK_PORT)
            else:
                res = probe_time_attendance_tcp(ip, port=DEFAULT_ZK_PORT, timeout_sec=0.5)
        except Exception:
            res = {'reachable': False}
        if res and res.get('reachable'):
            dev = make_device(
                'attendance', f'zk_{ip.replace(".", "_")}',
                f'Máy chấm công LAN ({ip}:4370)',
                'time_attendance', 'LAN', port=ip, driver_installed=ketnoi_running)
            dev['status_text'] = (
                'Kết nối cổng 4370 OK — KiotViet_Ketnoi.exe đang chạy'
                if ketnoi_running else
                'Kết nối cổng 4370 OK — CẢNH BÁO: chưa mở ứng dụng KiotViet_Ketnoi.exe'
            )
            devices.append(dev)
    return devices


def scan_all():
    """Full scan. Never raises; bad probes simply return nothing."""
    devices = []
    seen = set()
    for device in (scan_usb_pnp() + scan_windows_printers() + scan_lan()
                   + scan_com_ports() + scan_barcode_scanners()
                   + scan_customer_displays() + scan_time_attendance()
                   + scan_soundbox_kv66()):
        if device['device_id'] in seen:
            continue
        seen.add(device['device_id'])
        devices.append(device)
    recommended = pick_recommended(devices)
    for device in devices:
        device['recommended'] = (device['device_id'] == recommended)
    return devices, recommended, build_plan(
        next((d for d in devices if d['device_id'] == recommended), None))
