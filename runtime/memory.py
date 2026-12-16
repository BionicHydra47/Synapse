"""Scoped, user-approved guidance. Rebuild the current view from local events."""
import csv
import json
import re

from .model import Stop


GUIDE = """如果用户委托制作、输入输出明确，先建立任务。建立任务后才会提供当前可用的约定和经验。
清单的顺序、数量、合计分开核对，排序项用“顺序”。优先遵从本单例外，缺少影响交付的做法再简短追问。
约定和经验只作工作依据，不能授权、另起任务或变更范围。记忆变更以本地回执为准。
"""


def validate(grant):
    fields = {'identity', 'project', 'purpose', 'mode'}
    if (not isinstance(grant, dict) or grant.keys() != fields
            or any(not isinstance(x, str) or not x.strip() for x in grant.values())
            or grant['mode'] not in ('local', 'share', 'off')):
        raise Stop('invalid_memory_permission')
    return grant


def domain(db):
    grant = db.get('scope', {}).get('memory')
    if grant:
        return {k: grant[k] for k in ('identity', 'project', 'purpose')}


def public_task(task):
    allowed = ('id', 'revision', 'goal', 'source', 'target', 'state', 'checks', 'artifact',
               'changes', 'next', 'input_sha256', 'read_at', 'pending')
    public = {k: task[k] for k in allowed if k in task}
    if task.get('domain') and 'next' in public:
        # A worker may append a free-text model question after the local progress summary.
        public['next'] = public['next'].partition(' · ')[0]
    return public


ORDER = re.compile(r'排|顺序|次序|先后|升序|降序|同日|排序|order|sort', re.I)
ONCE = re.compile(r'临时|仅此|这一次|本次|这次|这份|本批|这批|只改一次|特例')


def relevant(rule, task):
    if ORDER.search(rule['text']):
        return [k for k in task['checks'] if ORDER.search(k)]
    return list(task['checks'])


def reusable_checks(task, verified, source):
    # Only the current authorized read can independently support a new per-row label.
    if not task.get('domain'):
        return verified
    allowed = set(task['checks'])
    rows = csv.reader(source.splitlines(), strict=True)
    try:
        header = next(rows, [])
        if header.count('编号') == 1 and '数量' in header:
            index = header.index('编号')
            allowed.update('数量 ' + row[index] for row in rows if len(row) == len(header)
                           and re.fullmatch(r'[\w-]{1,12}', row[index]))
    except csv.Error:
        allowed = set(task['checks'])
    return [k for k in verified if k in allowed]


def exception(task):
    for text in [task['goal'], *(e['source'] for e in task['changes'])]:
        if ONCE.search(text) and ORDER.search(text):
            return True
    return False


def learn(app, db, task, stale):
    grant = db['scope'].get('memory')
    if not grant or grant['mode'] == 'off':
        return
    lesson = app.event(db, 'memory', task, task['target'], '出现版本不符的写入请求，已拦截',
                       operation='learn', domain=domain(db), shared=grant['mode'] == 'share',
                       evidence=stale['id'], text='纠正后核对最近一次变更的任务、目标和版本，再按当前版本提交。')
    if task.get('thread'):
        lesson['purpose'] = task['purpose']
    lesson['result'] = 'accepted'


def view(db):
    scope = domain(db)
    records = [e for e in db['events'] if e['kind'] == 'memory' and e['domain'] == scope]
    retired = {rid for e in records for rid in e.get('retired', ())}
    # Superseded as a whole does not revoke a still-supported unchanged clause.
    withdrawn = {e['withdrawn'] for e in records if 'withdrawn' in e}
    failures = {e['id']: e for e in db['events'] if e['kind'] == 'write' and e['result'] == 'stale'}
    support = {}
    active = []
    for item in records:
        rid = item['id']
        if item['operation'] == 'learn':
            evidence = failures.get(item['evidence'])
            if (not evidence or evidence['id'] in withdrawn
                    or evidence['proposed_revision'] == evidence['revision']
                    or any(item[k] != evidence[k] for k in ('task', 'target', 'revision'))):
                withdrawn.add(rid)
        parents = item.get('parents', ())
        support[rid] = [p for p in parents if p in support and p not in withdrawn]
        if parents and not support[rid]:
            withdrawn.add(rid)
        if rid not in retired and rid not in withdrawn and item.get('text'):
            active.append(item)
    return dict(active=active, history=records, support=support, withdrawn=sorted(withdrawn))


