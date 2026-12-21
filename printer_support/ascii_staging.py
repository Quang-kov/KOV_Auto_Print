"""ASCII-safe staging for the KV804 driver installer.

The native installer (POS Printer Driver V8.204.exe) aborts inside the
Windows loader when its own path contains non-ASCII characters - observed as
WORKER_ERROR after ~32ms when the repo lives under a Vietnamese path such as
"D:\\KOV\\Dự án _RPA\\...". Fix: before launching, copy the installer plus its
verified payload tree into a pure-ASCII directory under %TEMP%
(kov_driver_install) and run it from there. Hashes are verified before and
after so the staged copy is byte-identical to the packaged payload.
"""
import os
import re
import shutil
from pathlib import Path

ASCII_ROOT_NAME = 'kov_driver_install'


def needs_ascii_staging(path):
    """True when the path (or any parent) is outside plain ASCII."""
    try:
        str(Path(path).resolve()).encode('ascii')
        return False
    except (UnicodeEncodeError, OSError, ValueError):
        return True


def ascii_temp_root(temp_dir=None):
    import tempfile
    candidates = [temp_dir, os.environ.get('TEMP'), os.environ.get('TMP'),
                  tempfile.gettempdir()]
    root = None
    for base in candidates:
        if not base:
            continue
        try:
            root = Path(base) / ASCII_ROOT_NAME
            root.mkdir(parents=True, exist_ok=True)
            str(root).encode('ascii')
            break
        except (OSError, UnicodeEncodeError):
            root = None
    if root is None:
        raise OSError('NO_ASCII_STAGING_DIRECTORY')
    return root


def stage_driver_payload(exe_path, profile, temp_dir=None):
    """Copy installer + every payload file to an ASCII-safe staging directory.

    Returns the staged exe path. Every staged file is verified byte-identical
    to the source after copy; any mismatch or unreadable file aborts staging
    (the caller then reports DRIVER_PAYLOAD_MISSING instead of a 32ms crash).
    """
    exe = Path(exe_path).resolve(strict=True)
    root = ascii_temp_root(temp_dir)
    staging = root / re.sub(r'[^A-Za-z0-9_.-]+', '_', exe.name)
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    staged_exe = staging / exe.name
    shutil.copy2(exe, staged_exe)
    if _sha256(staged_exe) != _sha256(exe):
        raise OSError('STAGED_EXE_HASH_MISMATCH')
    for item in profile['payload_files']:
        relative = Path(item['relative_path'])
        source = (exe.parent / relative).resolve(strict=True)
        if not source.is_relative_to(exe.parent):
            raise OSError('PAYLOAD_OUTSIDE_INSTALL_DIRECTORY')
        target = staging / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if _sha256(target) != _sha256(source):
            raise OSError('STAGED_PAYLOAD_HASH_MISMATCH:' + relative.name)
    # The staged path must be pure ASCII; otherwise staging achieved nothing.
    str(staged_exe).encode('ascii')
    return staged_exe


def _sha256(path):
    import hashlib
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()
