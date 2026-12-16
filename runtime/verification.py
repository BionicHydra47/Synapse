"""Independent checks for a bounded, tabular quantity list.

Bind the audit to the write intent. Only release it after the observed bytes match.
Never consult the model's checked list or reason.
"""
import csv
from datetime import date
from io import StringIO
import re


def _parse(text):
    return list(csv.reader(StringIO(text), strict=True))


def _conflict(reason):
    return dict(result='conflict', checks={'表格': 'conflict'}, reason=reason)


def _order(db, task, header, rows, instructions):
    basis = task.get('basis', {}).get('顺序')
    rule = next((e.get('text', '') for e in db['events'] if e['id'] == basis), '')
    for line in instructions:
        if '原表顺序' in line or '归还日' in line:
            rule = line
    if '原表顺序' in rule:
        return list(rows)
    if '归还日' not in rule or '归还日' not in header:
        return
    secondary = '展柜号' if '同日按展柜号' in rule else '编号'
    if secondary not in header:
        return

    def key(code):
        row = rows[code]
        parts = re.fullmatch(r'(?:(\d{4})[-/年])?(\d{1,2})[-/月](\d{1,2})日?', row[header.index('归还日')].replace(' ', ''))
        if not parts:
            raise ValueError
        day = date(int(parts[1] or 2000), int(parts[2]), int(parts[3])).toordinal()
        return (-day if re.search(r'降序|从晚到早', rule) else day), row[header.index(secondary)]

    try:
        return sorted(rows, key=key)
    except ValueError:
        return


def inspect(db, task, source, content, pause):
    if task.get('thread') and task['purpose'] != '清单':
        return
    try:
        header, *rows = _parse(source)
        if (len(set(header)) != len(header) or not {'编号', '数量'} <= set(header)
                or not rows or any(len(row) != len(header) for row in rows)):
            return
        idx, count = header.index('编号'), header.index('数量')
        expected = {row[idx]: row for row in rows}
        if (len(expected) != len(rows) or any(not re.fullmatch(r'[\w-]{1,24}', k) for k in expected)
                or any(not re.fullmatch(r'\d{1,12}', row[count]) for row in rows)):
            return
    except (csv.Error, ValueError):
        return
    try:
        actual_header, *actual = _parse(content)
    except (csv.Error, ValueError):
        actual_header = []
    if actual_header != header:
        return _conflict('输出列与原表不一致，无法核对各行和合计。') if task.get('thread') else None
    total = None
    if actual and actual[-1][0:1] in (['合计'], ['总计']):
        summary = actual.pop()
        if len(summary) == len(header) and re.fullmatch(r'\d{1,20}', summary[count]):
            total = int(summary[count])
    if not actual or any(len(row) != len(header) for row in actual):
        return _conflict('输出缺少数据行或列数不一致。')
    seen = [row[idx] for row in actual]
    if len(set(seen)) != len(seen) or not set(seen) <= expected.keys():
        return _conflict('编号重复或存在原表以外的编号。')
    instructions = [task['goal'], *(c['source'] for c in task['changes'])]
    for text in instructions:
        for key, row in expected.items():
            # Chinese verbs can touch a code directly. A suffix of AB or X-B is not B.
            boundary = r'(?:(?<![\w-])|(?<=[把将])|(?<=编号))'
            pattern = boundary + re.escape(key) + r'\s*(?:的?数量)?\s*(?:改成|改为|调整为|更正为|换成)\s*(\d{1,12})(?!\d)'
            for change in re.finditer(pattern, text):
                row[count] = change[1]
    order = _order(db, task, header, expected, instructions)
    first = None
    if pause and task.get('thread') and task['revision'] == 1:
        limit = re.search(r'前\s*([一二两三四五六七八九十]|[1-9]\d{0,4})\s*(?:行|条|项)', task['goal'])
        if limit:
            number = limit[1].replace('两', '二')
            first = int(number) if number.isdigit() else '一二三四五六七八九十'.index(number) + 1
            if order is None:
                order = list(expected)
    partial = pause and len(actual) < len(rows)
    checks = {}
    reasons = []

    def check(label, match, why):
        checks[label] = 'verified' if match else 'conflict'
        if not match:
            reasons.append(why)

    if first is not None:
        check('行项', seen == order[:first], f'本次应只写前 {first} 行，实际行数或编号不符')
    else:
        check('行项', partial or set(seen) == expected.keys(), '缺少原表中的编号')
    check('原表字段', all(row[:count] + row[count+1:] == expected[row[idx]][:count]
                      + expected[row[idx]][count+1:] for row in actual), '非数量字段与原表不一致')
    for row in actual:
        key = row[idx]
        check('数量 ' + key, row[count] == expected[key][count], key + ' 的数量不符')
    required = sum(int(expected[k][count]) for k in seen)
    if total is None and pause:
        checks['合计'] = 'pending'
    else:
        check('合计', total == required, f"合计应为 {required}，实为 {total if total is not None else '缺失或格式有误'}")
    if order is not None:
        check('顺序', seen == order[:len(seen)], '与约定顺序不符')
    elif task.get('thread'):
        checks['顺序'] = 'unverified'
    return dict(checks=checks, result='conflict' if reasons else 'verified',
                reason='。'.join(reasons) or '已对照原表、用户纠正和输出数据行', expected=required, actual=total)


def apply(app, db, task, record):
    review = record['validation']
    audit = app.event(db, 'validation', task, task['target'], review['reason'], write_id=record['id'],
                      input_sha256=task.get('input_sha256'), sha256=record['sha256'], checks=review['checks'])
    task['validation'] = audit['result'] = review['result']
    if task.get('thread') or review['result'] == 'conflict':
        task['checks'] = review['checks']
    if review['result'] == 'conflict':
        # Legacy CLI "done" records the terminal write. Preserve the result and expose
        # conflicting checks independently. Desktop tasks stay open to correction.
        paused = task.get('thread') or record['pause']
        task.update(state='paused' if paused else 'done',
                    next='文件已保存，内容核对有冲突。' + review['reason'] + ('。等待明确继续' if paused else ''))
    elif record['pause']:
        task.update(state='paused', next='已核对草稿中的数据行，等待明确继续')
    else:
        task.update(state='done', next='已交付，逐项核对结果见记录')
