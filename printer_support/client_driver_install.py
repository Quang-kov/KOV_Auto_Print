"""Customer-PC KV804 driver installation for KiotViet Auto Print v2.0.0.

Bước 3 của checklist: when the scan shows a driverless KV804
(USB\\VID_1FC9&PID_2016), the app installs the bundled driver
(POS Printer Driver V8.204.exe) for real:
1. Locate the driver bundle next to the exe (PyInstaller --add-data staging)
   or download it from the backend `/api/client/driver/kv804`.
2. Copy to an ASCII-only staging dir (printer_support.ascii_staging) because
   the native installer dies on non-ASCII paths (e.g. "Dự án _RPA").
3. Launch the installer's own UI with UAC elevation (ShellExecute runas);
   the UI flow mirrors the lab-validated control sequence: Windows 11 radio,
   USB radio, KV804 model, Set-Default-Printer, Install Now.
4. Verify afterwards by re-scanning Windows queues: a `KV804` queue on a
   USB001..USB009 port must exist.

All Windows-specific work is isolated in probe/elevator callables so the
decision logic is unit testable on any platform.
"""
import os
import re
import sys
import time
from pathlib import Path

DRIVER_EXE_NAME = 'POS Printer Driver V8.204.exe'
KV804_USB_VIDPID = 'VID_1FC9&PID_2016'
INSTALL_TIMEOUT_SECONDS = 180


# ---------------------------------------------------------------------------
# Locating the driver payload
# ---------------------------------------------------------------------------

def bundled_driver_dir():
    """Driver assets folder: PyInstaller _MEIPASS, exe sidecar, or repo layout."""
    candidates = []
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        candidates.append(Path(meipass) / 'kv804-driver')
    if getattr(sys, 'frozen', False):
        candidates.append(Path(sys.executable).parent / 'kv804-driver')
    candidates.append(Path(__file__).resolve().parents[1] / 'assets' / 'kv804-driver')
    for candidate in candidates:
        exe = candidate / DRIVER_EXE_NAME
        if exe.is_file():
            return candidate
    return None


def download_driver_from_backend(base_url, dest_dir, fetch=None, timeout=180):
    """Fetch the installer from the backend. `fetch` is injectable for tests.

    Returns the downloaded exe path, or None when the backend does not serve
    the payload (older backend) or the download fails.
    """
    import json as _json
    from urllib import request as _request
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / DRIVER_EXE_NAME
    url = base_url.rstrip('/') + '/api/client/driver/kv804/package'

    def _get():
        req = _request.Request(url, method='GET')
        with _request.urlopen(req, timeout=timeout) as resp:
            return resp.read()

    try:
        payload = fetch() if fetch is not None else _get()
    except Exception:
        return None
    if not payload:
        return None
    target.write_bytes(payload)
    if len(payload) < 1_000_000:
        target.unlink(missing_ok=True)
        return None  # sanity: the real installer is ~10MB; refuse junk
    return target


# ---------------------------------------------------------------------------
# Driver presence checks
# ---------------------------------------------------------------------------

def kv804_queue_installed(printers=None):
    """True when a KV804 queue exists on a USB00x port.

    `printers` is an injectable list of {name, driver, port} dicts
    (printer_support.receipt_fix.list_windows_printers shape).
    """
    if printers is None:
        from .receipt_fix import list_windows_printers
        printers = list_windows_printers()
    for printer in printers or []:
        driver = (printer.get('driver') or '').lower()
        name = (printer.get('name') or '').lower()
        port = (printer.get('port') or '').upper()
        if ('kv804' in driver or 'kv804' in name) and re.fullmatch(r'USB00\d', port):
            return True
    return False


def has_admin_rights(is_admin=None):
    """Administrator shell check (injectable for tests)."""
    if is_admin is not None:
        return bool(is_admin)
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Staging + installation
# ---------------------------------------------------------------------------

def stage_installer(exe_path, inner_profile_path, temp_dir=None):
    """ASCII-safe staging via printer_support.ascii_staging.

    Returns the staged exe path or None on failure (unreadable source etc.).
    """
    from . import ascii_staging
    try:
        source = Path(exe_path).resolve(strict=True)
    except (OSError, ValueError):
        return None
    if not ascii_staging.needs_ascii_staging(source):
        return source
    try:
        profile = __import__('json').loads(
            Path(inner_profile_path).read_text(encoding='utf-8-sig'))
        return ascii_staging.stage_driver_payload(source, profile, temp_dir=temp_dir)
    except (OSError, ValueError):
        return None


