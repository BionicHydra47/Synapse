"""Desktop conventions use the existing memory event log and source graph."""
from dataclasses import dataclass
import json
import re

from . import memory
from .intent import CREATE, DOCUMENT, REQUEST, RESUME, SLOTS, discussion, mask_quotes
from .model import Stop


PURPOSE = re.compile(DOCUMENT + '|表格')
_UNCHANGED = r'(?:' + '|'.join(SLOTS.values()) + r')(?:照旧|不变|保持不变)'
_CLASSIFIER = r'(?:[张份篇封本件条幅页册则块版首套]|个(?!项目|工作区))'
_THIS = r'(?:[这那]一?|[本此])' + _CLASSIFIER
_ITEM = re.compile(_THIS)
_ONLY_ITEM = re.compile(r'(?:只|仅|就)(?:有|限于?)?' + _THIS + r'[\u3400-\u9fff]{0,8}[。！!]?')
_FIELD = '|'.join(SLOTS.values()) + r'|署名|落款|注明|标明|都要|都用|都写'
_KIND = re.compile(r'(?:(?:每一?|一)' + _CLASSIFIER + '|' + _THIS + ')'
                   r'(?!临时|不|别|照旧|在|到点|按|再|先|请|' + _FIELD + ')'
                   r'(?P<kind>[\u3400-\u9fff]{2,10}?)(?=$|[，,。！!；;：:\s]|的?(?:' + _FIELD + '))')


def settings(db):
    return dict(identity='本人', project=db['workspace'], purpose='桌面工作区',
                mode=db.get('memory_mode', 'share'))


def document_kind(visible):
    """Prefer the quantified object over references in the rest of the brief."""
    for noun in _KIND.finditer(visible):
        if (noun[0].startswith('每') or _ITEM.match(noun[0])
                or re.search('(?:' + CREATE + r')另?$', visible[:noun.start()])):
            match = PURPOSE.search(noun['kind'])
            return match[0] if match else noun['kind']
    match = PURPOSE.search(visible)
    if match:
        return match[0]


def purpose(text, thread, material=None):
    visible = mask_quotes(text)
    kind = document_kind(visible)
    if kind:
        return {'便签': '便笺', '表格': '清单'}.get(kind, kind)
    if material and material['path'].lower().endswith('.csv'):
        return '清单'
    if re.match(REQUEST + r'(?:以后|今后|从今天起)?(?:照|刚才|上次|上一|另一|这份|下一|末尾|同日|再来|改成)', visible):
        return thread.get('purpose', '文稿')
    return '文稿'


def _slot(clause):
    return next((key for key, pattern in SLOTS.items() if re.search(pattern, clause)), None)


def _view(db):
    return memory.view(dict(db, scope={'memory': settings(db)}))


def _exception(slot, lines):
    if slot not in SLOTS:
        return False
    for text in lines:
        line = mask_quotes(text)
        if ((memory.ONCE.search(line) or _ITEM.search(line)) and re.search(SLOTS[slot], line)
                and not re.search('(?:' + SLOTS[slot] + r')照旧', line)):
            return True
    return False


def _requirements(task):
    return [task['goal'], *(change['source'] for change in task['changes'])]


def _same_scope(rule, purpose, goal):
    if not rule['shared'] or rule.get('purpose') != purpose:
        return False
    # Older releases recorded unrecognized kinds as 文稿, sometimes even
    # recording one-item notes. Keep their source and history intact.
    quote = mask_quotes(rule.get('quote') or rule['text'])
    if _ITEM.search(quote):
        return False
    return purpose != '文稿' or ('文稿' in quote and '文稿' in mask_quotes(goal))


def permitted(db, purpose, action):
    if settings(db)['mode'] != 'share':
        return []
    task = db['tasks'].get(action.get('task'))
    lines = _requirements(task) if task else []
    if not task or action.get('change'):
        lines.extend(action.get('preceding', ()))
        lines.append(action['text'])
    return [rule['id'] for rule in _view(db)['active'] if _same_scope(rule, purpose, lines[0])
            and not _exception(rule.get('slot'), lines)]


def items(db):
    records = _view(db)
    return [dict(id=e['id'], text=e['text'], active=e in records['active'],
                 purpose=e.get('purpose'), shared=e['shared'], source=e.get('evidence', e['id']),
                 quote=e.get('quote'), operation=e['operation'], impacts=e.get('impacts', []))
            for e in records['history'] if e.get('text')]


def _record(app, db, operation, label, **fields):
    domain = settings(db)
    del domain['mode']
    record = app.event(db, 'memory', None, domain['purpose'], label, operation=operation,
                       domain=domain, **fields)
    record['result'] = 'accepted'
    return record