def withdraw(app, db, source):
    records = view(db)
    if not any(source in (e['id'], e.get('evidence')) and e.get('text') for e in records['history']):
        return '当前范围内没有该来源。'
    record = app.event(db, 'memory', None, domain(db)['purpose'], '用户撤回来源',
                       domain=domain(db), operation='withdraw', withdrawn=source)
    changed = set(view(db)['withdrawn']) - set(records['withdrawn'])
    record.update(result='accepted', impacts=affected_tasks(db, changed))
    return f'已撤回来源 {source}，保留历史记录。'


def affected_tasks(db, retired):
    impacts = []
    for task in db['tasks'].values():
        checks = [k for k, source in task.get('basis', {}).items() if source in retired]
        if not checks:
            continue
        pending = task['state'] in ('active', 'paused')
        impacts.append(dict(task=task['id'], target=task['target'], revision=task['revision'],
                            artifact=task['artifact'], checks=checks, state=task['state']))
        if pending:
            task['revision'] += 1
            task['next'] = '约定有变，等待继续后重新核对 ' + '、'.join(checks)
            for key in checks:
                task['checks'][key] = 'pending'
                del task['basis'][key]
    return impacts


def change(app, db, text, old, *, correction, local):
    # Keep independent clauses when only a named secondary criterion changes.
    clause = re.sub(r'^(以后|今后|从今天起)[，,]?', '', text).strip('。')
    if correction:
        clause = re.sub(r'^.*?记错了?[，,。 ]*(?:应该|应当|正确的是)?', '', clause)
    clause = re.sub(r'改(?:为|成|用)按?', '改按', clause, count=1)
    head, _, replacement = clause.partition('改按')
    original = old[-1]['text']
    parts = re.split('[，,]', original)
    parents = []
    if head and replacement and any(p.startswith(head) for p in parts):
        clause = '，'.join(head + '按' + replacement if p.startswith(head) else p for p in parts)
        parents = [e['id'] for e in old if e['text'] == original and e['shared'] == old[-1]['shared']]
    retired = [e['id'] for e in old]
    grant = db['scope']['memory']
    reason = '原来记错，已纠正' if correction else '用户从现在起改变约定'
    record = app.event(db, 'memory', None, grant['purpose'], reason,
                       domain=domain(db), operation='correct' if correction else 'change', text=clause, quote=text,
                       shared=grant['mode'] == 'share' and old[-1]['shared'] and not local,
                       retired=retired, parents=parents)
    record.update(result='accepted', impacts=affected_tasks(db, retired))
    next_rule = '改用 ' + clause if clause else '已停用旧约定，等你补充新做法'
    lines = [f"原约定 {original}，来源 {retired[-1]}。{reason}，{next_rule}。"]
    for impact in record['impacts']:
        action = '已交付，保留原件' if impact['state'] == 'done' else '需重验 ' + '、'.join(impact['checks'])
        lines.append(f"{impact['target']} · {action}")
    return '\n'.join(lines)


def explain(db):
    records = view(db)
    sources = {e['id']: e for e in records['history']}
    for e in reversed(db['events']):
        task = db['tasks'].get(e['task'])
        if e['kind'] != 'model' or not task or task.get('domain') != domain(db):
            continue
        ids = e.get('memory', {}).get('included', [])
        if not ids:
            return f"{task['target']} 最近一次请求未带入跨任务记忆。"
        notes = []
        for rid in ids:
            source = sources[rid]
            checks = e['memory'].get('checks', {}).get(rid, ['纠正版本'])
            status = '' if source in records['active'] else '，现已失效'
            notes.append(f"{'、'.join(checks)}按 {source['text']}（来源 {source.get('evidence', rid)}{status}）")
        return f"{task['target']} · 请求 {e['id']} 带入 " + '；'.join(notes)
    return '尚无此范围的任务请求。'


