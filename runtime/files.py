"""Only individually granted, plain files in the two workspace folders."""
from ctypes import WinDLL, WinError, get_last_error, wintypes
from hashlib import sha256
import msvcrt
import os
from pathlib import Path, PureWindowsPath
import re
import time
from uuid import uuid4

from .model import Stop


# LockFile distinguishes contention from access denied. The CRT reports both as EACCES.
kernel = WinDLL('kernel32', use_last_error=True)
kernel.LockFile.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
kernel.LockFile.restype = wintypes.BOOL
ERROR_LOCK_VIOLATION = 33


def lock_workspace(lock):
    """Exclusively lock byte zero until the caller closes the workspace file."""
    handle = msvcrt.get_osfhandle(lock.fileno())
    deadline = time.monotonic() + 10
    while not kernel.LockFile(handle, 0, 0, 1, 0):
        error = get_last_error()
        if error != ERROR_LOCK_VIOLATION:
            raise WinError(error)
        time.sleep(.005)
        if time.monotonic() >= deadline:
            raise Stop('workspace_lock_timeout')


def ordinary(path):
    if path.is_symlink() or path.is_junction() or (path.is_file() and path.stat().st_nlink > 1):
        raise Stop('unsafe_link')
    return path


def resolve(root, name, folder):
    if not isinstance(name, str) or not re.fullmatch(folder + r'/[^<>:"\\|?*/\x00-\x1f]+', name):
        raise Stop('invalid_target')
    if name.endswith(('.', ' ')) or PureWindowsPath(name).is_reserved():
        raise Stop('invalid_target')
    ordinary(root / folder)
    path = ordinary(root / name)
    if path.exists() and not path.is_file():
        raise Stop('invalid_target')
    return path


def digest(data):
    return sha256(data).hexdigest()


def read_bytes(path):
    with ordinary(path).open('rb') as f:
        data = f.read(65537)
    if len(data) > 65536:
        raise Stop('sample_too_large')
    return data


def fingerprint(path):
    return digest(read_bytes(path)) if ordinary(path).exists() else None


def write_file(action, path, content):
    """Publish a complete UTF-8 file. Never replace an unrecognized work product."""
    tmp = path.with_name('.write-' + action['id'])
    with tmp.open('xb') as out:
        out.write(content)
        out.flush()
        os.fsync(out.fileno())
    if fingerprint(path) != action['previous']:
        raise Stop('artifact_changed')
    if action['previous'] is None:
        os.rename(tmp, path)  # Windows fails if the destination has appeared.
    else:
        os.replace(tmp, path)