def run_installer_elevated(staged_exe, launch=None, wait_seconds=INSTALL_TIMEOUT_SECONDS):
    """Launch the staged installer with UAC elevation and wait for exit.

    `launch` injectable: fn(exe_path) -> (proc or (proc, wait_fn)).
    Default uses PowerShell Start-Process -Verb RunAs so the customer sees the
    UAC prompt once, then the vendor's own installer UI runs.
    Returns True when the elevated process finished within the timeout.
    """
    if launch is not None:
        return bool(launch(staged_exe))
    try:
        import subprocess
        command = (
            "$p = Start-Process -FilePath '{exe}' -Verb RunAs -PassThru; "
            "if ($p) {{ $p.WaitForExit({timeout}) | Out-Null; "
            "if ($p.HasExited) {{ 'EXITED' }} else {{ 'TIMED_OUT' }} }} "
            "else {{ 'DENIED' }}").format(exe=str(staged_exe), timeout=wait_seconds * 1000)
        done = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
            capture_output=True, timeout=wait_seconds + 60)
        return 'EXITED' in done.stdout.decode('utf-8', 'ignore')
    except Exception:
        return False


def install_kv804_driver(profile_dir=None, inner_profile_path=None, temp_dir=None,
                         backend_base_url=None, is_admin=None, printers=None,
                         launch=None, downloader=None):
    """Full Bước-3 install flow. Returns (installed: bool, reason_code, detail).

    Reason codes (human Vietnamese detail for the checklist):
    - ALREADY_INSTALLED: KV804 queue already present -> nothing to do.
    - DRIVER_PAYLOAD_MISSING: no bundle + no backend payload.
    - ADMIN_REQUIRED: no administrator rights to elevate.
    - INSTALL_LAUNCH_FAILED: UAC denied or installer crashed.
    - INSTALL_VERIFICATION_FAILED: installer ran but no KV804 USB queue after.
    - INSTALLED: success.
    """
    if kv804_queue_installed(printers):
        return True, 'ALREADY_INSTALLED', 'Driver KV804 đã sẵn sàng trên máy.'
    if not has_admin_rights(is_admin):
        return False, 'ADMIN_REQUIRED', (
            'Cần quyền Administrator (quản trị viên) để cài driver. '
            'Vui lòng chạy lại ứng dụng bằng cách nhấn chuột phải và chọn "Run as administrator".')
    # 1. Payload: bundled dir first, then backend download.
    inner_profile = inner_profile_path or (
        Path(__file__).resolve().parents[1] / 'config' / 'kv804-inner-driver-profile.json')
    expected_sha256 = None
    try:
        expected_sha256 = __import__('json').loads(
            Path(inner_profile).read_text(encoding='utf-8-sig'))['exe_sha256']
    except (OSError, ValueError, KeyError):
        expected_sha256 = None
    bundle_dir = bundled_driver_dir() if profile_dir is None else Path(profile_dir)
    exe = (bundle_dir / DRIVER_EXE_NAME) if bundle_dir else None
    if exe is None or not exe.is_file():
        if backend_base_url:
            exe = download_driver_from_backend(
                backend_base_url,
                os.path.join(os.environ.get('TEMP', os.path.expanduser('~')),
                             'kov_driver_install'),
                fetch=downloader)
        if exe is None or not Path(exe).is_file():
            return False, 'DRIVER_PAYLOAD_MISSING', (
                'Không tìm thấy bộ cài driver KV804 trong ứng dụng và không tải được từ máy chủ. '
                'Vui lòng kiểm tra kết nối mạng rồi thử lại.')
    # Integrity gate before anything runs: the payload must match the packaged
    # hash profile. Anything else is refused, never launched.
    if expected_sha256 is not None:
        from . import ascii_staging as _staging
        if _staging._sha256(exe) != expected_sha256:
            try:
                Path(exe).unlink(missing_ok=True)
            except OSError:
                pass
            return False, 'DRIVER_PAYLOAD_MISSING', (
                'Bộ cài driver tải về không đúng bản chuẩn KiotViet (kiểm tra mã băm thất bại). '
                'Vui lòng thử lại sau ít phút.')
    # 2. ASCII staging.
    staged = stage_installer(exe, inner_profile, temp_dir=temp_dir)
    if staged is None:
        return False, 'DRIVER_PAYLOAD_MISSING', (
            'Không chuẩn bị được bộ cài driver (lỗi đọc file). Vui lòng thử lại sau ít phút.')
    # 3. Elevated launch.
    started = run_installer_elevated(staged, launch=launch)
    if not started:
        return False, 'INSTALL_LAUNCH_FAILED', (
            'Không khởi động được trình cài driver. Nếu Windows hỏi quyền, '
            'vui lòng chọn "Yes" (Có) để tiếp tục.')
    # 4. Verify by re-scanning Windows queues.
    if kv804_queue_installed(printers):
        return True, 'INSTALLED', 'Đã cài driver KV804 thành công.'
    return False, 'INSTALL_VERIFICATION_FAILED', (
        'Trình cài đã chạy nhưng chưa thấy máy in KV804 trong Windows. '
        'Vui lòng kiểm tra máy in đã bật nguồn, cắm chặt dây USB rồi thử lại.')
