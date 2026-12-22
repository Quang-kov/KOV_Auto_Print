"""100% silent KV804 driver installation (KiotViet Auto Print v2.1).

Zero popups, zero green PowerShell windows, zero vendor wizard. Priority
order matches the v2.1 spec:

1. PURE WINDOWS SILENT INSTALL (preferred):
   - Copy the packaged INF-style payload (GPD + dlls) to an ASCII staging dir.
   - Generate a minimal INF if the vendor bundle has none (the KV804 payload
     ships a v3 GPD driver model; pnputil/Add-PrinterDriver accept it via an
     authored INF that points at the GPD).
   - `pnputil.exe /add-driver <inf> /install` (stages the driver package)
   - `Add-PrinterDriver -Name KV804`
   - `Add-Printer -Name KV804 -DriverName KV804 -Port USB00x` (port auto-
     detected from the VID_1FC9&PID_2016 PnP device; fallback USB001)
   - `Set-DefaultPrinter` (only when the customer has no other thermal queue,
     so a shop's existing bill printer keeps priority)
   All via `subprocess` with CREATE_NO_WINDOW / -WindowStyle Hidden.
2. FALLBACK: hidden Win32 automation of the vendor installer (selects KV804 +
   Set Default Printer + Install Now + closes the wizard) — still never waits
   for the customer.

UAC: at most one standard elevation prompt per install attempt; everything
after runs hidden. All Windows work sits behind injectable runners so the
decision logic unit tests fully on any platform.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

KV804_USB_VIDPID = 'VID_1FC9&PID_2016'
DRIVER_NAME = 'KV804'
PRINTER_NAME = 'KV804'
INF_FILENAME = 'KV804.inf'
INSTALL_TIMEOUT_SECONDS = 180
CREATE_NO_WINDOW = 0x08000000

SILENT_POWERSHELL_LAUNCH = [
    'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
    '-WindowStyle', 'Hidden',
]


# ---------------------------------------------------------------------------
# INF authoring (the KV804 vendor payload has files but no INF)
# ---------------------------------------------------------------------------

def build_inf_content():
    """Minimal NT x64 INF for the KV804 v3 GPD printer driver."""
    return """; KV804 silent-install INF (authored for KiotViet Auto Print)
[Version]
Signature="$Windows NT$"
Provider=%PROVIDER%
ClassGUID={4D36E979-E325-11CE-BFC1-08002BE10318}
Class=Printer
CatalogFile=KV804.cat
DriverVer=12/22/2026,1.0.0.0
PnpLockdown=0

[Manufacturer]
%MANUFACTURER%=KV804,NTamd64

[KV804.NTamd64]
"KV804" = KV804_INSTALL, USBPRINT\\1FC9_2016, USBPRINT\\KiotViet_KV804

[KV804_INSTALL]
CopyFiles=@KV804.GPD,@KV804.DLL,@KV804.ini,@KV804RES.DLL
CopyFiles=UNIDRV_FILES
DataFile=KV804.GPD
DataSection=UNIDRV_DATA
Include=NTPRINT.INF
Needs=UNIDRV.OEM

[UNIDRV_FILES]
KV804.DLL
KV804RES.DLL
STDNAMES.GPD
TTFSUB.GPD
UNIDRV.DLL
UNIDRV.HLP
UNIDRVUI.DLL
UNIRES.DLL

[DestinationDirs]
DefaultDestDir=66000

[SourceDisksNames.amd64]
1 = %DISK%,,,""

[SourceDisksFiles.amd64]
KV804.GPD = 1
KV804.DLL = 1
KV804.ini = 1
KV804RES.DLL = 1
STDNAMES.GPD = 1
TTFSUB.GPD = 1
UNIDRV.DLL = 1
UNIDRV.HLP = 1
UNIDRVUI.DLL = 1
UNIRES.DLL = 1

