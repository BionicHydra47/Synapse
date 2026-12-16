"""Windows wake event and lifetime of the manually started process."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4
import _winapi

from .model import Stop


kernel = ctypes.WinDLL('kernel32', use_last_error=True)
kernel.CreateEventW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
kernel.CreateEventW.restype = wintypes.HANDLE
kernel.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
kernel.OpenEventW.restype = wintypes.HANDLE
kernel.SetEvent.argtypes = (wintypes.HANDLE,)
kernel.SetEvent.restype = wintypes.BOOL
MODIFY_EVENT = 2


@contextmanager
def wake_event():
    name = 'Local\\Synapse-' + uuid4().hex
    handle = kernel.CreateEventW(None, False, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield name, handle
    finally:
        _winapi.CloseHandle(handle)


def alive(db, *, wake=False):
    """A fresh event is held only by this worker. A recycled PID is not proof."""
    worker = db.get('worker')
    if not worker or worker['state'] == 'exited':
        return False
    return event_open(worker['event'], wake=wake)


def event_open(name, *, wake=False):
    if not name:
        return False
    handle = kernel.OpenEventW(MODIFY_EVENT, False, name)
    if not handle:
        return False
    try:
        if wake and not kernel.SetEvent(handle):
            raise ctypes.WinError(ctypes.get_last_error())
        return True
    finally:
        _winapi.CloseHandle(handle)


@contextmanager
def turn(app):
    # The kernel drops the handle on interruption, so stale owners cannot block future jobs.
    name = None
    try:
        with wake_event() as (name, _):
            yield name
    finally:
        if name:
            with app.session() as db:
                if db.get('turn') == name:
                    alive(db, wake=True)


def status(db):
    info = dict(db.get('worker', {'state': 'offline'}), alive=alive(db), held=db.get('held', False))
    info.pop('event', None)
    if not info['alive'] and info['state'] in ('running', 'exiting'):
        info['state'] = 'interrupted'
    return info


def launch(app, replay):
    if replay is None and (app.send is not None or app.credits_off is not True):
        raise Stop('no_request_permission')
    with app.session() as db:
        app.authorize(db)
        if alive(db):
            raise Stop('worker_already_running')
    args = [sys.executable, '-I', '-S', '-B', Path(__file__).resolve().parent, app.root, 'serve']
    args.extend(['--replay', replay.resolve()] if replay else ['--credits-off'])
    child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=subprocess.DETACHED_PROCESS)
    deadline = time.monotonic() + 10
    while child.poll() is None and time.monotonic() < deadline:
        info = app.status()['worker']
        if info.get('pid') == child.pid and info['alive']:
            return info
        time.sleep(.05)
    raise Stop('worker_not_started')


def _start_context(db):
    # A complete desktop exit pauses unclaimed work even before there is a worker to signal.
    pending = any(item['background'] and 'owner' not in item and db['tasks'][key]['state'] == 'active'
                  for key, item in db.get('schedules', {}).items())
    return db.get('workspace'), db.get('grant'), db.get('scope', {}).get('binding'), db.get('worker'), pending


def _register(app, name):
    # Five short waits at most. Count lock acquisition and authorization time
    # against the retry window too, well inside the desktop launcher's 8 seconds.
    previous = None
    deadline = time.monotonic() + .5
    for attempt in range(6):
        retry = None
        try:
            with app.session(save=True) as db:
                if alive(db):
                    raise Stop('worker_already_running')
                if previous is not None:
                    if time.monotonic() >= deadline:
                        raise Stop('connection_busy')
                    if previous != _start_context(db):
                        raise Stop('superseded')
                try:
                    app.authorize(db)
                except Stop as exc:
                    if str(exc) == 'connection_busy' and attempt < 5:
                        retry = _start_context(db)
                    raise  # Abort the session without saving or holding the lock while asleep.
                if attempt and time.monotonic() >= deadline:
                    raise Stop('connection_busy')
                db['worker'] = dict(pid=os.getpid(), event=name, state='running',
                                    started=app.now(), wakeups=0, waited=0., requests=0)
            return
        except Stop:
            if retry is None or time.monotonic() + .025 >= deadline:
                raise
            previous = retry
            time.sleep(.025)
            if time.monotonic() >= deadline:
                raise


def serve(runner):
    app = runner.app
    with wake_event() as (name, handle):
        _register(app, name)
        try:
            runner.recover()
            while True:
                runner.tick()
                with app.session() as db:
                    if db['worker']['state'] == 'exiting':
                        break
                    delay = runner.next_delay(db)
                start = time.monotonic()
                _winapi.WaitForSingleObject(handle, max(1, int(delay * 1000)))
                elapsed = time.monotonic() - start
                with app.session(save=True) as db:
                    db['worker']['waited'] += round(elapsed, 4)
                    db['worker']['wakeups'] += 1
                    if db['worker']['state'] == 'exiting':
                        break
        finally:
            with app.session(save=True) as db:
                db['worker'].update(state='exited', stopped=app.now())


def invalidate_background(db):
    if any(s.get('owner') == db['sequence'] and s['trigger'] == 'heartbeat'
           for s in db.get('schedules', {}).values()):
        db['sequence'] += 1


def shutdown(app, confirm):
    with app.session(save=confirm) as db:
        result = dict(warning='未保存的输入不会留存。已保存的任务保留，退出后不再派发。'
                              '已发出的操作须等回执或另行查账。确认退出请加 --confirm。',
                      unfinished=[k for k, t in db['tasks'].items() if t['state'] in ('active', 'paused')])
        if confirm and alive(db):
            db['worker']['state'] = 'exiting'
            invalidate_background(db)
            alive(db, wake=True)
            return dict(state='exiting', message='已要求退出。用 status 核实进程退出。')
        return result
