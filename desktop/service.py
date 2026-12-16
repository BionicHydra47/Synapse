"""Project the Runtime into a small, per-conversation desktop API."""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
import re
import msvcrt
import os
import time
from pathlib import Path
from threading import RLock, Event, Thread
from uuid import uuid4

from runtime import Runtime, Stop, conventions, unified, worker, write_file
from channel import INVALID_REFRESH
from connection import dpapi
from runtime.beta import invoke, prepare_workspace, reconcile_reply, state as workspace_state
from runtime.files import ordinary, read_bytes, resolve
from runtime.heartbeat import instant
from . import simulation, background
from .account import Connection


MESSAGES = {
    'stale_draft': '草稿有较新版本，保留了本次输入。请核对后重新保存。',
    'id_conflict': '这条请求的内容变了，请重新操作。',
    'unsaved': '尚未确认所有草稿均已存好，窗口会继续打开。',
    'interrupted': '上次工作意外中断。先核对任务和成果，没有自动重发。',
    'stale_revision': '要求已经更新，请核对新版本。',
    'stale_proposal': '许可或委托已变化。请核对新预览后确认。',
    'superseded': '已有新要求，较早的回复不会覆盖当前进度。',
    'outside_scope': '这个会话无权执行该操作，请核对任务与许可。',
    'invalid_material': '仅支持选中的 UTF-8 纯文本、Markdown 或 CSV，不接受文件路径。',
    'sample_too_large': '单份材料须在 64 KiB 以内。请缩小后再补充，原委托仍保留。',
    'artifact_changed': '成果缺失或已被外部改动，请先核对文件。',
    'source_changed': '材料已变化，请重新选择并检查授权。',
    'rate_limit_exceeded': '套餐请求受限，未自动重试。请稍后核对额度并重新授权。',
    'insufficient_quota': '可用额度不足，保留进度。请核对额度后再继续。',
    'budget_exhausted': '本地上限已到。请核对进度，再明确继续和补授权。',
    'no_plan_permission': '请先连接 ChatGPT 并确认套餐许可。委托仍在本机。',
    **dict.fromkeys(('http_401', 'invalid_token'),
                    'ChatGPT 未接受当前登录，未自动重发。请在“连接与用量”核对账号，必要时断开后重新连接。'),
    **dict.fromkeys(INVALID_REFRESH, '原连接已失效。请本人重新连接 ChatGPT，再核对进度。'),
    **dict.fromkeys(('invalid_token_response', 'invalid_refresh_response'),
                    '未收到完整的连接许可。请本人重新连接 ChatGPT。'),
    'no_request_permission': '请核实当前连接、授权和应用点数关闭状态。',
    'cost_boundary_required': '请先在 ChatGPT 的用量设置中核实应用点数开关已关闭。',
    'connection_busy': '连接仍在使用，请先停止请求，再核对账号状态。',
    'network_interrupted': '网络中断，未自动重试。请核对连接和当前进度。',
    'login_timeout': '等待登录超时，需要时请重新连接。',
    'access_denied': '本次登录已取消或未授权。',
    'invalid_window': '请确认一次性的开始和截止时间，包括时区。开始时间须在未来。',
    'worker_not_started': '排期已登记，但没有确认后台启动。请查看后台状态。',
    'worker_exiting': '后台正在退出，请等已发出的操作返回后再核对。',
    'busy': '前台还在工作，请先停止或等它结束。',
    'invalid_request': '请求格式不正确，请检查内容和文件大小。',
    'invalid_requests': '请求上限须为正整数，且不能超过这次预览的次数。',
    'forbidden': '页面授权已失效，请重新打开窗口。',
    'invalid_project': '找不到这个项目，请刷新项目列表。',
    'invalid_project_name': '请输入项目名称。',
    'duplicate_project_name': '已有同名项目，请换一个名称。',
    'invalid_thread': '找不到这个会话，请重新选择。',
    'already_running': '这个工作区已在使用中。',
    'workspace_lock_timeout': '等待工作区解锁超时，请稍后核对进度再操作。',
    'invalid_root': '模拟模式需要独立的空目录，或此前使用的同一个模拟目录。',
    'local_io_failure': '本机读写失败，请检查文件权限和剩余空间。'
}


