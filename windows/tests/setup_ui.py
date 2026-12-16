"""Set only the installer-owned path control, then click its install button without sending global input."""
import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import subprocess
import sys
from time import sleep

user = ct.WinDLL('user32')
Callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user.EnumWindows.argtypes = (Callback, wt.LPARAM)
user.EnumChildWindows.argtypes = (wt.HWND, Callback, wt.LPARAM)
user.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
user.IsWindowVisible.argtypes = (wt.HWND,)
user.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ct.c_int)
user.SendMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPWSTR)
user.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
exe, target = [Path(x).resolve() for x in sys.argv[1:]]
assert not target.exists()
child = subprocess.Popen([exe])

def controls(parent=None):
    result = {}
    def inspect(handle, _):
        pid = wt.DWORD()
        user.GetWindowThreadProcessId(handle, ct.byref(pid))
        if pid.value == child.pid and user.IsWindowVisible(handle):
            name = ct.create_unicode_buffer(128)
            text = ct.create_unicode_buffer(512)
            user.GetClassNameW(handle, name, len(name))
            user.SendMessageW(handle, 13, len(text), text)
            result[handle] = name.value, text.value
        return True

    if parent:
        user.EnumChildWindows(parent, Callback(inspect), 0)
    else:
        user.EnumWindows(Callback(inspect), 0)
    return result

for _ in range(120):
    assert child.poll() is None, 'no interactive installer'
    found = [h for h, (name, title) in controls().items() if 'Synapse' in title]
    if found:
        break
    sleep(.1)
assert len(found) == 1
form = found[0]
try:
    sleep(.3)
    items = controls(form)
    edit, = [h for h, (kind, _) in items.items() if 'EDIT' in kind.upper()]
    install, = [h for h, (_, text) in items.items() if text == '安装或修复']
    assert user.SendMessageW(edit, 12, 0, str(target))
    assert controls(form)[edit][1] == str(target)
    assert user.PostMessageW(install, 0xf5, 0, 0)
    for _ in range(500):
        if any('已安装' in s for _, s in controls(form).values()):
            break
        sleep(.1)
    assert (target / 'Synapse.exe').is_file() and (target / 'current').is_file(), controls(form)
    print('interactive install', target, 'installer PID', child.pid)
finally:
    user.PostMessageW(form, 0x10, 0, 0)
    assert child.wait(timeout=8) == 0
