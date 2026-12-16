"""Drive a dedicated B04 handshake window by PID. Never sends keys to the foreground desktop."""
import ctypes as ct
from ctypes import wintypes as wt
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

user = ct.WinDLL('user32')
Callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user.EnumWindows.argtypes = (Callback, wt.LPARAM)
user.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
user.IsWindowVisible.argtypes = (wt.HWND,)
user.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
kernel = ct.WinDLL('kernel32')
kernel.OpenProcess.restype = wt.HANDLE
kernel.CloseHandle.argtypes = (wt.HANDLE,)

def visible(pid):
    handles = []
    def found(hwnd, _):
        owner = wt.DWORD()
        user.GetWindowThreadProcessId(hwnd, ct.byref(owner))
        if owner.value == pid and user.IsWindowVisible(hwnd):
            handles.append(hwnd)
        return True
    user.EnumWindows(Callback(found), 0)
    return handles

def wait(condition, child):
    for _ in range(200):
        if condition():
            return
        if child.poll() is not None:
            raise AssertionError(('exited before ready', child.returncode))
        time.sleep(.1)
    raise TimeoutError(('window did not respond', child.pid, visible(child.pid)))

def stopped(info):
    with socket.socket() as probe:
        probe.settimeout(2)
        assert probe.connect_ex(('127.0.0.1', info['port'])) != 0, 'service still listening'
    process = kernel.OpenProcess(0x100000, False, info['pid'])
    if process:
        kernel.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
        assert kernel.WaitForSingleObject(process, 500) == 0, 'service still running'
        kernel.CloseHandle(process)

evidence, root = [Path(x).resolve() for x in sys.argv[1:]]
root.mkdir()
app = evidence / '专用 安装'
version = app / 'versions' / (app / 'current').read_text().strip()
assert json.loads((version / 'build.json').read_bytes())['fixture']
command = [app / 'Synapse.exe', '--simulation', root]
child = subprocess.Popen(command)
ready = root / 'ready-1.json'
wait(ready.is_file, child)
info = json.loads(ready.read_bytes())
print('window', child.pid, 'service', info, flush=True)
assert Path(info['python']) == version / 'python/python.exe'
assert 'Edg/' in info['ua'] or 'Chrome/' in info['ua']
assert visible(child.pid) and not visible(info['pid'])
subprocess.run(command, check=True, timeout=10)
assert not (root / 'ready-2.json').exists()
attempt = subprocess.run([evidence / '发行 甲/SynapseSetup.exe', '--install', app],
                         capture_output=True, timeout=10)
assert attempt.returncode != 0, 'installation allowed while running'
assert user.PostMessageW(visible(child.pid)[0], 0x10, 0, 0)
wait((root / 'close-denied').is_file, child)
time.sleep(.5)
assert child.poll() is None and visible(child.pid), 'unsaved draft closed the window'
assert user.PostMessageW(visible(child.pid)[0], 0x10, 0, 0)
assert child.wait(20) == 0
stopped(info)
print('duplicate avoided, closed window and listener', flush=True)
second = subprocess.Popen(command)
wait((root / 'ready-2.json').is_file, second)
assert second.wait(20) == 0
stopped(json.loads((root / 'ready-2.json').read_bytes()))
print('same-root reopen and service-initiated exit stopped listener', flush=True)