def failure(exc):
    if isinstance(exc, Stop):
        code = str(exc)
        if code == 'unsaved_result':
            # The window clears its unsaved warning after the page confirms recovery.
            return dict(ok=False, code='unsaved', message='工作结果尚未保存，窗口会继续打开。')
    else:
        code = 'local_io_failure' if isinstance(exc, OSError) else 'invalid_request'
    return dict(ok=False, code=code, message=MESSAGES.get(code, '未能完成。请核对当前进度后再操作。'))


def folders(config):
    local = Path(os.environ['LOCALAPPDATA']) / 'Synapse'
    if config == {'op':'start', 'mode':'direct'}:
        return local / 'Beta', local / 'plan'
    if (config.get('op') != 'start' or config.get('mode') != 'simulation'
            or not isinstance(config.get('root'), str) or not Path(config['root']).is_absolute()):
        raise Stop('invalid_root')
    root = ordinary(Path(config['root'])).resolve()
    if root.is_relative_to(local.resolve()) or local.resolve().is_relative_to(root):
        raise Stop('invalid_root')
    root.mkdir(parents=True, exist_ok=True)
    stamp = ordinary(root / '.simulation')
    if not stamp.exists():
        if any(p.name != 'browser' for p in root.iterdir()):
            raise Stop('invalid_root')
        with stamp.open('x', encoding='ascii') as out:
            out.write('Synapse Beta simulation')
    elif stamp.read_bytes() != b'Synapse Beta simulation':
        raise Stop('invalid_root')
    return root, root / 'plan'


def fresh():
    return dict(title='新会话', draft=dict(text='', version=0), materials={})


def request_digest(request):
    return sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()


class Foreground(Runtime):
    # Serialize threads before they contend with other processes for the file lock.
    # The file lock still coordinates all processes. Neither lock spans network I/O.
    def __init__(self, root, account, **kwargs):
        super().__init__(root, plan_home=account.home, **kwargs)
        self.account = account
        self.local = RLock()
        self.queued_asks = {}

    def claim_input(self, op, key, rid):
        # Called under the workspace lock. A late worker cannot consume a newer preview.
        if op == 'ask':
            if self.queued_asks.get(key) != rid:
                raise Stop('superseded')
            self.queued_asks.pop(key)
        elif key in self.queued_asks:
            raise Stop('stale_proposal')

    def stale(self, db, seq, task_id):
        # An accepted input can precede its worker. A chat must not publish in that gap.
        job = db.get('current_job', {})
        if task_id is None and job.get('seq') == seq and job['thread'] in self.queued_asks:
            return True
        return super().stale(db, seq, task_id)

    @contextmanager
    def workspace_file(self):
        with self.local, super().workspace_file() as path:
            yield path


class PageVersion:
    """Only change detectors for one page. No workspace data or permission decisions."""
    def __init__(self, app, path, db):
        self.id = uuid4().hex
        self.events = (db.get('turn'), db.get('worker', {}).get('event'))
        self.times = [instant(item[field]) for item in db.get('schedules', {}).values()
                      if 'owner' not in item for field in ('due', 'until')]
        if db.get('remaining'):
            self.times.append(db['remaining']['expires'])
        self.version = self.observe(app, path)

    def observe(self, app, path):
        # Writers in other processes publish by replacement under the workspace lock.
        try:
            info = path.stat()
            file = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_birthtime_ns)
        except FileNotFoundError:
            file = None
        now = app.now()
        return file, tuple(worker.event_open(e) for e in self.events), tuple(now < t for t in self.times)


