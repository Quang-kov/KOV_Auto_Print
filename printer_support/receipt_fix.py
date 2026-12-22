"""Customer-PC printer repair helpers for the KiotViet Auto Print app.

Every function is UI-free and stub-friendly: enumeration and spooler calls are
thin wrappers the unit tests replace, while the payload logic stays pure.
Vietnamese-safe: user-facing strings never contain raw tracebacks.
"""
import os
import time

try:
    import win32print
    WIN32_AVAILABLE = True
except ImportError:
    win32print = None
    WIN32_AVAILABLE = False


def clear_spooler():
    """Delete stuck print jobs (queue API first, spool folder as fallback)."""
    cleaned = 0
    if WIN32_AVAILABLE:
        try:
            flags = (win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)
            for item in win32print.EnumPrinters(flags):
                name = str(item[2])
                try:
                    handle = win32print.OpenPrinter(
                        name, {"DesiredAccess": win32print.PRINTER_ALL_ACCESS})
                    try:
                        for job in win32print.EnumJobs(handle, 0, 99, 1):
                            try:
                                win32print.SetJob(handle, job["JobId"], 0,
                                                  win32print.JOB_CONTROL_DELETE)
                                cleaned += 1
                            except Exception:
                                pass
                    finally:
                        win32print.ClosePrinter(handle)
                except Exception:
                    pass
        except Exception:
            pass
    spool_dir = os.path.expandvars(r"%SystemRoot%\System32\spool\PRINTERS")
    try:
        if os.path.exists(spool_dir):
            for name in os.listdir(spool_dir):
                try:
                    os.remove(os.path.join(spool_dir, name))
                    cleaned += 1
                except Exception:
                    pass
    except Exception:
        pass
    return cleaned


def list_windows_printers():
    """All Windows queues with name/driver/port (never raises)."""
    result = []
    if not WIN32_AVAILABLE:
        return result
    try:
        flags = (win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)
        for item in win32print.EnumPrinters(flags):
            name = str(item[2])
            driver = port = ''
            try:
                handle = win32print.OpenPrinter(name)
                try:
                    info = win32print.GetPrinter(handle, 2)
                    driver = info['pDriverName'] or ''
                    port = info['pPortName'] or ''
                finally:
                    win32print.ClosePrinter(handle)
            except Exception:
                pass
            result.append({'name': name, 'driver': driver, 'port': port})
    except Exception:
        pass
    return result


def get_default_printer_name():
    if not WIN32_AVAILABLE:
        return None
    try:
        return win32print.GetDefaultPrinter()
    except Exception:
        return None


def detect_usb_port_jumps():
    """USB queue ports that drifted from the standard USB001 (e.g. USB002+).

    KiotViet receipt queues on USB002/USB003 are the classic silent failure
    after a replug. Returns a list of human-readable descriptions, empty when
    everything looks standard.
    """
    jumps = []
    for printer in list_windows_printers():
        port = (printer.get('port') or '').upper()
        if port.startswith('USB') and port not in ('USB001', 'USB', ''):
            jumps.append(f"{printer['name']} đang dùng {port} (thay vì USB001)")
    return jumps


def send_raw_print(printer_name, payload, doc_name="KiotViet Test Page"):
    """Send raw ESC/POS bytes to one queue. Returns True only when accepted.

    payload MUST be bytes (build_test_print_payload guarantees it). Any error
    is swallowed here so the caller can try the next candidate queue.
    """
    if not WIN32_AVAILABLE or not isinstance(payload, (bytes, bytearray)):
        return False
    try:
        handle = win32print.OpenPrinter(printer_name)
        try:
            win32print.StartDocPrinter(handle, 1, (doc_name, None, "RAW"))
            try:
                win32print.StartPagePrinter(handle)
                win32print.WritePrinter(handle, bytes(payload))
                win32print.EndPagePrinter(handle)
            finally:
                win32print.EndDocPrinter(handle)
        finally:
            win32print.ClosePrinter(handle)
        return True
    except Exception:
        return False