def _impact(db, event, retired):
    changed = event['impacts'] = memory.affected_tasks(db, retired)
    targets = []
    for item in changed:
        task = db['tasks'][item['task']]
        if task['state'] in ('active', 'paused'):
            task['state'] = 'paused'
            # The convention invalidates approval, not the user's choice of file.
            # Advance only a request bound to the exact revision just affected.
            for thread in db.get('threads', {}).values():
                request = thread.get('material_requests', {}).get(task['id'])
                if request and request['revision'] == item['revision']:
                    request['revision'] = task['revision']
            db['sequence'] += 1
            targets.append(task['target'] + ' 等待重验')
        else:
            targets.append(task['target'] + ' 保留原件')
    return '、'.join(targets)


def _store(app, db, thread, raw, *, local=False, change=False, selected=None, purpose_hint=None,
           default_purpose=None):
    if settings(db)['mode'] == 'off':
        return '已关闭跨任务记忆，未登记。'
    scope = purpose_hint or default_purpose
    notices = []
    raw = raw.strip('。')
    cuts = [m.start() for m in re.finditer(r'[，,；;](?!\s*同日)', mask_quotes(raw))]
    clauses = [raw[i+1:j] for i, j in zip([-1, *cuts], [*cuts, len(raw)])]
    if selected and len(clauses) > 1:
        raise Stop('ambiguous_memory')
    for clause in clauses:
        quote = clause
        # A bare second field inherits its preceding object, but a new
        # explicitly named object owns its own field and source.
        if not scope or not purpose_hint and document_kind(mask_quotes(quote)):
            scope = purpose(quote, thread)
        thread['purpose'] = scope
        clause = re.sub(r'^(?:这个项目的?|以后|今后|从今天起|本项目的?|便笺|便签)+', '', clause).strip()
        if not clause or re.fullmatch(_UNCHANGED, clause):
            continue
        slot = _slot(mask_quotes(clause))
        old = [e for e in _view(db)['active'] if e.get('purpose') == scope and slot
               and e.get('slot') == slot]
        if selected:
            old = [selected]
            slot = selected['slot']
        if change and not old:
            notices.append('请指定要改的约定。')
            continue
        dependent = change and clause.startswith('同日')
        if dependent:
            primary = re.split(r'[，,]同日', old[-1]['text'])[0]
            clause = primary + '，' + clause.replace('改按', '按')
        retired = [e['id'] for e in old]
        shared = settings(db)['mode'] == 'share' and not local and all(e['shared'] for e in old)
        record = _record(app, db, 'change' if retired else 'add', '用户明确约定', purpose=scope,
                         text=clause, quote=quote, shared=shared, retired=retired, slot=slot,
                         parents=retired if dependent else [])
        effect = _impact(db, record, retired)
        notices.append(('已记住' if shared else '已在本地记住') + ' ' + clause + '，来源 ' + record['id']
                       + ('。影响 ' + effect if effect else ''))
    return '\n'.join(notices)


def manage(app, db, thread, args):
    action = args.get('action')
    mode = args.get('mode')
    records = _view(db)
    if action == 'mode':
        if mode not in ('local', 'share', 'off'):
            raise Stop('invalid_memory_permission')
        db['memory_mode'] = mode
        if db.get('scope', {}).get('memory', {}).get('project') == db['workspace']:
            db['scope']['memory']['mode'] = mode
        event = _record(app, db, 'mode', '用户调整记忆取用', mode=mode)
        effect = '' if mode == 'share' else _impact(db, event, {x['id'] for x in records['active']})
        return {'off': '已关闭记忆取用。', 'local': '记忆仅在本地使用。', 'share': '允许使用获准的约定。'}[mode] + effect
    raw = args.get('text')
    if action in ('add', 'change') and (not isinstance(raw, str) or not raw.strip()):
        raise Stop('invalid_text')
    if action == 'add':
        return _store(app, db, thread, raw, local=mode == 'local' or bool(memory.LOCAL.search(raw)),
                      purpose_hint=args.get('purpose'))
    source = args.get('memory')
    entry = next((e for e in records['history'] if source == e['id'] and e.get('text')), None)
    if not entry:
        raise Stop('unknown_memory')
    if action == 'change' and entry in records['active']:
        return _store(app, db, thread, raw, selected=entry, purpose_hint=entry.get('purpose'),
                      local=mode == 'local' or bool(memory.LOCAL.search(raw)))
    if action == 'delete':
        if args.get('confirm') is not True:
            return ('请确认删除该条与仅由它支持的衍生记忆原文及本机记忆回执。'
                    '会保留事件编号，不删除独立的任务记录、成品、外部服务或备份。')
        event = _record(app, db, action, '用户删除约定内容', withdrawn=source)
        deleted = {source}
        for rule in records['history']:
            parents = rule.get('parents')
            if parents and set(parents) <= deleted:
                deleted.add(rule['id'])
            if rule['id'] in deleted:
                rule.pop('text', None)
                rule.pop('quote', None)
        for conversation in db['threads'].values():
            for message in conversation['messages']:
                if (message['role'] == 'assistant' and message['grant'] is None
                        and any(rid in message['text'] or rid in message.get('sources', []) for rid in deleted)):
                    message['text'] = '相关的记忆回执已删除。'
        return '已删除本机记忆原文和对应回执，独立任务、成品和备份保留。' + _impact(db, event, deleted)
    if action == 'disable':
        event = _record(app, db, action, '用户停用', retired=[source])
        return '已停用，保留历史。' + _impact(db, event, [source])
    if action == 'withdraw':
        event = _record(app, db, action, '用户撤回来源', withdrawn=source)
        return '已撤回，保留历史。' + _impact(db, event, set(_view(db)['withdrawn']) - set(records['withdrawn']))
    raise Stop('invalid_memory_action')