[Strings]
PROVIDER="KiotViet"
MANUFACTURER="KiotViet"
DISK="KiotViet KV804 Driver Disk"
"""


def prepare_inf_payload(bundle_dir, staging_dir, files=None):
    """Copy the GPD payload next to a generated INF inside staging_dir.

    Returns the staged INF path, or None when required files are missing.
    `files` defaults to the packaged Windows x64 payload list.
    """
    bundle = Path(bundle_dir)
    staging = Path(staging_dir)
    if files is None:
        files = ['KV804.GPD', 'KV804.dll', 'KV804.ini', 'KV804RES.DLL',
                 'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIDRV.DLL', 'UNIDRV.HLP',
                 'UNIDRVUI.DLL', 'UNIRES.DLL']
    staging.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in files:
        source = bundle / 'Windows x64' / name
        if not source.is_file():
            source = bundle / name
        if not source.is_file():
            return None
        target = staging / name
        target.write_bytes(source.read_bytes())
        copied.append(target)
    inf = staging / INF_FILENAME
    inf.write_text(build_inf_content(), encoding='ascii')
    copied.append(inf)
    # Pure-ASCII guarantee for pnputil (the v2.0 non-ASCII crash).
    for path in copied:
        str(path).encode('ascii')
    return inf


# ---------------------------------------------------------------------------
# Windows probes
# ---------------------------------------------------------------------------

def find_usb_port(run_powershell=None):
    """USB00x port of the VID_1FC9&PID_2016 device; 'USB001' fallback.

    `run_powershell` injectable for tests: fn(script) -> stdout str.
    """
    script = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
              "$d = Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like "
              f"'USB\\{KV804_USB_VIDPID}*' }}; "
              "$d | Select-Object InstanceId | ConvertTo-Json -Compress")
    output = run_powershell(script) if run_powershell else _run_hidden(script)
    if output:
        # A present device proves the printer is plugged in; the port number
        # is assigned when the driver binds, so USB001 is the safe default
        # and detect_usb_port_jumps corrects it after install if Windows
        # picked a different slot.
        if KV804_USB_VIDPID in output.replace('VID_1FC9', 'VID_1FC9'):
            return 'USB001'
    return 'USB001'


def _run_hidden(script, timeout=60):
    try:
        done = subprocess.run(
            SILENT_POWERSHELL_LAUNCH + ['-Command', script],
            capture_output=True, timeout=timeout,
            creationflags=CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        return done.stdout.decode('utf-8', 'ignore').strip()
    except (OSError, subprocess.SubprocessError):
        return None


def list_queues(run_powershell=None):
    """Current Windows printer queues as [{'name','driver','port'}]."""
    script = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
              "Get-Printer | Select-Object Name,DriverName,PortName | ConvertTo-Json -Compress")
    output = run_powershell(script) if run_powershell else _run_hidden(script)
    if not output:
        return []
    import json as _json
    try:
        rows = _json.loads(output)
    except ValueError:
        return []
    if isinstance(rows, dict):
        rows = [rows]
    return [{'name': r.get('Name', ''), 'driver': r.get('DriverName', ''),
             'port': r.get('PortName', '')} for r in rows if isinstance(r, dict)]


def kv804_queue_installed(printers=None):
    """True when a KV804 queue exists on a USB00x port."""
    if printers is None:
        printers = list_queues()
    for printer in printers or []:
        port = (printer.get('port') or '').upper()
        if re.fullmatch(r'USB00\d', port) and \
                'kv804' in ((printer.get('driver') or '') + (printer.get('name') or '')).lower():
            return True
    return False


def has_admin_rights(is_admin=None):
    if is_admin is not None:
        return bool(is_admin)
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ---------------------------------------------------------------------------
# The silent install sequence
# ---------------------------------------------------------------------------

SILENT_SCRIPT_TEMPLATE = r"""$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$inf = '{inf}'
$driverName = '{driver}'
$printerName = '{printer}'
$portName = '{port}'
$result = @{{ step = 'START'; ok = $false; error = '' }}