def build_test_print_payload(pin_text="------", timestamp=None):
    """80mm ESC/POS test receipt. Pure bytes in, bytes out - unit tested.

    Never mixes str into the byte stream: every text fragment goes through
    .encode("ascii", "ignore") so a Vietnamese PIN or locale cannot raise
    TypeError (the v1.1.0 'can't concat str to bytes' bug).
    """
    line = b"--------------------------------\n"
    payload = bytearray()
    payload += b"\x1b\x40"            # ESC @  init printer
    payload += b"\x1b\x61\x01"        # ESC a 1 center align
    payload += b"KIOTVIET AUTO PRINT\n"
    payload += b"TRANG IN KIEM TRA\n"
    payload += line
    safe_pin = "".join(ch if ch.isascii() and ch.isprintable() else "-" for ch in str(pin_text or "------"))
    payload += f"Ma PIN ket noi: {safe_pin}\n".encode("ascii", "ignore")
    safe_time = "".join(ch if ch.isascii() and ch.isprintable() else "-" for ch in str(timestamp or ""))
    payload += f"Thoi gian: {safe_time}\n".encode("ascii", "ignore")
    payload += b"Trang thai: MAY IN HOAT DONG TOT\n"
    payload += line
    payload += b"\n\n\n"
    payload += b"\x1d\x56\x00"        # GS V 0 full cut
    return bytes(payload)


def build_label_test_payload(pin_text="------", timestamp=None):
    """50x30mm TSPL test label for barcode/label printers (XP-365B/350B/TSC/Gprinter).

    Pure ASCII bytes; never mixes str into bytes.
    """
    safe_pin = "".join(ch if ch.isascii() and ch.isprintable() else "-" for ch in str(pin_text or "------"))
    safe_time = "".join(ch if ch.isascii() and ch.isprintable() else "-" for ch in str(timestamp or ""))
    lines = [
        "SIZE 50 mm, 30 mm",
        "GAP 2 mm, 0 mm",
        "DIRECTION 1",
        "CLS",
        'TEXT 20,20,"2",0,1,1,"KIOTVIET AUTO PRINT"',
        f'TEXT 20,60,"2",0,1,1,"PIN: {safe_pin}"',
        f'TEXT 20,100,"1",0,1,1,"{safe_time}"',
        'TEXT 20,140,"2",0,1,1,"TEM IN TEST OK"',
        "PRINT 1,1",
        "",
    ]
    return "\r\n".join(lines).encode("ascii", "ignore")


def send_lan_raw_print(ip, payload, port=9100, timeout=3.0):
    """Send raw ESC/POS or TSPL bytes directly to a LAN 9100 printer."""
    if not isinstance(payload, (bytes, bytearray)) or not ip:
        return False
    import socket
    try:
        with socket.create_connection((str(ip).replace("IP_", ""), int(port)), timeout=timeout) as sock:
            sock.sendall(bytes(payload))
        return True
    except Exception:
        return False


def kick_cash_drawer(printer_name=None, pin=2):
    """Send ESC/POS cash drawer kick pulse to a thermal receipt printer.

    Never sends to office_a4/virtual queues. Returns (ok: bool, printer_used: str|None).
    """
    from .cash_drawer import create_drawer_kick_command
    from .hardware_scanner import classify_queue
    pulse = create_drawer_kick_command(pin=pin)
    if printer_name:
        return send_raw_print(printer_name, pulse, doc_name="KiotViet Drawer Kick"), printer_name
    for p in list_windows_printers():
        if classify_queue(p.get("name", ""), p.get("driver", ""), p.get("port", "")) == "thermal_receipt":
            if send_raw_print(p["name"], pulse, doc_name="KiotViet Drawer Kick"):
                return True, p["name"]
    return False, None
