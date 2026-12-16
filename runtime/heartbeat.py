"""One-shot schedules. Only the existing Runtime executes a claimed task."""
from contextlib import suppress
from datetime import datetime
import json

from .model import GUIDE, Stop
from . import worker


def instant(value):
    try:
        when = datetime.fromisoformat(value)
        if when.tzinfo is not None:
            return when.timestamp()
    except (ValueError, TypeError, OverflowError):
        pass
    raise Stop('invalid_window')


def wait_reason(db, key, now, *, background, recovering=False):
    item = db['schedules'][key]
    task = db['tasks'][key]
    if task['state'] != 'active' or (task.get('pending') and not recovering):
        return task['next']
    if item['grant'] != db.get('grant'):
        return '原授权已替换，请核对本次权限'
    if item['revision'] != task['revision']:
        return '任务已变更，等待明确继续'
    budget = db['remaining']
    if (not recovering and not budget['requests']) or not budget['tools'] or now >= budget['expires']:
        return '预算或时限已用尽，等待重新授权'
    if now < instant(item['due']):
        return '等待到期 ' + item['due']
    if now >= instant(item['until']):
        return '到期任务已过期，请核实时效'
    if worker.event_open(db.get('turn')):
        return '有其他任务正在执行'
    if background and db.get('held'):
        return '后台已暂停，等待恢复'
    if background and db.get('worker', {}).get('state') == 'exiting':
        return '后台正在退出'
    if background and not item['background']:
        return '只允许前台执行'
    return None


class Heartbeat:
    def __init__(self, app):
        self.app = app

    def schedule(self, text, *, source, target, checks, due, until, background=False):
        if instant(due) >= instant(until):
            raise Stop('invalid_window')
        with self.app.session(save=True) as db:
            task = self.app.start(db, text, source, target, checks)
            return self.register(db, task, due, until, background)

    def register(self, db, task, due, until, background):
        schedules = db.setdefault('schedules', {})
        # Supersede only this task's current claim before discarding its owner.
        if schedules.get(task['id'], {}).get('owner') == db['sequence']:
            db['sequence'] += 1
        schedules[task['id']] = dict(
            due=due, until=until, background=background, revision=task['revision'], grant=db.get('grant'))
        task['next'] = '等待到期 ' + due
        event = self.app.event(db, 'schedule', task, task['target'], task['next'], until=until,
                               background=background)
        event['result'] = 'accepted'
        # Identical terms can be registered again while a candidate is waiting to be claimed.
        schedules[task['id']]['registration'] = event['id']
        worker.alive(db, wake=True)
        return task['id']

    class _Replay(Exception):
        """Leave the write session without replacing even an unchanged workspace."""

    def hold(self, value, *, request_id=None, receipt=None):
        with suppress(self._Replay), self.app.session(save=True) as db:
            if request_id is not None:
                receipts = db.setdefault('background_receipts', {})
                if request_id in receipts:
                    if receipts[request_id] != receipt:
                        raise Stop('id_conflict')
                    raise self._Replay
                receipts[request_id] = receipt
            db['held'] = value
            if value:
                worker.invalidate_background(db)
            self.app.event(db, 'hold' if value else 'release', None, None, '用户控制后台')['result'] = 'accepted'
            worker.alive(db, wake=True)

    def next_delay(self, db):
        now = self.app.now()
        # Recheck the wall clock after sleep, even if the PC was suspended.
        waits = [30.]
        for key, item in db.get('schedules', {}).items():
            if 'owner' not in item and item['background'] and db['tasks'][key]['state'] == 'active':
                delay = instant(item['due']) - now
                if delay > 0 or not wait_reason(db, key, now, background=True):
                    waits.append(max(0, delay))
        return min(waits)

    def recover(self):
        """At startup, query uncertain writes once. Recovery never sends model requests."""
        with self.app.session() as db:
            pending = [key for key, item in db.get('schedules', {}).items()
                       if item.get('trigger') == 'heartbeat' and db['tasks'][key].get('pending')
                       and item['grant'] == db.get('grant') and not db.get('held')]
        for key in pending:
            try:
                self.app.reconcile(key, background=True)
            except (Stop, OSError):
                continue  # keep the original pending ID

    def tick(self):
        with self.app.session() as db:
            candidates = [(key, item) for key, item in db.get('schedules', {}).items()
                          if 'owner' not in item and not wait_reason(db, key, self.app.now(), background=True)]
        for key, item in candidates:
            self.dispatch(key, background=True, expected=item)

    def dispatch(self, key, *, background=False, expected=None):
        with worker.turn(self.app) as owner:
            return self._dispatch(key, background, owner, expected)

    def _dispatch(self, key, background, owner, expected):
        with self.app.session(save=True) as db:
            item = db.get('schedules', {}).get(key)
            # Only a fresh tick may pick up a replacement, even when it is already due.
            if expected is not None and item != expected:
                return
            if not item:
                raise Stop('unknown_schedule')
            task = db['tasks'][key]
            reason = wait_reason(db, key, self.app.now(), background=background)
            if 'owner' in item or reason:
                return reason or '到期动作已领取'
            db['turn'] = owner
            db['sequence'] += 1
            seq = db['sequence']
            item.update(owner=seq, trigger='heartbeat' if background else 'foreground')
            task['next'] = '到期，核对当前任务后执行'
            self.app.event(db, 'claim', task, task['target'], task['next'])['result'] = 'accepted'
            current = {field: task[field] for field in ('id', 'revision', 'goal', 'source', 'target', 'checks')}
        if task.get('thread'):
            from .beta import task_context, work_inputs
            inputs = work_inputs(task, task_context(db, task))
        else:
            inputs = [dict(role='developer', content=GUIDE),
                      dict(role='user', content='当前获准的委托。' + json.dumps(current, ensure_ascii=False))]
        reason = None
        try:
            result = self.app.run(seq, inputs, task['goal'], key)
        except (Stop, OSError) as exc:
            result = reason = str(exc) if isinstance(exc, Stop) else 'io_interrupted'
        with self.app.session(save=True) as db:
            schedule = db.get('schedules', {}).get(key)
            # A foreground approval may have cancelled or replaced this claim during run().
            if schedule is None or schedule.get('owner') != seq:
                return result
            task = db['tasks'][key]
            if reason:
                schedule['reason'] = reason
            if (task['state'] == 'active' and not task.get('pending') and task['revision'] == item['revision']
                    and self.app.owns_turn(db, seq, key) and db.get('grant') == item['grant']):
                if reason and task.get('thread'):
                    task.update(state='paused', next='本轮中断，请核对后继续')
                elif reason:
                    task['next'] = '本轮中断，先核对再继续 · ' + reason
                elif self.app.stale(db, seq, key):
                    task['next'] = '任务或授权已过期，请核实时效'
                else:
                    task['next'] = '尚未交付，等待补充或继续 · ' + result[:300]
        return result