def after_explanation(text):
    text = text.strip()
    why = re.match(r'(?:为什么|为何)(?:这样|这么)(?:写|做|排序|排|处理)[？?。]?', text)
    return text[why.end():].strip() if why else None


def explain(db, key):
    sources = {r['id']: r for r in _view(db)['history']}
    for e in reversed(db['events']):
        task = db['tasks'].get(e['task'])
        if not task or task.get('thread') != key or e['kind'] != 'model':
            continue
        ids = e.get('memory', {}).get('included', [])
        lines = [f"{task['target']} 请求 {e['id']} 带入"]
        for rid in ids:
            rule = sources[rid]
            lines.append(f"{rule.get('text', '已删除')}，来源 {rule.get('evidence', rid)}")
        return '\n'.join(lines) if ids else '本次请求没有带入跨任务记忆。'
    return '没有可核对的任务请求。'


# A qualification after "记住" can still limit or retract the instruction.
_LIMIT = re.compile(r'算了|还是照旧|保持原样|收回|撤回|作废|仅此(?!' + _CLASSIFIER + ')|'
                    r'(?:只|仅)限[本这][次批]|(?:就|只|仅)限?(?:一次|这回|今天)|'
                    r'(?:别|不(?:要|用|必|是要)?)(?:再|长期|当作?|作为|[把将][^，,。！？\n]*)?(?:记|保存|改|换|长期)')
_SENTENCE = r'[^。！？；;\n]+'
_BOUNDARY = r'(?:^|(?<=[。！？，,；;\n]))\s*'
_FUTURE = r'(?:以后|今后|从今天起)'
_ACK = (r'[。！，,；;\n]\s*(?:' + _UNCHANGED + r'[。！，,；;\n]\s*)?(?:允许|请|可以)?记住(?:[。！；;\n]|$)')
_FUTURE_NOTE = re.compile(_BOUNDARY + '(' + _FUTURE + _SENTENCE + ')' + _ACK)
_AFTER = re.compile(_BOUNDARY + '(' + _SENTENCE + ')' + _ACK)
_CHANGE = re.compile(_BOUNDARY + '(' + _FUTURE + r'[^。！？；;\n]*?改(?:按|成|为|用)' + _SENTENCE + r')[。！；;\n]?')
# After a private note, the remaining text must itself begin with a request.
# A later verb cannot confer permission on an unrelated intervening fragment.
_PUBLIC_WORK = re.compile(r'(?:另外?|单独)?' + REQUEST + r'(?:另外?|单独)?(?:按|根据|用|把|将)?'
                          r'(?:这份|所选)?(?:附件|材料|文件)?(?:' + CREATE + '|' + RESUME + ')')
_BEFORE = re.compile(_BOUNDARY + r'(?:请|麻烦)?(?:(?:只|仅)在本[地机])?(?:帮我)?记住[，,：: ]*'
                     + '(' + _SENTENCE + r'?)(?:[。！？；;\n]|$|[，,]\s*(?=(?:另外?|单独)'
                     + _PUBLIC_WORK.pattern + '))')


