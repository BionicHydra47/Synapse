"""Local desktop views. A visible work item never grants permission to send its text."""
from pathlib import Path
import re

from . import conventions
from .intent import DOCUMENT, REQUEST, RESUME, instructions, resume_command
from .model import Stop


def work(db, visible):
    domain = conventions.settings(db)
    del domain['mode']
    latest = {event['task']: index for index, event in enumerate(db['events'])}
    items = [task for task in db['tasks'].values()
             if task.get('thread') in visible and task.get('domain') == domain]
    return sorted(items, key=lambda item: latest.get(item['id'], -1), reverse=True)


_CLAUSE = r'(?:^|[，,。!！；;\n]|并|(?<=核对)后)\s*' + REQUEST
_SUBJECT = (r'(?:这份|那份|上次的|之前的)?(?P<label>[\w-]*?)(?:的)?'
            r'(?P<name>(?:' + DOCUMENT + r'|文稿)(?:-\d+)?)(?:\.md)?(?:那份|那件)?')
_END = r'(?:吧|一下)?\s*(?=$|[，,。!！；;\n])'
_VERB_FIRST = re.compile(_CLAUSE + '(?:' + RESUME + r')(?:把|将|写完?|做完?|办|完成|处理)?'
                         + _SUBJECT + r'(?:写完|做完|完成)?' + _END)
_OBJECT_FIRST = re.compile(_CLAUSE + r'(?:把|将)?' + _SUBJECT + '(?:' + RESUME + r')(?:写完?|做完?|完成|处理)' + _END)
_EDIT = re.compile(_CLAUSE + r'(?:把|将)?' + _SUBJECT + r'(?=的|里|中|上|改|换|更正|调整)')


def _matches(item, reference):
    stem = Path(item['target']).stem
    if reference['name'] not in (stem, re.sub(r'-\d+$', '', stem)):
        return False
    # Project membership and the document being viewed are not routing evidence.
    label = reference['label']
    return label in item['goal'] or label in (item.get('material') or {}).get('name', '')


def resume(text, choices, work):
    """Resolve the name against all visible work, then check whether it can resume."""
    stripped = instructions(text)
    verb = _VERB_FIRST.search(stripped) or _OBJECT_FIRST.search(stripped)
    if verb:
        stripped = stripped[:verb.start()] + '，继续' + stripped[verb.end():]
    command = resume_command(stripped, choices)
    edit = _EDIT.search(stripped)
    references = [ref for ref in (edit, verb if command else None) if ref]
    if not references:
        return command, None, []
    matches = [item for item in work if all(_matches(item, ref) for ref in references)]
    return command, references[0]['name'], matches


def new_material(text):
    return re.search(r'(?:按|照|根据|用|以|换成|换)(?:这份|那份)?(?:最)?新(?:的|版|上传的)?'
                     r'(?:材料|资料|文件|附件|记录|表格|表)', instructions(text))


def material_reply(text, attached):
    repeat = resume_command(text)
    if repeat and not repeat.details:
        return True
    return attached and re.fullmatch(r'(?:这是|已|补充的)?(?:新)?(?:材料|资料|文件|附件|记录|表格|表)'
                                     r'(?:在这里|补好|补上|传好|上传)?了?[。！!]?', text.strip())


def remember_replacement(thread, action):
    """Keep the instruction and its place in the edit history separate from approval."""
    task = action['task']
    request = dict(task=task, revision=action['revision'], instruction=action['text'],
                   resume=action['resume'], change=action.get('change', False),
                   window={k: action[k] for k in ('due', 'until') if k in action})
    if action.get('preceding'):
        request['preceding'] = action['preceding']
    if action.get('replace'):
        request['material'] = action['material']
    thread.setdefault('material_requests', {})[task] = request


def pending_edits(request):
    return [*request.get('preceding', ()), request['instruction']] if request['change'] else []


def progress(task):
    step = task['next']
    if step.startswith('实物变化，请核对 '):
        subject = '原稿' if task['target'] in step else '材料'
        return f'{subject}已被改动，请核对版本后再继续。'
    return step


