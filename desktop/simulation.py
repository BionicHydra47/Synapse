"""Local synthetic Responses stream for the isolated rehearsal only."""
from hashlib import sha256
import csv
from io import BytesIO, StringIO
import json
import re
import time
from uuid import uuid4

from runtime.files import ordinary


def tool(name, **fields):
    return dict(type='function_call', namespace='synapse', name=name, call_id='call_' + uuid4().hex,
                arguments=json.dumps(fields))


def inventory(source, instructions, pause):
    """Generate a reply from the authorized rows, independently of Runtime verification."""
    heading, *rows = csv.reader(StringIO(source))
    code = heading.index('编号')
    count = heading.index('数量')
    for row in rows:
        corrections = re.findall(r'(?:(?<![\w-])|(?<=把)|(?<=将)|(?<=编号))' + re.escape(row[code]) +
                                 r'\s*(?:的?数量)?\s*(?:改成|改为|更正为|调整为|换成)\s*(\d+)', instructions)
        if corrections:
            row[count] = corrections[-1]
    if '原表顺序' not in instructions and '归还日' in heading and '归还日' in instructions:
        date = heading.index('归还日')
        tie = heading.index('展柜号') if '同日按展柜号' in instructions and '展柜号' in heading else code
        rows.sort(key=lambda row: (list(map(int,re.findall(r'\d+', row[date]))),row[tie]))
    text = StringIO()
    out = csv.writer(text, lineterminator='\n')
    out.writerow(heading)
    if pause:
        out.writerows(rows[:2 if re.search('两行|二行|2行',instructions) else 1])
    else:
        out.writerows(rows)
        total = ['']*len(heading)
        total[0] = '合计'
        total[count] = str(sum(int(row[count]) for row in rows))
        out.writerow(total)
    return text.getvalue()


def work(inputs, task):
    if task['source'] and inputs[-1].get('type') != 'function_call_output':
        return tool('read', target=task['source'])
    goal = task['goal']
    pause = bool(re.search('暂停|就停|先停|然后停',goal)) and task['revision'] == 1
    source = inputs[-1]['output'] if task['source'] else goal
    changes = [c['source'] for c in task['changes']]
    rules = '\n'.join(i['content'] for i in inputs if i.get('content','').startswith('本次获准的约定和经验'))
    clock = r'[零一二三四五六七八九十两0-9]{1,3}点半?'
    for change in changes:
        when = (re.search(r'(?:改成|改为|推迟到|提前到|调整为)\s*(' + clock + ')', change)
                or re.fullmatch(r'\s*(' + clock + r')[，,]\s*先记(?:下|着)[。！!]?\s*', change))
        if when:
            source = re.sub(clock + r'(?=[^。\n]*集合)', when[1], source, count=1)
    date = re.search(r'\d+\s*月\s*\d+\s*日[，,]', source)
    content = source
    if source.startswith('编号,') and '数量' in source.partition('\n')[0]:
        content = inventory(source,'\n'.join([rules,goal,*changes]),pause)
    elif date:
        head = date[0][:-1] + '\n' if '首行' in rules and '日期' in rules else ''
        main, mark, detail = source[date.end():].partition('。')
        label = '下一步\n' if '下一步' in rules else '待办\n' if '待办' in rules else ''
        content = head + main + mark
        if not pause and detail:
            content += '\n' + label + detail
    elif pause:
        content = source.partition('。')[0] + '。'
    return tool('write', target=task['target'], revision=task['revision'], content=content,
                pause=pause, checked=['正文'], reason='本机模拟生成，需自行审阅。')


def answer(inputs):
    for item in inputs:
        if item.get('content', '').startswith('当前获准的委托。'):
            return work(inputs, json.loads(item['content'].split('。',1)[1]))
    text = inputs[-1]['content']
    previous = [item['content'] for item in inputs if item.get('role') == 'assistant']
    if '第二种' in text and any('行动' in item for item in previous):
        reply = '第二种先说行动，再按人列出要做的事。先不动笔。'
    elif any(word in text for word in ['便笺', '便签', '两种', '写法']):
        reply = '第一种按时间梳理经过。第二种先说行动，再列出各自要做的事。'
    else:
        reply = '已在模拟会话收到：' + text[:160]
    return dict(type='message', role='assistant', phase='final_answer',
                content=[dict(type='output_text', text=reply)])


def transport(config, home):
    delay = min(30, max(0, config.get('delayMs', 0) / 1000))

    def receive(request, action):
        # Test directories contain synthetic inputs only. Never log HTTP headers.
        receipt = dict(at=time.time(), id=action['id'], trigger=action['trigger'], task=action['task'],
                       sha256=sha256(request.data).hexdigest(), body=json.loads(request.data))
        with ordinary(home / 'received.jsonl').open('ab') as output:
            output.write((json.dumps(receipt,ensure_ascii=False)+'\n').encode())
        if delay:
            time.sleep(delay)
        if config.get('rateLimited') is True:
            reply = BytesIO(b'{"error":{"code":"rate_limit_exceeded"}}')
            reply.status = 429
            reply.headers = {}
            return reply
        return respond(request, action)
    return receive


def respond(request, action):
    inputs = json.loads(request.data)['input']
    response = dict(status='completed', output=[answer(inputs)])
    event = dict(type='response.completed', response=response)
    reply = BytesIO(('data: ' + json.dumps(event) + '\n\ndata: [DONE]\n\n').encode())
    reply.status = 200
    reply.headers = {}
    return reply