def serve_worker(mode, root=None):
    from runtime import worker
    from runtime.heartbeat import Heartbeat

    config = dict(op='start',mode=mode)
    if root:
        config['root'] = root
    base, home = folders(config)
    account = Connection(home, ordinary(base / 'ui'), config)
    send = simulation.transport(config, home) if mode == 'simulation' else None
    app = Foreground(ordinary(base / 'work'), account, send=send)
    worker.serve(Heartbeat(app))


class Service:
    def __init__(self, config, *, model=None, writer=write_file, query=None):
        self.root, self.home = folders(config)
        self.mode = config['mode']
        self.gate = RLock()
        self.ui = ordinary(self.root / 'ui')
        self.ui.mkdir(parents=True, exist_ok=True)
        self.lock = ordinary(self.ui / 'service.lock').open('a+b')
        try:
            msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.lock.close()
            raise Stop('already_running')
        self.path = ordinary(self.ui / 'state.json')
        self.backup = ordinary(self.ui / 'completed.dpapi')
        self.pending = None
        self.completed = {}
        self.cursor = None
        if self.path.exists():
            self.view = json.loads(self.path.read_text('utf-8'))
            try:
                self.staging().unlink(missing_ok=True)
            except OSError:
                pass  # A held temporary file must not prevent reading the durable state.
            if self.backup.exists():
                self.recover()
        else:
            key = uuid4().hex
            self.view = dict(threads={key:fresh()}, selected=key, jobs={}, receipts={})
            self.save()
        for job in self.view['jobs'].values():
            if job['state'] == 'running':
                job.update(state='error', error=failure(Stop('interrupted')))
            if job['op'] == 'ask' and job['state'] != 'done' and 'review' not in job:
                self.check_legacy_input(job)
        send = (model or simulation.transport(config,self.home)) if self.mode == 'simulation' else None
        self.account = Connection(self.home, self.ui, config)
        self.app = Foreground(ordinary(self.root / 'work'), self.account, send=send, writer=writer, query=query)
        self.reconcile_events = {}
        if self.app.root.is_dir():
            # A control may have committed just before the UI snapshot failed.
            with self.app.session() as db:
                self.view['receipts'].update(db.get('background_receipts', {}))
                self.index_checks(db['events'])
        self.closing = None
        self.ack = Event()
        self.stopping = False

    def index_checks(self, events):
        self.reconcile_events = {e['reconcile_id']: e for e in events if 'reconcile_id' in e}

    def check_legacy_input(self, job):
        # Older versions left a submitted draft editable during execution. Only
        # move it when the *whole request* matches, never on text equality alone.
        thread = self.view['threads'][job['thread']]
        draft = thread['draft']
        if not draft['text']:
            return
        rid = job['id']
        for args in (draft, dict(draft, unified=True)):
            request = dict(op='ask', id=rid, thread=job['thread'], args=args)
            if request_digest(request) == self.view['receipts'][rid]['digest']:
                job['review'] = draft['text']
                thread['draft'] = dict(text='', version=draft['version'] + 1)
                break

    @staticmethod
    def replace(src, dst):
        # Brief Windows readers can deny delete sharing. Retry only this local rename.
        for attempt in range(6):
            try:
                os.replace(src, dst)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(.05)

    def staging(self):
        # One private scratch file per UI, under the service lock. The initial
        # thread survives version changes, so a crash never requires a tmp scan.
        first = next(iter(self.view['threads']))
        return ordinary(self.ui / ('.saving-' + sha256(first.encode()).hexdigest()[:32]))

    def publish(self, path, data):
        tmp = self.staging()
        if tmp.exists():  # A previous reader may have denied cleanup until now.
            tmp.unlink()
        out = tmp.open('xb')
        try:
            with out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            self.replace(tmp, path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise

    def save(self, *, home_draft=False):
        if not home_draft:
            self.cursor = None
        self.publish(self.path, json.dumps(self.view, ensure_ascii=False).encode())
        self.pending = None
        if self.completed:
            self.completed.clear()
            try:
                self.backup.unlink(missing_ok=True)
            except OSError:
                pass  # The primary already has the finished jobs. Recovery skips them.

    def finish(self, job):
        try:
            self.save()
        except OSError:
            # Save only completed jobs. A previous release can still add new
            # threads, receipts and drafts to the primary while we are away.
            rid = job['id']
            self.completed[rid] = dict(job=job, digest=self.view['receipts'][rid]['digest'],
                                       title=self.view['threads'][job['thread']]['title'])
            try:
                self.publish(self.backup, dpapi(json.dumps(self.completed).encode()))
                self.pending = 'backup'
            except (OSError, Stop):
                self.pending = 'memory'

    def recover(self):
        try:
            saved = json.loads(dpapi(self.backup.read_bytes(), decrypt=True))
        except (OSError, Stop, ValueError):
            # The durable receipt and original input are still in the primary.
            return
        for rid, item in saved.items():
            job = self.view['jobs'].get(rid)
            if not job or self.view['receipts'][rid]['digest'] != item['digest']:
                continue
            if job['state'] != 'running' and (job.get('error') or {}).get('code') != 'interrupted':
                continue
            self.view['jobs'][rid] = item['job']
            thread = self.view['threads'][job['thread']]
            if thread['title'] == '新会话':
                thread['title'] = item['title']
            self.completed[rid] = item
        if self.completed:
            self.pending = 'backup'
            try:
                self.save()
            except OSError:
                pass  # The reader may still be open. Keep the sealed results for retry.

    def reviews(self):
        return [job for job in self.view['jobs'].values()
                if job['thread'] in self.view['threads'] and job['op'] == 'ask'
                and job['state'] not in ('running', 'done') and job.get('review')]

    def state(self, key, *, combined=False, since=None):
        threads = self.view['threads']
        thread = threads[key]
        account = self.account.status()
        prepare_workspace(self.app)
        with self.app.workspace_file() as path:
            if (self.cursor and since == self.cursor.id
                    and self.cursor.observe(self.app, path) == self.cursor.version):
                return dict(thread=key, cursor=since, sameHistory=True, account=account,
                            draft=thread['draft'], savePending=self.pending, closing=self.closing)
            db = self.app.read_workspace(path)
            cursor = PageVersion(self.app, path, db) if since is not None else None
            core = workspace_state(self.app, db, key, tuple(threads) if combined else None)
            core['worker']['pending'] = background.pending_tasks(db)
            self.link_impacts(db, core['memories'])
            if cursor:
                self.cursor = cursor
                core['cursor'] = cursor.id
        work = core['unified']['work'] if combined else core['tasks']
        for task in work:
            schedule = task.get('schedule') or {}
            reason = schedule.get('reason')
            # Include interrupted records from earlier builds, but never replace a later decision.
            if (reason and not schedule.get('rechecked') and schedule.get('revision') == task['revision']
                    and not task.get('pending') and task['state'] in ('paused', 'active')
                    and schedule.get('trigger') == 'heartbeat'):
                task.update(state='paused', next=MESSAGES.get(reason, '本轮中断，请核对后继续'))
        if combined:
            core['unified']['reviewCount'] = len(self.reviews())
            core['unified']['projects'] = [
                dict(project, id=pid,
                     tasks=[item['id'] for item in work if project['tasks'].get(item['id']) == item['thread']])
                for pid, project in self.view.get('projects', {}).items()]
            core['unified']['drafts'] = [
                dict(thread=k, version=d['version'], preview=d['text'][:64])
                for k, item in threads.items() if k != key and (d := item['draft'])['text']]
            materials = [dict(m['display'], thread=k) for k, item in threads.items()
                         for m in item['materials'].values()]
        else:
            materials = [m['display'] for m in thread['materials'].values()]
        if self.pending:
            core['savePending'] = self.pending
        return dict(memoryMode=core.pop('mode'), **core, mode=self.mode, account=account, thread=key,
                    threads=[] if combined else [dict(id=k, title=v['title']) for k,v in threads.items()],
                    draft=thread['draft'], materials=materials,
                    closing=self.closing,
                    jobs=[j.copy() for j in self.view['jobs'].values() if j['thread'] == key])

    def link_impacts(self, db, rules):
        # Use the same read-only snapshot as the schedule list. Never copy conversation contents.
        domain = conventions.settings(db)
        del domain['mode']
        for rule in rules:
            visible = []
            for impact in rule['impacts']:
                task = db['tasks'].get(impact['task'])
                if (task and task.get('domain') == domain and task.get('purpose') == rule['purpose']
                        and task.get('thread') in self.view['threads'] and task['target'] == impact['target']):
                    visible.append(dict(impact, thread=task['thread']))
            rule['impacts'] = visible

    def close(self, page_open):
        with self.gate:
            if page_open:
                self.ack.clear()
                self.saved = False
                self.closing = uuid4().hex
        if page_open:
            self.ack.wait(8)
        with self.gate:
            self.closing = None
            if self.pending == 'memory':
                raise Stop('unsaved_result')
            if page_open and not self.saved:
                raise Stop('unsaved')
            if any(j['state'] == 'running' for j in self.view['jobs'].values()):
                raise Stop('busy')
            info = self.app.status()['worker'] if self.app.root.is_dir() else {}
            self.stopping = True
            return dict(ok=True, background=info.get('alive', False))

    def action(self, request):
        op, args = request.get('op'), request.get('args', {})
        if not isinstance(args, dict):
            raise Stop('invalid_request')
        with self.gate:
            if self.stopping:
                raise Stop('busy')
            key = request.get('thread')
            if op == 'state' and args.get('unified') is True:
                if 'home' not in self.view:
                    self.view['home'] = self.view['selected']
                    self.save()
                since = args.get('since')
                home = self.view['home']
                if isinstance(since, str):
                    return self.state(home, combined=True, since=since if key == home else '')
                return self.state(home, combined=True)
            if op == 'state' and key is None:
                key = self.view['selected']
            if key not in self.view['threads']:
                raise Stop('invalid_thread')
            if op == 'state':
                if args.get('select') is True and key != self.view['selected']:
                    self.view['selected'] = key
                    self.save()
                return self.state(key)
            if op == 'material':
                if key != self.view.get('home') or args.keys() != {'material'}:
                    raise Stop('invalid_material')
                item = self.material(key, args['material'], combined=True)
                try:
                    data = read_bytes(resolve(self.app.root, item['path'], 'input'))
                except (Stop, OSError):
                    raise Stop('source_changed')
                if sha256(data).hexdigest() != item['sha256']:
                    raise Stop('source_changed')
                return dict(id=item['id'], name=item['name'], text=data.decode('utf-8-sig'))
            if op == 'reviews':
                if key != self.view.get('home') or args:
                    raise Stop('invalid_request')
                return dict(texts=[job['review'] for job in reversed(self.reviews())])
            if op == 'lookup':
                reviews = self.reviews() if key == self.view.get('home') else ()
                with self.app.session() as db:
                    return unified.lookup(db, self.view['threads'], args.get('text'), reviews)
            if op == 'history':
                return invoke(self.app, op, dict(thread=key, task=args.get('task')))
            if op == 'artifact':
                tasks = invoke(self.app, 'state', dict(thread=key))['tasks']
                task = next((t for t in tasks if t['id'] == args.get('task')), None)
                if not task or not task['artifact'] or args.keys() != {'task'}:
                    raise Stop('outside_scope')
                path = resolve(self.app.root, task['target'], 'output')
                content = read_bytes(path)
                if sha256(content).hexdigest() != task['artifact']:
                    raise Stop('artifact_changed')
                return dict(name=path.name, text=content.decode(), sha256=task['artifact'])
            if op == 'closeReady':
                if not self.closing or self.closing != args.get('closing'):
                    raise Stop('unsaved')
                self.saved = args.get('ok') is True
                self.ack.set()
                return dict(saved=self.saved)
            rid = request.get('id')
            if not isinstance(rid, str) or not re.fullmatch(r'[\w:.-]{1,128}', rid):
                raise Stop('invalid_request')
            digest = request_digest(request)
            # Rebuild from committed attempts after an error, never from the failed UI snapshot.
            if self.reconcile_events is None:
                self.index_checks(self.app.history())
            if rid in self.reconcile_events:
                return reconcile_reply(self.app.replay_check(self.reconcile_events[rid], digest))
            existing = self.view['receipts'].get(rid)
            if existing is not None:
                if existing['digest'] != digest:
                    raise Stop('id_conflict')
                result = existing['result']
                return dict(text=args['text'], **result) if op == 'draft' else result
            if self.closing and op != 'draft':
                raise Stop('busy')
            if op in ('hold', 'release'):
                # Runtime already owns the decision and receipt when invoke returns.
                # Keep it live even if publishing the legacy UI copy fails.
                result = invoke(self.app, op, dict(thread=key, id=rid), control_digest=digest)
                self.view['receipts'][rid] = dict(digest=digest, result=result)
                self.save()
                return result
            previous = deepcopy(self.view)
            try:
                if op == 'exit':
                    if args.get('confirm') is not True:
                        return dict(pending=background.pending(self.app))
                    if self.pending == 'memory':
                        raise Stop('unsaved_result')
                    if any(j['state']=='running' for j in self.view['jobs'].values()):
                        raise Stop('busy')
                    worker = background.finish(self.app)
                    self.stopping = True
                    return dict(exited=True,worker=worker)
                if op in ('ask', 'grant', 'schedule', 'login'):
                    result = self.prepare(op, key, args, rid)
                else:
                    result = self.commit(op, key, args, rid, digest)
                receipt = {k: v for k, v in result.items() if k != 'text'} if op == 'draft' else result
                self.view['receipts'][rid] = dict(digest=digest, result=receipt)
                self.save(home_draft=op == 'draft' and key == self.view.get('home'))
            except Exception:
                self.view = previous
                if op == 'reconcile':
                    self.reconcile_events = None
                raise
            if 'job' in result:
                if op == 'ask':
                    # Publish only after saving the receipt. Replays never reach this point.
                    with self.app.local:
                        self.app.queued_asks[key] = rid
                unified_input = key == self.view.get('home') and (op != 'ask' or args.get('unified') is True)
                visible = tuple(self.view['threads']) if unified_input else None
                Thread(target=self.perform, args=(op,key,args,rid,visible), daemon=True).start()
            return result

    def material(self, key, mid, *, combined):
        threads = self.view['threads']
        for thread in threads.values() if combined else (threads[key],):
            if mid in thread['materials']:
                return thread['materials'][mid]['core']
        raise Stop('invalid_material')

    def prepare(self, op, key, args, rid):
        thread = self.view['threads'][key]
        if op == 'ask':
            if not isinstance(args.get('text'), str) or not args['text'].strip():
                raise Stop('invalid_request')
            if 'unified' in args and (args['unified'] is not True or key != self.view.get('home')):
                raise Stop('invalid_thread')
            if not args.keys() <= {'version','text','task','revision','material','due','until','unified','choiceMessage'}:
                raise Stop('invalid_request')
            background.preview(args)
            if 'material' in args:
                args['material'] = self.material(key, args['material'], combined=args.get('unified'))
            if 'version' in args:
                draft = thread['draft']
                if (type(args['version']) is not int or args['version'] != draft['version']
                        or args['text'] != draft['text']
                        or any(args.get(k) != v for k, v in draft.get('choice', {}).items())):
                    raise Stop('stale_draft')
        elif args.get('confirm') is not True:
            raise Stop('invalid_request')
        if op == 'login':
            if any(j['state']=='running' and j['op']=='login' for j in self.view['jobs'].values()):
                raise Stop('connection_busy')
            self.account.cancelled.clear()
        job = dict(id=rid, op=op, thread=key, state='running', result=None, error=None)
        if op == 'ask':
            # Transfer the submitted version in the same durable write as the receipt,
            # before any dispatch. A shortcut has no version and owns no draft.
            job['review'] = args['text']
            if 'version' in args:
                thread['draft'] = dict(text='', version=args['version'] + 1)
        self.view['jobs'][rid] = job
        return dict(job=rid)

    def perform(self, op, key, args, rid, visible):
        try:
            if op == 'login':
                result = self.account.login()
            else:
                result = invoke(self.app, op, dict(args, id=rid, thread=key), visible=visible,
                                claim_input=self.app.claim_input)
                if op in ('schedule','ask') and result.get('task'):
                    planned = background.pending(self.app)
                    if any(p['task']==result['task'] and p['state']=='active' for p in planned):
                        result['worker'] = background.launch(self.app,self.mode,self.root)
            update = dict(state='done', result=result)
        except Exception as exc:
            update = dict(state='error', error=failure(exc))
        with self.gate:
            job = self.view['jobs'][rid]
            if job['state'] != 'running':
                return
            job.update(update)
            thread = self.view['threads'][key]
            if op == 'ask' and job['state'] == 'done':
                del job['review']
                self.finish_superseded(key)
                if thread['title'] == '新会话':
                    messages = invoke(self.app, 'state', dict(thread=key))['messages']
                    first = next((m for m in messages if m['role']=='user'), None)
                    thread['title'] = ' '.join(first['text'].split())[:36] if first else '本机约定'
            self.finish(job)

    def finish_superseded(self, key):
        # A task control also ends the foreground wait. An in-flight transport can
        # finish late, but Runtime's sequence guard has already fenced its output.
        with self.app.session() as db:
            current = db.get('current_job', {})
            task = db['tasks'].get(current.get('task'), {})
            if key not in (current.get('thread'), task.get('thread')) or current.get('seq') == db['sequence']:
                return
            job = self.view['jobs'].get(current.get('id'))
            if job and job['state'] == 'running':
                job.update(state='cancelled', result=dict(text=MESSAGES['superseded']))

    def commit(self, op, key, args, rid, digest):
        thread = self.view['threads'][key]
        if op == 'save' and not args:
            return dict(saved=True)
        if op == 'project':
            return self.project(key, args)
        if op == 'newThread':
            self.view['selected'] = new = uuid4().hex
            self.view['threads'][new] = fresh()
            return dict(thread=new)
        if op == 'draft':
            if not isinstance(args.get('text'), str):
                raise Stop('invalid_request')
            version = args.get('version')
            if type(version) is not int or version != thread['draft']['version']:
                raise Stop('stale_draft')
            draft = dict(text=args['text'], version=version+1)
            if 'choice' in args:
                # Store only the selection identity alongside this particular text.
                # The runtime verifies the live question and task again on submission.
                choice = args['choice']
                if (key != self.view.get('home') or not isinstance(choice, dict)
                        or choice.keys() != {'task', 'revision', 'choiceMessage'}
                        or type(choice['revision']) is not int
                        or not all(isinstance(choice[k], str) and choice[k] for k in ('task', 'choiceMessage'))):
                    raise Stop('invalid_request')
                draft['choice'] = choice
            thread['draft'] = draft
            return draft
        if op == 'import':
            return self.attach(thread, args)
        if op == 'creditsOff':
            if args.get('confirm') is not True:
                raise Stop('cost_boundary_required')
            self.account.approve(dict(creditsOff=True))
            return dict(account=self.account.status(), text='已记录本次连接的点数关闭确认。')
        if op == 'disconnect':
            if any(j['state']=='running' for j in self.view['jobs'].values()):
                raise Stop('busy')
            invoke(self.app, 'hold', dict(thread=key))
            background.shutdown(self.app)
            return self.account.disconnect()
        if op == 'cancel':
            job = self.view['jobs'].get(args.get('job'))
            if not job or job['thread'] != key:
                raise Stop('outside_scope')
            if job['state'] != 'running':
                return dict(text='这一步已结束，原记录保留。')
            if job['op'] == 'login':
                self.account.cancel()
                return dict(text='已要求取消登录，请核对连接状态。')
            result = invoke(self.app, op, dict(job=job['id'], thread=key, id=rid))
            job.update(state='cancelled', result=result)
            return result
        if op in ('pause','stop','reconcile','memory'):
            if op == 'memory' and 'id' in args:
                args['memory'] = args['id']
            if op == 'memory' and args.get('action') == 'delete' and args.get('confirm') is True:
                def retained():
                    return {m['id'] for m in invoke(self.app, 'state', dict(thread=key))['memories']}

                before = retained()
                result = invoke(self.app, op, dict(args, thread=key, id=rid))
                removed = before - retained()
                for records in (self.view['jobs'], self.view['receipts']):
                    for item in records.values():
                        receipt = item.get('result') or {}
                        if any(source in receipt.get('text', '') or source in receipt.get('sources', [])
                               for source in removed):
                            receipt['text'] = '相关的记忆回执已删除。'
                return result
            result = invoke(self.app, op, dict(args, thread=key, id=rid), control_digest=digest)
            self.finish_superseded(key)
            return result
        raise Stop('invalid_request')

    def project(self, key, args):
        if key != self.view.get('home'):
            raise Stop('invalid_thread')
        action = args.get('action')
        fields = {'create': {'action', 'name'}, 'rename': {'action', 'project', 'name'},
                  'archive': {'action', 'project'}, 'restore': {'action', 'project'},
                  'link': {'action', 'project', 'task', 'revision'},
                  'unlink': {'action', 'project', 'task', 'revision'}}
        if not isinstance(action, str) or args.keys() != fields.get(action):
            raise Stop('invalid_request')
        projects = self.view.setdefault('projects', {})
        pid = uuid4().hex if action == 'create' else args['project']
        if action != 'create' and (not isinstance(pid, str) or pid not in projects):
            raise Stop('invalid_project')
        if action in ('create', 'rename'):
            name = args['name']
            if not isinstance(name, str) or not name.strip():
                raise Stop('invalid_project_name')
            name = name.strip()
            if any(k != pid and p['name'].casefold() == name.casefold() for k, p in projects.items()):
                raise Stop('duplicate_project_name')
            projects.setdefault(pid, dict(tasks={}))['name'] = name
        elif action == 'archive':
            projects[pid]['archived'] = True
        elif action == 'restore':
            projects[pid].pop('archived', None)
        else:
            tasks = projects[pid]['tasks']
            tid = args['task']
            with self.app.session() as db:
                work = unified.work(db, self.view['threads'])
                task = next((item for item in work if item['id'] == tid), None)
                if not task:
                    raise Stop('outside_scope')
                if type(args['revision']) is not int or args['revision'] != task['revision']:
                    raise Stop('stale_revision')
                if action == 'link':
                    tasks[tid] = task['thread']
                elif tasks.get(tid) == task['thread']:
                    del tasks[tid]
        return dict(project=pid)

    def attach(self, thread, args):
        name, text = args.get('name'), args.get('text')
        if (args.keys() != {'name','text'} or not isinstance(name, str) or not isinstance(text, str)
                or not text or '\0' in text or len(name) > 255 or Path(name).suffix.lower() not in
                ('.txt','.md','.csv') or not re.fullmatch(r'[^<>:"\\|?*/\x00-\x1f]+', name)
                or Path(name).is_reserved()):
            raise Stop('invalid_material')
        content = text.encode('utf-8')
        if len(content) > 65536:
            raise Stop('sample_too_large')
        mid = uuid4().hex
        relative = 'input/' + mid + Path(name).suffix.lower()
        path = resolve(self.app.root, relative, 'input')
        with path.open('xb') as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        display = dict(id=mid, name=name, size=len(content), purpose='仅本机保留副本，按委托另行确认读取和发送。')
        core = dict(id=mid, name=name, path=relative, sha256=sha256(content).hexdigest())
        thread['materials'][mid] = dict(display=display, core=core)
        return display