def explain(db, task):
    if not task:
        return '还没有可以查看的工作。', []
    title = Path(task['target']).name
    event = next((item for item in reversed(db['events'])
                  if item['task'] == task['id'] and item['kind'] == 'model'), None)
    if not event:
        return f'{title} 还没有请求记录。', []
    rules = {item['id']: item['text'] for item in conventions.items(db)}
    sources = event.get('memory', {}).get('included', [])
    lines = [f"{title} 第 {event['revision']} 版的请求依据"]
    if task.get('material') and task['revision'] == event['revision']:
        lines.append('所选材料 · ' + task['material']['name'])
    edits = [item['source'] for item in task['changes'] if item['revision'] <= event['revision']]
    if edits:
        lines.append('最近改口 · ' + edits[-1])
    lines.extend('带入约定 · ' + rules.get(rid, '已删除') for rid in sources)
    if not sources:
        lines.append('这次没有带入其他工作的约定。')
    if task['revision'] == event['revision'] and task.get('artifact'):
        lines.append({'conflict': '核对有冲突，请查看工作详情。', 'verified': '已按原表和改口核对。'}
                     .get(task.get('validation'), '已保存，内容还需自行核对。'))
    return '\n'.join(lines), sources


def options(work, question):
    by_id = {task['id']: task for task in work if task['state'] in ('active', 'paused')}
    choices = []
    for option in (question or {}).get('options', []):
        current = by_id.get(option['id'])
        if not current or any(current.get(k) != v for k, v in option.items()):
            return []
        choices.append(current)
    return choices


def choice_label(task):
    """Keep a local, readable reference even when a later edit replaces the source."""
    label = dict(document=Path(task['target']).name)
    if task.get('material'):
        label['material'] = task['material']['name']
    return label


def brief_context(thread, action):
    """Only carry a referenced discussion into a new work item, never an earlier job."""
    # An ordinal can specify the writing order. Only a reference to an earlier
    # option (outside quoted material) brings the discussion into this approval.
    reference = (r'刚才|上面|上文|前面|刚说|如前|按你|照你|用你|'
                 r'(?:按|照|用|选|参考|根据|结合)第[一二三四五六七八九十0-9]+(?:种|个|套|版|条)')
    if not re.search(reference, instructions(action['text'])):
        return []
    ids = []
    for message in reversed(thread['messages']):
        if message['id'] == action['message']:
            continue
        if message.get('grant') is None or len(ids) == 12:
            break
        ids.append(message['id'])
    return ids


def describe(db, thread, proposal, *, changed=False, affected=()):
    """Derive the readable approval from the same frozen fields used for execution."""
    action = thread['waiting']
    task = db['tasks'].get(action.get('task'))
    source = db['threads'][task['thread']] if task else thread
    scope = proposal['scope']
    scope['preview'] = [{k: message[k] for k in ('id', 'role', 'text')}
                        for message in source['messages'] if message['id'] in scope['messages']]
    change = None
    if task and task['id'] in db.get('schedules', {}):
        if action.get('due'):
            change = 'replace'
        elif action.get('replace'):
            change = 'cancel'
    baseline = thread.get('baseline') or {}
    proposal['display'] = dict(
        connectionChanged=changed,
        limitsChanged=[k for k, v in proposal['limits'].items() if baseline.get(k) != v],
        affected=[Path(target).name for target in affected], scheduleChange=change,
        task={k: task[k] for k in ('id', 'goal', 'revision', 'changes')} if task else None,
        instruction=action['text'], target=Path(action['target']).name if action.get('target') else None,
        readsDraft=bool(scope.get('draft')))
    if action.get('preceding'):
        proposal['display']['preceding'] = action['preceding']


def lookup(db, visible, text, reviews=()):
    if not isinstance(text, str) or not text.strip():
        raise Stop('invalid_request')
    needle = re.compile(re.escape(text.strip()), re.IGNORECASE)
    matches = []

    def include(key, record, role, body, **flags):
        hit = needle.search(body)
        if hit:
            start = max(0, hit.start() - 48)
            end = hit.end() + 48
            sample = ('…' if start else '') + body[start:end] + ('…' if end < len(body) else '')
            matches.append(dict(thread=key, id=record['id'], role=role, text=sample, **flags))

    for key in visible:
        for message in db.get('threads', {}).get(key, {}).get('messages', []):
            if message.get('kind'):
                continue
            include(key, message, message['role'], message['text'])
    for job in reviews:
        include(job['thread'], job, 'user', job['review'], review=True)
    return dict(matches=matches)