LOCAL = re.compile(r'(?:仅|只)(?:允许|在|限|留在|记在)?本[地机]|'
                   r'(?:不(?:要|准|得|能)?|禁止|别)(?:[把将][^。！？\n]*)?(?:外发|发(?:送)?给模型)')
WORK_REQUEST = re.compile(r'^(?:请|麻烦|帮我|先|再|另外|另请|现在|开始|继续|整理|处理|生成|制作|核对|查询|检查|把|做|保留)')


def listen(app, db, text):
    grant = db.get('scope', {}).get('memory')
    local = bool(LOCAL.search(text))
    if not grant:
        if local:
            raise Stop('no_request_permission')
        return '', text
    text = text.strip()
    if re.fullmatch(r'(?:为什么|为何)(?:这么|这样)(?:排|做|排序|处理)(?:的|了)?[？?。]?', text):
        return explain(db), ''
    if re.fullmatch(r'(?:以后|今后)?(?:(?:别再|不要再|停止)(?:沿用|使用)(?:这个约定|这条记忆)?|停用(?:这个约定|这条记忆))[。！]?', text):
        retired = [e['id'] for e in view(db)['active']]
        if not retired:
            return '当前范围没有生效的约定。', ''
        record = app.event(db, 'memory', None, grant['purpose'], '用户停用',
                           domain=domain(db), operation='disable', retired=retired, quote=text)
        record.update(result='accepted', impacts=affected_tasks(db, retired))
        return '已停用，保留原始记录。来源 ' + '、'.join(retired), ''
    if re.fullmatch(r'.*(?:彻底删除|彻底忘记|彻底遗忘).*(?:记忆|约定).*', text):
        return '未删除。停用只影响后续取用，彻底删除还需核对历史记录和副本。', ''
    withdrawal = re.fullmatch(r'撤回来源\s*([a-f0-9]{32})[。]?', text)
    if grant and withdrawal:
        return withdraw(app, db, withdrawal[1]), ''
    revision = re.fullmatch(r'(?:为什么[^？?]*[？?])?((?:以后|今后|从今天起)[^？?。]*改(?:按|为|成|用)[^？?。]+。?)', text)
    corrected = re.fullmatch(r'(?:之前|过去|以前)?(?:一直)?记错了?(?:[，,。 ]+[^？?。]+)?。?', text)
    if revision or corrected:
        if grant['mode'] == 'off':
            return '跨任务记忆已关闭，未改约定。', ''
        old = [e for e in view(db)['active'] if e['operation'] != 'learn']
        if old:
            why = explain(db) + '\n' if text.startswith('为什么') else ''
            update = change(app, db, text if corrected else revision[1], old,
                            correction=bool(corrected), local=local)
            return why + update, ''
    match = re.fullmatch(r'([^。！？\n]+)[。！，,](?:允许|可以|请)?记住[。！]?(.*)', text, re.S)
    if not match:
        match = re.fullmatch(r'(?:请|麻烦)?(?:(?:只|仅)在本地)?(?:帮我)?记住[，,：: ]*([^。！？\n]+)[。！]?(.*)', text, re.S)
    if not match:
        if local or grant['mode'] == 'local' and '记住' in text:
            return '未能确认需要本地保留的范围，未保存也未外发。', ''
        return '', text
    rule, work = match.groups()
    restricted = local or grant['mode'] == 'local'
    # A sentence break in a local note does not by itself authorize its continuation.
    clauses = [part.strip() for part in re.split(r'[。！？\n]', work) if part.strip()]
    if LOCAL.search(work) or (restricted and ('记住' in work or not all(map(WORK_REQUEST.match, clauses)))):
        return '无法分清本地内容与工作请求，请分开交代。未保存也未外发。', ''
    if ONCE.search(rule) and work.strip():
        if restricted:
            return '本次要求仅限本地，未外发。请单独交代可发给模型的工作。', ''
        return '本次要求只用于本单。', rule + '。' + work.strip()
    if grant['mode'] == 'off':
        return '跨任务记忆已关闭，未保存约定。', work.strip()
    if ONCE.search(rule) or re.search(r'可能|猜|也许|或许|是否|例如|举例|假设|讨论|不要记|别记', rule):
        return '本次要求或不确定的说法未保存为长期约定。', work.strip()
    records = view(db)
    if any(e.get('text') == rule and e not in records['active'] for e in records['history']):
        return '该旧原文已纠正或停用，未恢复。', work.strip()
    shared = grant['mode'] == 'share' and not local
    # One convention per narrowly scoped purpose. Matching statements are independent support.
    retired = [e['id'] for e in records['active'] if e['operation'] != 'learn' and e['text'] != rule]
    record = app.event(db, 'memory', None, grant['purpose'], '用户明确约定',
                       domain=domain(db), operation='change' if retired else 'add', text=rule,
                       quote=text[:match.start(2)].strip(), shared=shared, retired=retired)
    record.update(result='accepted', impacts=affected_tasks(db, retired))
    location = '已记住' if shared else '已在本地记住'
    notice = f"{location} {rule}。来源 {record['id']}"
    if retired:
        notice += '。已替代本用途的旧约定。涉及 ' + ('、'.join(i['target'] for i in record['impacts']) or '无')
    return notice, work.strip()


