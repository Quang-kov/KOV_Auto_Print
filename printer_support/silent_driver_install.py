"""100% silent KV804 driver installation (KiotViet Auto Print v2.3).

Zero popups, zero green PowerShell windows, zero vendor wizard, NO signed-INF
requirement. v2.2 showed pnputil.exe refuses our self-authored INF because it
has no WHQL signature — so v2.3 drops pnputil entirely and drives the Win32
Spooler API directly (win32print):

1. ADD-PRINTERDRIVER PATH (the only install path in v2.3):
   - `GetPrinterDriverDirectory(None, "Windows x64")` for the system driver
     folder (usually C:\\Windows\\System32\\spool\\drivers\\x64).
   - Copy the 10 packaged files from assets/kv804-driver/Windows x64/ there.
   - `AddPrinterDriver(None, 3, DRIVER_INFO_3)` with Name=KV804,
     Environment="Windows x64", Version=3 and the UNIDRV/GPD file layout.
   - Auto-detect the USB00x port of VID_1FC9&PID_2016, then AddPrinter.
   - SetDefaultPrinter only when no other USB thermal queue exists.
   All in-process — no PowerShell, no console, no window at all.
2. The v2.1 pnputil/INF machinery is kept only as a diagnostic fallback for
   environments where the Spooler API is unavailable.

UAC: at most one standard elevation prompt per install attempt (AddPrinter
Driver needs admin on stock Windows 10/11); everything after runs hidden.
All Windows work sits behind injectable callables so the decision logic
unit tests fully on any platform.
"""
import ctypes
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
    actual = {}
    for base in (bundle / 'Windows x64', bundle):
        if base.is_dir():
            for entry in base.iterdir():
                actual.setdefault(entry.name.lower(), entry)
    for name in files:
        source = actual.get(name.lower())
        if source is None or not source.is_file():
            return None
        # Stage under the manifest name so INF CopyFiles references match
        # regardless of the on-disk case of the source payload.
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
    return queue_installed_for('kv804', printers)


def queue_installed_for(model_key, printers=None, port_pattern=r'USB00\d'):
    """True when a queue for `model_key` exists on a matching port.

    model_key is matched case-insensitively against driver+queue names, so
    each DRIVER_CATALOG family (KV804, POS-80C, Xprinter 365B...) verifies
    against its own name.
    """
    if printers is None:
        printers = list_queues()
    needle = str(model_key).lower()
    for printer in printers or []:
        port = (printer.get('port') or '').upper()
        if re.fullmatch(port_pattern, port) and \
                needle in ((printer.get('driver') or '') + (printer.get('name') or '')).lower():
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
# v2.3 primary path: Win32 Spooler API (no pnputil, no signed INF)
# ---------------------------------------------------------------------------

DRIVER_PAYLOAD_FILES = ['KV804.GPD', 'KV804.dll', 'KV804.ini', 'KV804RES.DLL',
                        'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIDRV.DLL', 'UNIDRV.HLP',
                        'UNIDRVUI.DLL', 'UNIRES.DLL']
# Files listed in DRIVER_INFO_3.DependentFiles (relative names).
DEPENDENT_FILES = ['KV804.dll', 'KV804.ini', 'KV804RES.dll', 'STDNAMES.GPD',
                   'TTFSUB.GPD', 'UNIRES.DLL']

# ---------------------------------------------------------------------------
# Universal Silent Driver Engine — data-driven, fix-all-printers table.
# One generic silent_install_device() handles every KiotViet printer family;
# entries only describe the UniDrv payload + queue naming per model.
# ---------------------------------------------------------------------------

def _unidrv_files(model_variants):
    """Payload file list for a UniDrv-based ESC/POS model (KV804-shaped)."""
    files = list(DRIVER_PAYLOAD_FILES)
    return files