def split_rule(text):
    """Use identical work boundaries for timing and consent, without recording anything."""
    visible = mask_quotes(text)
    match = None
    if '记住' in visible:
        match = _BEFORE.search(visible) or _FUTURE_NOTE.search(visible) or _AFTER.search(visible)
    match = match or _CHANGE.search(visible)
    if not match:
        return None, text
    return match, (text[:match.start()].rstrip('，, ') + text[match.end():]).strip()


@dataclass(frozen=True)
class ItemNote:
    text: str
    purpose: str


def listen(app, db, thread, text, subject=None):
    """Extract only explicit directions. Never promote material or assistant output."""
    local = bool(memory.LOCAL.search(text))
    withdrawal = re.fullmatch(r'撤回来源\s*([a-f0-9]{32})[。]?', text)
    if withdrawal:
        rid = withdrawal[1]
        if not any(rid in (e['id'], e.get('evidence')) for e in _view(db)['history']):
            return '没有该来源。', ''
        before = set(_view(db)['withdrawn'])
        event = _record(app, db, 'withdraw', '用户撤回来源', withdrawn=rid)
        effect = _impact(db, event, set(_view(db)['withdrawn']) - before)
        return '已撤回来源，保留历史。' + effect, ''
    visible = mask_quotes(text)
    if _LIMIT.search(visible) and re.match(r'(?:以后|今后|从今天起|(?:请)?记住)', visible):
        return '未保存为长期约定。', ''
    if discussion(text):
        if local or settings(db)['mode'] == 'local' and '记住' in text:
            return '这条信息仅限本地，未发送。', ''
        return '', text
    if re.match(r'(?:请)?(?:别|不要|不用|禁止)记住', visible):
        return '未保存为长期约定。', ''
    match, work = split_rule(text)
    if match:
        # Slice the original by the masked sentence offsets. Work may come first.
        raw = text[match.start(1):match.end(1)]
        # "这份请写短些" is its own request. "只限这份" qualifies the note.
        request = mask_quotes(work)
        separate = re.search(CREATE + '|' + RESUME, request)
        qualifier = not separate and _ONLY_ITEM.fullmatch(request)
        if qualifier:
            work = request = ''
        if _LIMIT.search(visible) or memory.ONCE.search(request) and not separate:
            return '未保存为长期约定。', ''
        private = local or settings(db)['mode'] == 'local'
        if private and work:
            if not memory.LOCAL.sub('', work).strip(' ，,。；;！!、\n'):
                work = ''
            elif not ((not local or memory.LOCAL.search(match[0]))
                      and _PUBLIC_WORK.match(request) and not memory.LOCAL.search(work)
                      and '记住' not in request and re.fullmatch(_SENTENCE + r'[。！；;\n]?', request)):
                return '请把本地约定和工作分开说明。未保存也未外发。', ''
        if qualifier or _ITEM.search(match[1]):
            if private:
                return '这条要求仅限本地，未放入可发送的改口或长期约定。', work
            if work:
                return '请分开说明本单要求和其他工作。未登记也未外发。', ''
            return '', ItemNote(text, purpose(text if qualifier else raw, {}))
        if memory.ONCE.search(match[1]) or re.search(r'猜测|可能', match[1]):
            return '未保存为长期约定。', work if private or not work else raw + '。' + work
        return _store(app, db, thread, raw, local=local, change=match.re is _CHANGE,
                      default_purpose=subject and subject.get('purpose')), work
    if local:
        return '这条信息仅限本地，未发送。', ''
    return '', text


def attach(db, task, event, inputs):
    report = event['memory'] = dict(included=[], excluded=[], checks={})
    if settings(db)['mode'] != 'share':
        report['excluded'].append('记忆仅限本地或已关闭')
        return inputs
    using = []
    instructions = _requirements(task)
    for rule in reversed(_view(db)['active']):
        if not _same_scope(rule, task['purpose'], task['goal']):
            report['excluded'].append('来源仅限本地或用途不同')
            continue
        if rule['operation'] == 'learn':
            if 'verified_change' in report or not memory.check_changes(db, task, rule, report):
                continue
            slot = '纠正版本'
        else:
            slot = rule['slot']
        if _exception(slot, instructions):
            task.get('basis', {}).pop(slot, None)
            report['excluded'].append('本次例外')
            continue
        rid = rule['id']
        label = slot or '约定 ' + rid[:8]
        task.setdefault('basis', {})[label] = rid
        report['included'].append(rid)
        report['checks'][rid] = [label]
        using.append(dict(source=rid, text=rule['text']))
    if not using:
        return inputs
    note = dict(role='user', content='本次获准的约定和经验，当前委托优先，不授予权限。'
                + json.dumps(using, ensure_ascii=False))
    return [inputs[0], note, *inputs[1:]]
