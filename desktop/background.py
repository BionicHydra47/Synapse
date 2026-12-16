"""Turn a local time expression into a one-shot preview. Run the real Heartbeat."""
from datetime import datetime, timedelta
from pathlib import Path
import re
import subprocess
import sys
import time
import _winapi

from runtime import Stop, worker
from runtime.conventions import split_rule
from runtime.intent import current_work, dispatch_time, discussion, instructions


def number(word):
    if word.isdigit():
        return int(word)
    if word == '半':
        return 30
    if '十' in word:
        left, right = word.split('十', 1)
        return number(left or '一')*10 + number(right or '零')
    return '零一二三四五六七八九'.index(word.replace('两','二'))


def preview(args):
    if 'due' in args or 'until' in args:
        return
    _, work = split_rule(args['text'])
    request = current_work(work)
    if discussion(request):
        return
    text = instructions(request)
    match = dispatch_time(text)
    if not match:
        if re.search(r'定时|到点|排期|后台执行', text) and re.search(r'请|安排|写|整理', text):
            raise Stop('invalid_window')
        return
    now = datetime.now().astimezone()
    if match['count']:
        count = .5 if match['count'] == '半' else number(match['count'])
        due = now + timedelta(seconds=count * {'秒': 1, '分钟': 60, '小时': 3600}[match['unit']])
    else:
        day, part, hours, minutes = match.group('day', 'part', 'hour', 'minute')
        try:
            hour = number(hours)
            minute = number((minutes or '0').rstrip('分'))
            pm = day in ('明晚','今晚') or part in ('下午','晚上','中午')
            if pm and hour < 12:
                hour += 12
            if part == '凌晨' and hour == 12:
                hour = 0
            delta = 2 if day == '后天' else int(bool(day and day.startswith('明')))
            due = (now+timedelta(days=delta)).replace(hour=hour,minute=minute,second=0,microsecond=0)
        except ValueError:
            raise Stop('invalid_window')
    args.update(due=due.isoformat(),until=(due+timedelta(hours=1)).isoformat())


def pending(app):
    with app.session() as db:
        return pending_tasks(db)


def pending_tasks(db):
    summary = []
    for key, item in db.get('schedules', {}).items():
        task = db['tasks'][key]
        if ('owner' not in item and task['state'] in ('active','paused')
                and item['background'] and task.get('thread')):
            summary.append(dict(thread=task['thread'], task=key, goal=task['goal'],
                                due=item['due'], until=item['until'], state=task['state']))
    return summary


def launch(app, mode, root):
    info = app.status()['worker']
    if info['alive']:
        return info
    args = [sys.executable,'-I','-S','-B','-X','utf8',Path(__file__).resolve().parent,'--worker',mode]
    if mode == 'simulation':
        args.append(root)
    child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=subprocess.DETACHED_PROCESS)
    deadline = time.monotonic()+8
    while child.poll() is None and time.monotonic() < deadline:
        info = app.status()['worker']
        if info.get('pid') == child.pid and info['alive']:
            return info
        time.sleep(.05)
    raise Stop('worker_not_started')


def finish(app):
    info = shutdown(app)
    # A future worker may be launched for a different, newly approved job.
    # Fence unclaimed schedules so that launch cannot implicitly resume these.
    with app.session(save=True) as db:
        for key, item in db.get('schedules', {}).items():
            task = db['tasks'][key]
            if 'owner' not in item and item['background'] and task['state']=='active':
                app.apply_control(db,key,'pause')
                task['next'] = '完整退出时已暂停，核对原排期后可明确继续。'
    return info


def shutdown(app):
    # Read the event-backed worker identity and open the process before signalling it.
    info = app.status()['worker']
    if not info['alive']:
        return info
    handle = _winapi.OpenProcess(0x100000, False, info['pid'])
    try:
        worker.shutdown(app,True)
        if _winapi.WaitForSingleObject(handle,6000) != 0:
            raise Stop('worker_exiting')
        after = app.status()['worker']
        if after['alive'] or after['state'] != 'exited':
            raise Stop('worker_exiting')
        return after
    finally:
        _winapi.CloseHandle(handle)