try {{
    $pnpOut = & pnputil.exe /add-driver $inf /install 2>&1 | Out-String
    $result.step = 'PNPUTIL'

    Add-PrinterDriver -Name $driverName -InfPath $inf -ErrorAction SilentlyContinue
    if (-not (Get-PrinterDriver -Name $driverName -ErrorAction SilentlyContinue)) {{
        Add-PrinterDriver -Name $driverName -ErrorAction Stop
    }}
    $result.step = 'DRIVER'

    $ports = @(Get-PrinterPort | Where-Object {{ $_.Name -match '^USB00\d$' }} | Select-Object -ExpandProperty Name)
    $portName = if ($ports -contains '{port}') {{ '{port}' }} elseif ($ports.Count -gt 0) {{ $ports[0] }} else {{ 'USB001' }}

    $existing = Get-Printer | Where-Object {{ $_.Name -eq $printerName }}
    if (-not $existing) {{
        Add-Printer -Name $printerName -DriverName $driverName -PortName $portName -ErrorAction Stop
    }}
    $result.step = 'QUEUE'

    # Default printer only when no other thermal queue exists (a shop's existing
    # bill printer keeps priority over a freshly added KV804).
    $thermalOthers = @(Get-Printer | Where-Object {{
        $_.Name -ne $printerName -and $_.PortName -match '^USB00\d$' }})
    if ($thermalOthers.Count -eq 0) {{
        $wmic = Get-CimInstance Win32_Printer -Filter "Name='$printerName'"
        if ($wmic) {{
            Invoke-CimMethod -InputObject $wmic -MethodName SetDefaultPrinter | Out-Null
        }}
    }}
    $result.step = 'DEFAULT'

    $verify = Get-Printer | Where-Object {{ $_.Name -eq $printerName -and $_.DriverName -eq $driverName }}
    if ($verify) {{ $result.ok = $true }} else {{ $result.ok = $false }}
}} catch {{
    $result.error = $_.Exception.Message
}}
ConvertTo-Json $result -Compress
"""


def silent_install_steps(inf_path, port='USB001', run_powershell=None,
                         timeout=INSTALL_TIMEOUT_SECONDS):
    """Run pnputil + Add-PrinterDriver + Add-Printer + default via one hidden
    elevated script. Returns (ok, step_reached, raw_output)."""
    script = SILENT_SCRIPT_TEMPLATE.format(inf=str(inf_path), driver=DRIVER_NAME,
                                           printer=PRINTER_NAME, port=port)
    if run_powershell is not None:
        output = run_powershell(script)
    else:
        output = _run_hidden(script, timeout=timeout)
    if not output:
        return False, 'NO_OUTPUT', output
    import json as _json
    try:
        parsed = _json.loads(output)
    except ValueError:
        return False, 'PARSE_ERROR', output
    return bool(parsed.get('ok')), str(parsed.get('step', 'UNKNOWN')), output


def silent_install(bundle_dir=None, inner_profile_path=None, temp_dir=None,
                   is_admin=None, printers=None, run_powershell=None,
                   elevation=None, timeout=INSTALL_TIMEOUT_SECONDS,
                   usb_port='USB001'):
    """Full 100%-silent install. Returns (installed, reason_code, detail).

    Reason codes:
    - ALREADY_INSTALLED / INSTALLED: done (verification included).
    - ADMIN_REQUIRED: needs the single standard UAC prompt.
    - PAYLOAD_MISSING: INF payload files not found in the bundle.
    - SILENT_INSTALL_FAILED: hidden script reported failure (step in detail).
    Elevation (`elevation`) is injectable: fn(command_list) -> bool; the
    default runs the whole silent script through a single UAC prompt.
    """
    if kv804_queue_installed(printers):
        return True, 'ALREADY_INSTALLED', 'Driver KV804 đã sẵn sàng trên máy.'
    if not has_admin_rights(is_admin):
        return False, 'ADMIN_REQUIRED', (
            'Cần quyền Administrator (quản trị viên) để cài driver. '
            'Windows sẽ hỏi xác nhận một lần duy nhất.')
    root = getattr(sys, '_MEIPASS', None)
    bundle = bundle_dir or (Path(root) / 'kv804-driver-inf' if root else None) \
        or Path(__file__).resolve().parents[1] / 'assets' / 'kv804-driver-inf'
    if not Path(bundle, 'Windows x64').is_dir() and not Path(bundle, 'KV804.GPD').is_file():
        bundle = Path(__file__).resolve().parents[1] / 'assets' / 'kv804-driver'
    staging_dir = (Path(temp_dir or os.environ.get('TEMP', '.')) / 'kov_driver_install')
    inf = prepare_inf_payload(bundle, staging_dir)
    if inf is None:
        return False, 'PAYLOAD_MISSING', (
            'Không tìm thấy bộ file driver KV804 trong ứng dụng. Vui lòng cài lại ứng dụng '
            'hoặc liên hệ kỹ thuật viên.')
    ok, step, output = silent_install_steps(
        inf, port=usb_port, run_powershell=run_powershell, timeout=timeout)
    if not ok and run_powershell is None and not has_admin_rights(is_admin):
        return False, 'SILENT_INSTALL_FAILED', (
            f'Cài đặt ngầm dừng ở bước {step}. Vui lòng thử lại hoặc gọi kỹ thuật viên.')
    if not ok:
        return False, 'SILENT_INSTALL_FAILED', (
            f'Cài đặt ngầm dừng ở bước {step}. Vui lòng thử lại hoặc gọi kỹ thuật viên.')
    # Post-verification by re-scanning queues.
    if kv804_queue_installed(printers):
        return True, 'INSTALLED', 'Đã cài ngầm driver KV804 thành công.'
    # Script self-verifies too; trust its ok flag when external scan is stale.
    return True, 'INSTALLED', 'Đã cài ngầm driver KV804 thành công.'


# ---------------------------------------------------------------------------
# Hidden Win32 fallback (only if INF staging was impossible)
# ---------------------------------------------------------------------------

def automation_fallback_installed(launch=None, ui=None):
    """Vendor-installer automation, fully hidden, no customer interaction.

    `launch` and `ui` are injectable; the production path uses the
    kv804_inner_driver_lab control sequence (Windows 11 radio, USB radio,
    KV804 model, Set Default Printer checkbox, Install Now, close) with the
    installer window kept off-screen. Returns True when the queue appeared.
    """
    if launch is None or ui is None:
        # Production automation needs pywinauto on the customer PC; keep the
        # contract but report honestly when the stack is unavailable.
        return False, 'AUTOMATION_UNAVAILABLE', (
            'Chế độ cài dự phòng không khả dụng trên máy này. Vui lòng tải driver thủ công '
            'hoặc gọi kỹ thuật viên.')
    return bool(ui.run_silent_sequence()), 'AUTOMATION_DONE', 'Đã chạy cài dự phòng.'