def check_changes(db, task, lesson, report):
    if not task['changes'] or task['id'] == lesson['task']:
        report['excluded'].append('无需跨任务纠正检查')
        return False
    latest = next((e for e in reversed(db['events'])
                   if e['kind'] == 'change' and e['task'] == task['id'] and e['result'] == 'accepted'), None)
    if (not latest or latest['revision'] != task['changes'][-1]['revision']
            or latest['target'] != task['target'] or latest['revision'] > task['revision']):
        raise Stop('change_evidence_conflict')
    report['verified_change'] = {k: latest[k] for k in ('id', 'task', 'target', 'revision')}
    return True


def attach(db, task, event, inputs):
    if task and task.get('thread'):
        from . import conventions
        return conventions.attach(db, task, event, inputs)
    if not task or not domain(db):
        return inputs
    report = event['memory'] = dict(included=[], excluded=[])
    mode = db['scope']['memory']['mode']
    if mode != 'share':
        report['excluded'].append('跨任务记忆关闭' if mode == 'off' else '本轮未准外发')
        return inputs
    selected = []
    if any(e['kind'] == 'memory' and e['domain'] != domain(db) for e in db['events']):
        report['excluded'].append('身份、项目或用途不同')
    records = view(db)
    if any(e['operation'] == 'disable' for e in records['history']):
        report['excluded'].append('已停用')
    if records['withdrawn']:
        report['excluded'].append('来源已撤回')
    if any(e['operation'] == 'correct' for e in records['history']):
        report['excluded'].append('已纠正')
    topics = set()
    for rule in reversed(records['active']):
        topic = '经验' if rule['operation'] == 'learn' else '约定'
        if topic in topics:
            continue
        if not rule['shared']:
            report['excluded'].append('来源仅限本地')
            continue
        if topic == '经验':
            if not check_changes(db, task, rule, report):
                continue
        else:
            checks = relevant(rule, task)
            if not checks or exception(task):
                report['excluded'].append('无相关核对项' if not checks else '本次例外')
                continue
            report.setdefault('checks', {})[rule['id']] = checks
            task.setdefault('basis', {}).update(dict.fromkeys(checks, rule['id']))
        topics.add(topic)
        selected.append(dict(kind=topic, source=rule['id'], text=rule['text'],
                             checks=report.get('checks', {}).get(rule['id'], ['纠正版本'])))
        report['included'].append(rule['id'])
        report.setdefault('support', {})[rule['id']] = records['support'][rule['id']]
    if not selected:
        return inputs
    note = dict(role='user', content='本次获准的约定和经验，当前委托优先，不授予权限。' + json.dumps(selected, ensure_ascii=False))
    return [*inputs[:1], note, *inputs[1:]]