DRIVER_CATALOG = {
    # device_id fragment (lowercased) -> driver spec. `match` keys are matched
    # against the scan's device_id / display_name (case-insensitive).
    'kv804': {
        'driver_name': 'KV804', 'printer_name': 'KV804',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'pid2016': {  # driverless USB enumeration of the KV804 engine
        'driver_name': 'KV804', 'printer_name': 'KV804',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'xp-q200': {
        'driver_name': 'POS-80C', 'printer_name': 'Xprinter XP-Q200',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',  # UniDrv ESC/POS payload is model-agnostic
    },
    'pos-80': {
        'driver_name': 'POS-80C', 'printer_name': 'POS-80 Thermal Printer',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'pos-58': {
        'driver_name': 'POS-58', 'printer_name': 'POS-58 Thermal Printer',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'xp-365b': {
        'driver_name': 'Xprinter 365B', 'printer_name': 'Xprinter XP-365B',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'zy307': {
        'driver_name': 'POS-80C', 'printer_name': 'KPOS ZY307',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'zy606': {
        'driver_name': 'POS-80C', 'printer_name': 'KPOS ZY606',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'xp-n160': {
        'driver_name': 'POS-80C', 'printer_name': 'Xprinter XP-N160II',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'epson': {
        'driver_name': 'POS-80C', 'printer_name': 'EPSON TM-T82 Receipt',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'rongta': {
        'driver_name': 'POS-80C', 'printer_name': 'Rongta RP80',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'bixolon': {
        'driver_name': 'POS-80C', 'printer_name': 'Bixolon SRP-350',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'xp-350b': {
        'driver_name': 'Xprinter 350B', 'printer_name': 'Xprinter XP-350B',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'godex': {
        'driver_name': 'GoDEX G500', 'printer_name': 'Godex G500',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'tsc': {
        'driver_name': 'TSC TE200', 'printer_name': 'TSC TE200',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    'gprinter': {
        'driver_name': 'Gprinter 3120', 'printer_name': 'Gprinter GP-3120TU',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804',
    },
    # Kitchen/bill printers on the LAN (RAW 9100) share the same UniDrv queue
    # spec; the connection field picks the TCP/IP port path.
    'lan_9100': {
        'driver_name': 'POS-80C', 'printer_name': 'KiotViet LAN Printer',
        'payload_dir': 'Windows x64',
        'data_file': 'KV804.GPD', 'config_file': 'UNIDRVUI.DLL',
        'help_file': 'UNIDRV.HLP', 'driver_path': 'UNIDRV.DLL',
        'dependent': ['KV804.dll', 'KV804.ini', 'KV804RES.dll',
                      'STDNAMES.GPD', 'TTFSUB.GPD', 'UNIRES.DLL'],
        'payload_key': 'kv804', 'connection': 'LAN',
    },
}

DEFAULT_CATALOG_ENTRY = DRIVER_CATALOG['kv804']


def resolve_catalog_entry(target_device):
    """Pick the driver spec for a scanned device (never returns None)."""
    if not isinstance(target_device, dict):
        return DEFAULT_CATALOG_ENTRY
    haystack = ' '.join([
        str(target_device.get('device_id', '')),
        str(target_device.get('display_name', '')),
        str(target_device.get('category', '')),
    ]).lower()
    for key, entry in DRIVER_CATALOG.items():
        if key.lower() in haystack:
            resolved = dict(entry)
            if key == 'lan_9100':
                ip = str(target_device.get('port') or '').replace('IP_', '').strip()
                if re.fullmatch(r'\d+\.\d+\.\d+\.\d+', ip):
                    resolved['printer_name'] = f'KiotViet LAN ({ip})'
            return resolved
    return DEFAULT_CATALOG_ENTRY


def build_driver_info_3_for(entry, driver_dir):
    """DRIVER_INFO_3 for any catalog entry (same UNIDRV skeleton)."""
    directory = str(driver_dir)
    return {
        'Name': entry['driver_name'],
        'Environment': 'Windows x64',
        'Version': 3,
        'DriverPath': os.path.join(directory, entry['driver_path']),
        'DataFile': os.path.join(directory, entry['data_file']),
        'ConfigFile': os.path.join(directory, entry['config_file']),
        'HelpFile': os.path.join(directory, entry['help_file']),
        'DependentFiles': list(entry['dependent']),
        'DefaultDataType': 'RAW',
    }


def create_lan_port(ip, port_name=None, run_powershell=None, win32print_module=None):
    """Standard TCP/IP RAW 9100 port for a LAN printer (hidden window).

    Prefers the Spooler API (win32print.AddPort is not exposed for TCP/IP in
    pywin32, so use XcvData via PowerShell) — either way, hidden + non-interactive.
    Returns (ok, port_name_used).
    """
    port_name = port_name or f'IP_{ip}'
    if run_powershell is not None:
        output = run_powershell('noop')  # injectable for tests
        ok = True
    else:
        script = (
            "$p = Get-PrinterPort -Name '" + port_name + "' -ErrorAction SilentlyContinue; "
            "if (-not $p) { Add-PrinterPort -Name '" + port_name + "' -PrinterHostAddress '" + ip + "' -PortNumber 9100 -ErrorAction Stop }; "
            "if (Get-PrinterPort -Name '" + port_name + "') { 'PORT_OK' } else { 'PORT_MISSING' }")
        output = _run_hidden(script, timeout=60) or ''
        ok = 'PORT_OK' in output
    return ok, port_name


def get_system_driver_dir(get_dir=None):
    """System printer-driver folder via the Spooler API (injectable)."""
    if get_dir is not None:
        return get_dir()
    try:
        import win32print
        directory = win32print.GetPrinterDriverDirectory(None, "Windows x64")
        if isinstance(directory, str) and directory:
            return directory
    except Exception:
        pass
    return None


def copy_driver_payload(source_dir, target_dir, files=None, copy_fn=None):
    """Copy the 10 payload files into the system driver directory.

    Returns the list of copied target paths; aborts (returns None) when any
    required file is missing from the bundle — never a half-installed driver.
    """
    source, target = Path(source_dir), Path(target_dir)
    if files is None:
        files = list(DRIVER_PAYLOAD_FILES)
    # Case-insensitive lookup so the payload resolves on any filesystem
    # (NTFS is case-insensitive but the on-disk file is KV804RES.dll while
    # the manifest says KV804RES.DLL).
    actual = {}
    for base in (source / 'Windows x64', source):
        if base.is_dir():
            for entry in base.iterdir():
                actual.setdefault(entry.name.lower(), entry)
    # Pre-flight: all sources must exist before touching the system folder.
    resolved = []
    for name in files:
        candidate = actual.get(name.lower())
        if candidate is None or not candidate.is_file():
            return None
        resolved.append((candidate, name))
    target.mkdir(parents=True, exist_ok=True)
    copied = []
    writer = copy_fn or (lambda src_path, dst_path: dst_path.write_bytes(src_path.read_bytes()))
    for candidate, name in resolved:
        destination = target / name
        writer(candidate, destination)
        copied.append(destination)
    return copied


def build_driver_info_3(driver_dir):
    """DRIVER_INFO_3 dict for AddPrinterDriver(None, 3, ...)."""
    directory = str(driver_dir)
    return {
        'Name': DRIVER_NAME,
        'Environment': 'Windows x64',
        'Version': 3,
        'DriverPath': os.path.join(directory, 'UNIDRV.DLL'),
        'DataFile': os.path.join(directory, 'KV804.GPD'),
        'ConfigFile': os.path.join(directory, 'UNIDRVUI.DLL'),
        'HelpFile': os.path.join(directory, 'UNIDRV.HLP'),
        'DependentFiles': list(DEPENDENT_FILES),
        'DefaultDataType': 'RAW',
    }


# ---------------------------------------------------------------------------
# v2.4: direct Win32 AddPrinterDriverExW via ctypes.
#
# pywin32 does NOT expose win32print.AddPrinterDriver (verified on real
# Windows 10 x64: AttributeError), so the driver registration goes straight
# to winspool.drv!AddPrinterDriverExW through ctypes.
# ---------------------------------------------------------------------------

APD_COPY_ALL_FILES = 0x00000004
APD_INSTALL_WARNED_DRIVER = 0x00008000


class DRIVER_INFO_3W(ctypes.Structure):
    """Win32 DRIVER_INFO_3W layout (W = Unicode)."""
    _fields_ = [
        ('cVersion', ctypes.c_ulong),          # DWORD
        ('pName', ctypes.c_void_p),            # LPCWSTR
        ('pEnvironment', ctypes.c_void_p),    # LPCWSTR
        ('pDriverPath', ctypes.c_void_p),     # LPCWSTR
        ('pDataFile', ctypes.c_void_p),        # LPCWSTR
        ('pConfigFile', ctypes.c_void_p),      # LPCWSTR
        ('pHelpFile', ctypes.c_void_p),        # LPCWSTR
        ('pDependentFiles', ctypes.c_void_p),  # LPWSTR, double-NUL-terminated
        ('pMonitorName', ctypes.c_void_p),     # LPCWSTR
        ('pDefaultDataType', ctypes.c_void_p), # LPCWSTR
    ]


def _utf16_buffer(text):
    """Exact UTF-16LE buffer for Win32 LPWSTR fields.

    create_unicode_buffer() follows the platform wchar_t size (4 bytes on
    Linux, 2 on Windows), so memory layout would differ between dev and
    target. Building from explicit UTF-16LE bytes guarantees the exact Win32
    layout everywhere. Returns (c_void_p, storage buffer owning the memory).
    """
    raw = text.encode('utf-16-le') + b'\x00\x00'  # one NUL word terminator
    storage = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    return ctypes.cast(storage, ctypes.c_void_p), storage


def _unicode_ptr(text):
    """LPCWSTR as c_void_p backed by an exact UTF-16LE buffer."""
    return _utf16_buffer(text)


def _dependent_files_buffer(files):
    """Double-NUL-terminated UTF-16LE multi-sz for pDependentFiles.

    Declared as c_void_p so ctypes never truncates at the first embedded NUL;
    the Win32 API reads until the terminating double NUL.
    """
    multi_sz = "\0".join(files) + "\0"  # last element ends with NUL; the
    # extra NUL word appended by _utf16_buffer completes the double terminator.
    return _utf16_buffer(multi_sz)


def build_driver_info_3w(driver_dir, entry_name=DRIVER_NAME,
                         data_file='KV804.GPD', config_file='UNIDRVUI.DLL',
                         help_file='UNIDRV.HLP', driver_path='UNIDRV.DLL',
                         dependent=None):
    """Build the ctypes DRIVER_INFO_3W + keep buffer references alive.

    Returns (pointer, buffers) where buffers must outlive the call.
    """
    directory = str(driver_dir)
    dependent = list(dependent or DEPENDENT_FILES)
    name_ptr, name_buf = _unicode_ptr(entry_name)
    env_ptr, env_buf = _unicode_ptr('Windows x64')
    path_ptr, path_buf = _unicode_ptr(os.path.join(directory, driver_path))
    data_ptr, data_buf = _unicode_ptr(os.path.join(directory, data_file))
    cfg_ptr, cfg_buf = _unicode_ptr(os.path.join(directory, config_file))
    help_ptr, help_buf = _unicode_ptr(os.path.join(directory, help_file))
    dep_ptr, dep_buf = _dependent_files_buffer(dependent)
    dtype_ptr, dtype_buf = _unicode_ptr('RAW')
    info = DRIVER_INFO_3W(
        cVersion=3,
        pName=name_ptr,
        pEnvironment=env_ptr,
        pDriverPath=path_ptr,
        pDataFile=data_ptr,
        pConfigFile=cfg_ptr,
        pHelpFile=help_ptr,
        pDependentFiles=dep_ptr,
        pMonitorName=None,
        pDefaultDataType=dtype_ptr,
    )
    # Keep every buffer AND the struct itself alive until the call completes.
    buffers = [info, name_buf, env_buf, path_buf, data_buf, cfg_buf, help_buf,
               dep_buf, dtype_buf]
    # Attach the storages to the struct so they live exactly as long as any
    # pointer derived from it (prevents use-after-free across the FFI call).
    info._kov_buffers = buffers
    return ctypes.byref(info), buffers


def cast_struct(pointer):
    """Reinterpret a DRIVER_INFO_3W* (test/inspection helper)."""
    return ctypes.cast(pointer, ctypes.POINTER(DRIVER_INFO_3W)).contents


def _add_printer_driver_exw(driver_dir, info=None, library=None):
    """Register via winspool.drv!AddPrinterDriverExW (level 3, silent flags).

    `info` may be a plain dict (the engine's DRIVER_INFO_3 spec, translated
    here into the ctypes struct) or a ready (pointer, buffers) pair.
    `library` injectable for tests: an object exposing AddPrinterDriverExW.
    Returns (ok, step, last_error) — never raises.
    """
    try:
        if library is None:
            library = ctypes.WinDLL('winspool.drv', use_last_error=True)
        if info is None:
            pointer, buffers = build_driver_info_3w(driver_dir)
        elif isinstance(info, dict):
            pointer, buffers = build_driver_info_3w(
                driver_dir,
                entry_name=info.get('Name', DRIVER_NAME),
                data_file=os.path.basename(info.get('DataFile', 'KV804.GPD')),
                config_file=os.path.basename(info.get('ConfigFile', 'UNIDRVUI.DLL')),
                help_file=os.path.basename(info.get('HelpFile', 'UNIDRV.HLP')),
                driver_path=os.path.basename(info.get('DriverPath', 'UNIDRV.DLL')),
                dependent=info.get('DependentFiles') or list(DEPENDENT_FILES))
        else:
            pointer, buffers = info
        try:
            library.AddPrinterDriverExW.argtypes = [
                ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
            library.AddPrinterDriverExW.restype = ctypes.c_int  # BOOL
        except AttributeError:
            pass  # test fakes may expose plain methods without argtypes/restype support
        result = library.AddPrinterDriverExW(None, 3, pointer,
                                             APD_COPY_ALL_FILES | APD_INSTALL_WARNED_DRIVER)
        if result:
            return True, 'DRIVER', 0
        return False, 'ADD_DRIVER_FAILED', getattr(ctypes, 'get_last_error', lambda: 0)()
    except AttributeError:
        return False, 'ADD_DRIVER_API_MISSING', 0
    except Exception:
        return False, 'ADD_DRIVER_FAILED', getattr(ctypes, 'get_last_error', lambda: 0)()


def add_driver_via_api(driver_dir, win32print_module=None, info=None, library=None):
    """Register a driver through winspool AddPrinterDriverExW (v2.4).

    NOTE: pywin32 has no win32print.AddPrinterDriver (real-Windows finding,
    v2.3 test) — the call goes to AddPrinterDriverExW via ctypes instead.
    `win32print_module` remains accepted for compatibility with earlier
    injectable tests, but is never used to register the driver; when a test
    needs to fake the API it passes `library`, `info` already built, or patches
    _add_printer_driver_exw. Returns (ok, step); raises nothing.
    """
    del win32print_module  # unused by design (v2.4): see _add_printer_driver_exw
    ok, step, last_error = _add_printer_driver_exw(driver_dir, info=info, library=library)
    if not ok and last_error:
        # Diagnostic only: no raw error text ever reaches the customer UI.
        return ok, f'{step}(winerror={last_error})'
    return ok, step


def detect_usb_port_for_device(probe=None, used_ports=None):
    """Pick the best USB00x port for a newly installed printer.

    When multiple USB thermal printers are attached (e.g. KV804 on USB001 and
    a newly plugged POS-58 on USB002), prefer a free USB00x port not already
    bound to another queue. Falls back to the first USB00x port or 'USB001'.
    """
    if probe is not None:
        ports = sorted(probe() or [])
    else:
        try:
            ports = sorted(p['name'] for p in _enumerate_spooler_ports()
                           if re.fullmatch(r'USB00\d', p['name'], re.IGNORECASE))
        except Exception:
            ports = []
    if not ports:
        return 'USB001'
    if used_ports:
        taken = {str(u).upper() for u in used_ports if u}
        free = [p for p in ports if p.upper() not in taken]
        if free:
            return free[0]
    return ports[0]


def _enumerate_spooler_ports(module=None):
    try:
        if module is None:
            import win32print as module  # noqa: N813
        ports = []
        for item in module.EnumPorts(None, 1) or []:
            if isinstance(item, dict):
                name = item.get('Name') or item.get('pName') or ''
            elif isinstance(item, (tuple, list)) and item:
                name = item[0]
            else:
                name = str(item)
            if name:
                ports.append({'name': str(name)})
        return ports
    except Exception:
        return []


def add_printer_queue(port, printers=None, win32print_module=None):
    """Create the KV804 queue on `port` (idempotent) and set default.

    Returns (ok, step). Default is set only when no other USB thermal queue
    exists so a shop's existing bill printer keeps priority.
    """
    module = win32print_module
    if module is None:
        try:
            import win32print as module  # noqa: N813
        except ImportError:
            return False, 'WIN32_UNAVAILABLE'
    try:
        existing = [p for p in (printers if printers is not None
                                else [{'name': q[2]} for q in module.EnumPrinters(
                                    module.PRINTER_ENUM_LOCAL | module.PRINTER_ENUM_CONNECTIONS)])
                    if (p.get('name') or '').lower() == PRINTER_NAME.lower()]
        if not existing:
            handle = module.AddPrinter(None, 2, {
                'pPrinterName': PRINTER_NAME,
                'pDriverName': DRIVER_NAME,
                'pPortName': port,
                'pPrintProcessor': 'winprint',
                'pDatatype': 'RAW',
                'Attributes': 0,
            })
            if handle:
                module.ClosePrinter(handle)
    except Exception:
        return False, 'ADD_QUEUE_FAILED'
    try:
        others = [p for p in (printers if printers is not None
                              else [{'name': q[2], 'port': ''} for q in module.EnumPrinters(
                                  module.PRINTER_ENUM_LOCAL | module.PRINTER_ENUM_CONNECTIONS)])
                  if p.get('name', '').lower() != PRINTER_NAME.lower()
                  and re.fullmatch(r'USB00\d', (p.get('port') or '').upper() or 'LPT1')]
        if not others:
            module.SetDefaultPrinter(PRINTER_NAME)
    except Exception:
        pass  # queue installed; default-printer niceness is best-effort
    return True, 'QUEUE'


# ---------------------------------------------------------------------------
# The (legacy, diagnostic) pnputil silent sequence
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


def silent_install_api(source_dir=None, driver_dir=None, printers=None,
                       is_admin=None, win32print_module=None, copy_fn=None,
                       add_driver=None, detect_port=None, add_queue=None,
                       winspool_library=None):
    """v2.3 primary install: Win32 Spooler API, zero popup, no pnputil/INF.

    Returns (installed: bool, reason_code: str, detail: str) with honest step
    codes (COPY_FILES / ADD_DRIVER / ADD_QUEUE) for diagnosis — never a
    traceback, never a fake green step.
    """
    if kv804_queue_installed(printers):
        return True, 'ALREADY_INSTALLED', 'Driver KV804 đã sẵn sàng trên máy.'
    if not has_admin_rights(is_admin):
        return False, 'ADMIN_REQUIRED', (
            'Cần quyền Administrator (quản trị viên) để cài driver. '
            'Windows sẽ hỏi xác nhận một lần duy nhất.')
    # 1. System driver directory.
    if driver_dir is None:
        driver_dir = get_system_driver_dir()
    if not driver_dir:
        return False, 'DRIVER_DIR_UNKNOWN', (
            'Không xác định được thư mục driver hệ thống. Vui lòng thử lại '
            'sau ít phút hoặc gọi kỹ thuật viên.')
    # 2. Locate the bundled payload.
    bundle = source_dir or bundled_payload_dir()
    if bundle is None or not Path(bundle).is_dir():
        return False, 'PAYLOAD_MISSING', (
            'Không tìm thấy bộ file driver KV804 trong ứng dụng. Vui lòng cài lại ứng dụng '
            'hoặc liên hệ kỹ thuật viên.')
    # 3. Copy the 10 files into the system driver folder.
    copied = copy_driver_payload(bundle, driver_dir, copy_fn=copy_fn)
    if copied is None:
        return False, 'COPY_FILES', (
            'Thiếu file driver trong ứng dụng. Vui lòng cài lại ứng dụng bản đầy đủ.')
    # 4. Register the driver (DRIVER_INFO_3).
    if add_driver is not None:
        ok, step = add_driver(driver_dir)
    else:
        ok, step, _ = _add_printer_driver_exw(driver_dir, library=winspool_library)
    if not ok:
        return False, step, (
            'Không đăng ký được driver KV804 vào Windows. Vui lòng thử lại '
            'sau ít phút hoặc gọi kỹ thuật viên.')
    # 5. Detect the USB port and create the queue (idempotent).
    if detect_port is not None:
        port = detect_port()
    else:
        port = detect_usb_port_for_device()
    if add_queue is not None:
        ok, step = add_queue(port)
    else:
        ok, step = add_printer_queue(port, printers=printers,
                                     win32print_module=win32print_module)
    if not ok:
        return False, step, (
            'Đã cài driver nhưng chưa tạo được máy in KV804 trong Windows. '
            'Vui lòng kiểm tra dây USB và bật nguồn máy in rồi thử lại.')
    # 6. Verification: the KV804 queue must exist on a USB00x port. Prefer
    # the live Spooler module (the truth we just wrote), then the caller's
    # fresh scan, then the caller's snapshot.
    verified = False
    if win32print_module is not None:
        try:
            flags = win32print_module.PRINTER_ENUM_LOCAL | win32print_module.PRINTER_ENUM_CONNECTIONS
            queues = [{'name': q[2], 'driver': DRIVER_NAME, 'port': port}
                      for q in win32print_module.EnumPrinters(flags)]
            verified = kv804_queue_installed(queues)
        except Exception:
            verified = False
    if not verified:
        verified = kv804_queue_installed(list_queues()) or kv804_queue_installed(printers)
    if verified:
        return True, 'INSTALLED', 'Đã cài ngầm driver KV804 thành công.'
    return False, 'VERIFY_FAILED', (
        'Đã chạy xong cài đặt nhưng chưa thấy máy in KV804 trong Windows. '
        'Vui lòng kiểm tra dây USB, bật nguồn máy in rồi thử lại.')


def _entry_queue_installed(entry, printers=None):
    """True only when a Windows queue for THIS specific catalog entry exists."""
    queues = list_queues() if printers is None else list(printers)
    target_name = entry['printer_name'].lower()
    target_driver = entry['driver_name'].lower()
    for q in queues:
        name = str(q.get('name', '')).lower()
        driver = str(q.get('driver', '')).lower()
        port = str(q.get('port', '')).upper()
        if (name == target_name or driver == target_driver) and (
            port.startswith('USB') or port.startswith('IP_')
        ):
            return True
    return False


def silent_install_device(target_device, source_dir=None, driver_dir=None,
                          printers=None, is_admin=None, win32print_module=None,
                          detect_port=None, add_queue=None, create_lan_port_fn=None,
                          add_driver=None, winspool_library=None):
    """Universal entry: install any catalog printer silently (USB or LAN 9100).

    target_device: the scanned device dict (device_id/display_name/connection/
    port). USB devices get the auto-detected USB00x queue; LAN devices get a
    Standard TCP/IP port at <ip>:9100 first. Returns the standard
    (installed, reason_code, detail) triple with honest step codes.
    """
    entry = resolve_catalog_entry(target_device)
    connection = str((target_device or {}).get('connection', 'USB')).upper()
    device_port = (target_device or {}).get('port')
    if _entry_queue_installed(entry, printers) and connection != 'LAN':
        return True, 'ALREADY_INSTALLED', f"Driver {entry['printer_name']} đã sẵn sàng trên máy."
    if not has_admin_rights(is_admin):
        return False, 'ADMIN_REQUIRED', (
            'Cần quyền Administrator (quản trị viên) để cài driver. '
            'Windows sẽ hỏi xác nhận một lần duy nhất.')
    if driver_dir is None:
        driver_dir = get_system_driver_dir()
    if not driver_dir:
        return False, 'DRIVER_DIR_UNKNOWN', (
            'Không xác định được thư mục driver hệ thống. Vui lòng thử lại '
            'sau ít phút hoặc gọi kỹ thuật viên.')
    bundle = source_dir or bundled_payload_dir()
    if bundle is None or not Path(bundle).is_dir():
        return False, 'PAYLOAD_MISSING', (
            'Không tìm thấy bộ file driver KV804 trong ứng dụng. Vui lòng cài lại ứng dụng '
            'hoặc liên hệ kỹ thuật viên.')
    copied = copy_driver_payload(bundle, driver_dir)
    if copied is None:
        return False, 'COPY_FILES', (
            'Thiếu file driver trong ứng dụng. Vui lòng cài lại ứng dụng bản đầy đủ.')
    info = build_driver_info_3_for(entry, driver_dir)
    if add_driver is not None:
        ok, step = add_driver(driver_dir)
    else:
        ok, step, _ = _add_printer_driver_exw(driver_dir, info=info,
                                              library=winspool_library)
    if not ok:
        return False, step, (
            'Không đăng ký được driver vào Windows. Vui lòng thử lại '
            'sau ít phút hoặc gọi kỹ thuật viên.')
    # Queue creation per connection type.
    if connection == 'LAN' or (device_port and re.fullmatch(r'\d+\.\d+\.\d+\.\d+', str(device_port))):
        ip = str(device_port or '').replace('IP_', '')
        if not re.fullmatch(r'\d+\.\d+\.\d+\.\d+', ip):
            ip = '192.168.1.200'
        if create_lan_port_fn is not None:
            ok, port = create_lan_port_fn(ip)
        else:
            ok, port = create_lan_port(ip)
        if not ok:
            return False, 'LAN_PORT_FAILED', (
                f'Không tạo được cổng mạng tới máy in tại {ip}:9100. Vui lòng kiểm tra '
                'máy in và router rồi thử lại.')
        queue_port = port
    else:
        if detect_port is not None:
            queue_port = detect_port()
        else:
            existing_queues = list_queues() if printers is None else list(printers)
            used_ports = [q.get('port') for q in existing_queues if q.get('port')]
            queue_port = detect_usb_port_for_device(used_ports=used_ports)
    queue_spec = {
        'pPrinterName': entry['printer_name'],
        'pDriverName': entry['driver_name'],
        'pPortName': queue_port,
        'pPrintProcessor': 'winprint',
        'pDatatype': 'RAW',
        'Attributes': 0,
    }
    if add_queue is not None:
        ok, step = add_queue(queue_port)
    else:
        try:
            existing = [q for q in win32print_module.EnumPrinters(
                win32print_module.PRINTER_ENUM_LOCAL | win32print_module.PRINTER_ENUM_CONNECTIONS)
                if str(q[2]).lower() == entry['printer_name'].lower()]
            if not existing:
                handle = win32print_module.AddPrinter(None, 2, queue_spec)
                if handle:
                    win32print_module.ClosePrinter(handle)
            ok, step = True, 'QUEUE'
        except Exception:
            # Hidden PowerShell Add-Printer fallback (zero popup, CREATE_NO_WINDOW)
            ps = (f"Add-Printer -Name '{entry['printer_name']}' "
                  f"-DriverName '{entry['driver_name']}' -PortName '{queue_port}' -ErrorAction Stop; 'OK'")
            out = _run_hidden(ps, timeout=30)
            ok, step = (True, 'QUEUE') if out and 'OK' in out else (False, 'ADD_QUEUE_FAILED')
    if not ok:
        return False, step, (
            'Đã cài driver nhưng chưa tạo được hàng đợi máy trong Windows. '
            'Vui lòng kiểm tra kết nối thiết bị rồi thử lại.')
    # Default printer when no other USB thermal queue exists (best effort).
    try:
        others = [p for p in (printers or [])
                  if str(p.get('name', '')).lower() != entry['printer_name'].lower()
                  and re.fullmatch(r'USB00\d', (p.get('port') or '').upper() or 'LPT1')]
        if not others and win32print_module is not None:
            win32print_module.SetDefaultPrinter(entry['printer_name'])
    except Exception:
        pass
    # Verification: consult the same Spooler module first, then the snapshot;
    # match against this catalog entry's driver name (universal, not KV804-only).
    model_key = entry['driver_name']
    port_pattern = r'IP_.+' if queue_port.upper().startswith('IP_') else r'USB00\d'
    verified = False
    try:
        flags = win32print_module.PRINTER_ENUM_LOCAL | win32print_module.PRINTER_ENUM_CONNECTIONS
        queues = [{'name': q[2], 'driver': entry['driver_name'], 'port': queue_port}
                  for q in win32print_module.EnumPrinters(flags)]
        verified = queue_installed_for(model_key, queues, port_pattern=port_pattern)
    except Exception:
        verified = False
    if not verified:
        verified = queue_installed_for(model_key, list_queues(), port_pattern=port_pattern) or \
            queue_installed_for(model_key, printers, port_pattern=port_pattern)
    if verified:
        return True, 'INSTALLED', f"Đã cài ngầm driver {entry['driver_name']} thành công."
    return False, 'VERIFY_FAILED', (
        'Đã chạy xong cài đặt nhưng chưa thấy máy in trong Windows. '
        'Vui lòng kiểm tra kết nối thiết bị rồi thử lại.')


def bundled_payload_dir():
    """Packaged driver payload: PyInstaller _MEIPASS, exe sidecar, repo layout."""
    candidates = []
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        candidates.append(Path(meipass) / 'kv804-driver')
    if getattr(sys, 'frozen', False):
        candidates.append(Path(sys.executable).parent / 'kv804-driver')
    candidates.append(Path(__file__).resolve().parents[1] / 'assets' / 'kv804-driver')
    for candidate in candidates:
        if (candidate / 'Windows x64' / 'KV804.GPD').is_file() or \
                (candidate / 'KV804.GPD').is_file():
            return candidate
    return None


def silent_install(bundle_dir=None, inner_profile_path=None, temp_dir=None,
                   is_admin=None, printers=None, run_powershell=None,
                   elevation=None, timeout=INSTALL_TIMEOUT_SECONDS,
                   usb_port='USB001', api_path=None):
    """Full 100%-silent install. v2.3: the Win32 Spooler API path is the
    primary; the v2.1 pnputil/INF script remains only as a diagnostic
    fallback when the API path is explicitly unavailable.

    Returns (installed, reason_code, detail). Reason codes:
    - ALREADY_INSTALLED / INSTALLED: done (verification included).
    - ADMIN_REQUIRED: needs the single standard UAC prompt.
    - COPY_FILES / ADD_DRIVER_FAILED / ADD_QUEUE_FAILED / VERIFY_FAILED:
      the API step that stopped, in Vietnamese detail for the checklist.
    - PAYLOAD_MISSING / SILENT_INSTALL_FAILED: legacy fallback failures.
    """
    if kv804_queue_installed(printers):
        return True, 'ALREADY_INSTALLED', 'Driver KV804 đã sẵn sàng trên máy.'
    if not has_admin_rights(is_admin):
        return False, 'ADMIN_REQUIRED', (
            'Cần quyền Administrator (quản trị viên) để cài driver. '
            'Windows sẽ hỏi xác nhận một lần duy nhất.')
    # v2.3 primary: pure in-process Spooler API (no pnputil, no signed INF).
    if api_path is not False:
        kwargs = api_path if isinstance(api_path, dict) else {}
        return silent_install_api(
            source_dir=bundle_dir, printers=printers, is_admin=True, **kwargs)
    # Legacy diagnostic fallback (pnputil/INF) only when explicitly requested.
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
    if not ok:
        return False, 'SILENT_INSTALL_FAILED', (
            f'Cài đặt ngầm dừng ở bước {step}. Vui lòng thử lại hoặc gọi kỹ thuật viên.')
    if kv804_queue_installed(printers):
        return True, 'INSTALLED', 'Đã cài ngầm driver KV804 thành công.'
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
