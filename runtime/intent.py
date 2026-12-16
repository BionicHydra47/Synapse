"""Local consent is grounded in the current user turn, never model or file text."""
from dataclasses import dataclass
from pathlib import Path
import re

SLOTS = {'日期': r'首行|日期|开头|首段', '结尾': r'结尾|末尾|结语|最后|待办|下一步',
         '顺序': r'排序|顺序|同日|按编号|先后|归还日|升序|降序'}
DOCUMENT = r'短文|清单|便笺|便签|文章|诗歌|通知|报告|邮件|大纲|周报|计划|摘要|邀请函'
_POLITE = r'(?:请|麻烦)?(?:你|帮我)?'
_OBJECT = r'(?:[这那下]一?份)?(?:' + DOCUMENT + r'|稿子|原稿|草稿|文稿|稿件)?'
CREATE = (r'写|制作|做(?:出|一|好|成|前)|起草|拟|整理|生成|创作|撰|编|保存|(?:另)?存[成到为]|'
          r'交付|归纳|翻译|输出|留在这里')
REQUEST = _POLITE + r'(?:(?:现在|立即|马上)就?)?'
RESUME = r'继续|接着|恢复|接续|往下做'
_EDIT = r'改(?:成|为|按|用|到|一下)|更正|纠正|换(?:成|到|为)|先记(?:下|着)'
_NO = r'(?:别|不(?:要|用|必|准)?|禁止)'
_ACT = '|'.join((CREATE, RESUME, _EDIT, '做|动手|动笔|执行'))
_HOLD = re.compile(_OBJECT + r'(?:先|暂时)?' + _NO + r'(?:再|马上)?(?:' + _ACT + ')')


# Keep a placeholder so removing quoted material cannot join unrelated verbs.
QUOTED = re.compile(r'“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|"[^"]*"|\'[^\']*\'')
DISCUSS = re.compile(r'[？?]|吗(?=$|[，,。！])|是不是|要不要|能不能|能否|可否|适不适合|'
                     r'(?:只|仅|先)(?:是|想)?(?:聊|谈|商量)|讨论|(?:怎么|如何)(?:把|将|写|改|整理)|'
                     r'举(?:个|一)?例|例句|转述|(?:说|问|提到)[：:\s]*□|写法|只查|只读|只问|'
                     r'(?:^|[，,。；;\n])\s*(?:请|麻烦)?(?:你|帮我)?(?:只|仅|先)?(?:解释|说明原因|为什么|为何)|'
                     r'(?:没(?:有)?|不是)(?:说|让|要|请)|'
                     r'如果|假如|假设|要是|是否|会不会|例如|比如|^□|先等等|先别|先不|'
                     + _NO + r'(?:再|马上|[把将][^，,。；;！？\n]*)?(?:' + _ACT + ')')


# Omitting a field in this item does not cancel the whole assignment.
OMIT_FIELD = re.compile(r'(?:别|不(?:要|用)?)写(?=' + '|'.join(SLOTS.values()) + ')')


def instructions(text):
    return OMIT_FIELD.sub('略去', QUOTED.sub('□', text.strip()))


def mask_quotes(text):
    """Keep character positions for extracting literal values and boundaries."""
    return QUOTED.sub(lambda m: '□' * len(m[0]), text)


def current_work(text):
    """Keep a hold on one object from becoming the subject of a different job."""
    visible = mask_quotes(text)
    held = re.match(r'[^，,。!！；;\n]*(?:先放着|先搁着|(?:先|暂时)?(?:别|不(?:要|用)?)'
                    r'(?:动|写|做|继续|处理|改)(?:了)?)\s*[，,。!！；;\n]\s*'
                    r'(?=(?:另|单独))', visible)
    if held and re.search(CREATE, visible[held.end():]):
        return text[held.end():]
    return text


def discussion(text):
    visible = instructions(text)
    if DISCUSS.search(visible):
        return True
    # The user supplied a separate object to transform in this reply. There
    # is no implicit reference to a paused draft, even when it is selected.
    request = re.split(r'[：:\n]', visible, maxsplit=1)[0]
    transform = re.search(r'改|换成|翻译', request)
    if not transform or re.search(r'存[成到为]|保存|另写|另做|生成|写入|输出', request):
        return False
    subject = request[:transform.start()]
    separate = re.search(r'另外|另一|单独|另行', subject)
    sample = re.search(r'(?:下面|以下|下列|这|另一|另外一)(?:这)?[一两二三]?(?:句|段|行|短语|文字)', subject)
    return bool(sample and (separate or request != visible or '□' in subject)
                or separate and re.search(r'[把将]\s*□', subject))


# A time governing an action belongs to the instruction. A time used as a
# value ("集合改到明天", "明天的集合时间") belongs to the document.
_DURATION = r'[一二两三四五六七八九十几半\d]+\s*个?(?:天|周|小时|分钟|秒)'
_WHEN = (r'(?:请|麻烦)?(?:你|帮我)?(?:到|在|留到)?(?:明[天早晚日]|后天|今晚|下个?月|下?(?:周|星期)[一二三四五六日天末]|下周|下星期|'
         r'稍后|过会儿?|晚点|改天|回头|再?过' + _DURATION + '|' + _DURATION + r'(?:之|以)?后)'
         r'(?:早上|上午|下午|晚上)?(?:[一二两三四五六七八九十\d]+点半?)?')
_LATER = re.compile(_WHEN + r'(?=$|[\s，,]|再|才|请|你|帮我|把|将|按|重新|核对|继续|接着|恢复|接续|处理|改|写|整理|做)')
_CLAUSES = re.compile(r'[^，,。!！；;\n]+')
# Recognize a calendar reference as a constraint on a verb. Inferring a
# timestamp from an event elsewhere in the manuscript would be unsafe.
_CALENDAR_ACTION = re.compile(
    r'\s*' + _POLITE + _OBJECT + r'(?:等到?|到|在)?(?:那天|当天|当日|届时|那时|(?:\d{4}年)?\d{1,2}月\d{1,2}[日号])'
    r'(?:凌晨|早上|上午|中午|下午|晚上)?(?:[一二两三四五六七八九十\d]+[点时:：](?:半|\d+分?)?)?'
    r'[\s，,]*(?:再|才|准时)?(?=' + _POLITE + '(?:' + _ACT + '))')
_WAIT = re.compile(r'(?:但(?:是)?|不过)?(?:要|需(?:要)?)?' + _POLITE + _OBJECT + r'(?:先)?(?:等|待(?!办)|收到.+后)|'
                   r'(?!请|你|先|麻烦|帮我)(?:[^把将]+[把将].+|.+(?:确认|同意|批准|回复|答复))(?:之|以)?后')
_DISPATCH = re.compile(
    r'\s*' + _POLITE + r'(?:先)?(?P<explicit>定时|排期|到点|后台执行)?(?P<object>' + _OBJECT + r')(?:等到?|到|在|再?过)?\s*'
    r'(?:(?P<count>\d{1,4}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九半])'
    r'\s*个?(?P<unit>秒|分钟|小时)(?:[之以]?后|(?=[，,再]))|'
    r'(?P<day>今天|明天|后天|今晚|明晚|明早|今早)?\s*(?P<part>凌晨|早上|上午|中午|下午|晚上)?'
    r'\s*(?P<hour>[零一二两三四五六七八九十\d]{1,3})[点时：:](?P<minute>半|[零一二三四五六七八九十\d]{1,3}分?)?)'
    r'[\s，,]*(?:再|才|准时)?(?=' + _POLITE + r'(?:按|根据|照|用|把|将|在后台|' + _ACT + '))')


def dispatch_time(text):
    """Only a time governing the request can open a one-shot approval."""
    visible = mask_quotes(text)
    found = None
    for clause in _CLAUSES.finditer(visible):
        if not found:
            match = _DISPATCH.match(visible, clause.start())
            if match and (match['count'] or match['day'] or match['part'] or match['explicit']):
                found = match
                continue
        # An unresolved precondition anywhere in the request precludes a timer.
        if (_CALENDAR_ACTION.match(visible, clause.start()) or _WAIT.match(clause[0].strip())
                or (not found and not correction(clause[0], ()))):
            return None
    return found


def timed_action(text):
    """Route a scheduled action without treating the time as a document name."""
    match = dispatch_time(text)
    if match:
        return text[:match.start()] + match['object'] + text[match.end():]
    match = _LATER.match(text)
    return text[match.end():].lstrip(' ，,').removeprefix('再') if match else text


def before_wait(text):
    """Keep an independent present correction before a deferred continuation."""
    visible = instructions(text)
    if not re.search(_ACT + '|改', visible):
        return text
    talking = discussion(visible)
    # Check whole clauses before separating "并继续" or "核对后继续".
    masked = mask_quotes(text)
    for clause in _CLAUSES.finditer(masked):
        part = clause[0].strip()
        if talking:
            wait = _HOLD.match(part) and re.search(r'先记(?:着|下)', visible)
        else:
            wait = _CALENDAR_ACTION.match(masked, clause.start()) or _LATER.match(part) or _WAIT.match(part)
        if wait:
            return text[:clause.start()].rstrip('，,。!！；; \n')
    return text


def wait_notice(text):
    masked = mask_quotes(text)
    if any(_CALENDAR_ACTION.match(masked, clause.start()) or _LATER.match(clause[0].strip())
           for clause in _CLAUSES.finditer(masked)):
        return ('未执行，也未排期。按本机时区，允许从哪天几点开始，最晚何时截止？'
                '请将委托和正文单独写出，在“安排一次后台工作”附上这两个时间，再核对并批准。')
    return '执行条件还未确定，未执行也未排期。条件满足后，请明确说要继续哪件工作。'


_REASSIGN = re.compile(REQUEST + r'(?:把|将)?(?P<subject>[^，,。；;！？\n]+?)'
                       r'改(?!成|为|按|用|到)[\u3400-\u9fff]{1,3}?(?:到|至|给|往|在|向|于)\s*[^，,。；;！？\s]+')


def mentions(task, subject):
    return any(subject in line for line in [task['goal'], *(c['source'] for c in task['changes'])])


def reassignment_targets(text, choices):
    """A subject and a manuscript name must resolve to the *same* draft."""
    visible = instructions(text)
    if discussion(visible) or not re.search(RESUME + '|先记', visible):
        return None
    subjects = [m['subject'] for part in _CLAUSES.findall(visible)
                if (m := _REASSIGN.match(part.strip()))]
    if subjects:
        return [task for task in choices if all(mentions(task, name) for name in subjects)]


def correction(text, choices):
    """Clear edits, or a new value for a subject already in this task."""
    visible = instructions(text)
    if discussion(visible):
        return False
    if re.search(_EDIT, visible):
        return True
    transfer = _REASSIGN.match(visible)
    if transfer:
        return any(mentions(task, transfer['subject']) for task in choices)
    # A shared subject alone is not a correction ("我在东厅看到一幅画").
    # Require a reassignment and a subject anchored to the original task.
    match = re.match(r'(?:请)?(?:把|将)?([^，,。；;！？]*?)(?:调整|推迟|提前|顺延|延后|挪|移|转)'
                     r'(?:到|至|为)\s*\S+', visible)
    if not match:
        return False
    subject = match[1].strip()
    if not subject:
        return len(choices) == 1
    return any(mentions(task, subject[:2]) for task in choices)


def selected(choices, text):
    # Only an actual answer to the choice resolves it. "第二个是做什么的？"
    # must not inherit the previous request to resume.
    value = re.sub(r'^(?:请|就)?(?:选|继续)?\s*', '', text.strip().rstrip('。!！'))
    matches = [t for t in choices if value in (t['id'], t['target'], Path(t['target']).stem + '那份')]
    if len(matches) == 1:
        return matches[0]
    ordinal = re.fullmatch(r'第?([一二三四五六七八九1-9])(?:个|件|份|项|单|张|篇|条)?', value)
    if ordinal:
        digit = ordinal[1]
        index = int(digit) - 1 if digit.isdigit() else '一二三四五六七八九'.index(digit)
        if index < len(choices):
            return choices[index]


@dataclass(frozen=True)
class Resume:
    task: dict | None
    details: bool


def resume_command(text, choices=()):
    # A command must occupy a whole clause. A quotation or a named subject
    # that merely contains the verb cannot authorize a write to a paused task.
    if discussion(text) or re.search(r'(?:先|只|仅|暂时)记(?:着|下|住|录)|继续(?:保持)?暂停|'
                 r'(?:不|别|禁止|暂停|等我)[^，,。！？\n]{0,8}(?:继续|接着|恢复|接续|做完)', text):
        return None
    clauses = re.split(r'[，,。!！；;\n]|并(?=继续)|(?<=核对)后(?=继续)', QUOTED.sub('□', text))
    for index, clause in enumerate(clauses):
        match = re.fullmatch(REQUEST + '(?:' + RESUME + r'|把剩下的做完)(.*?)(?:吧|一下)?', clause.strip())
        if not match:
            continue
        target = match[1].strip()
        named = selected(choices, target)
        if (target in ('', '做', '办', '写', '处理', '完成', '做完', '写完')
                or re.fullmatch(r'(?:把|将)?(?:原稿|草稿|稿子|这份|那份|剩下的)(?:写完|做完|完成)', target)
                or named):
            details = [part.strip() for i, part in enumerate(clauses) if i != index and part.strip()]
            details = [part for part in details if not re.fullmatch(r'(?:好|行|可以)(?:了|的)?|现在', part)]
            # Do not take a single clause out of a longer statement. Other
            # clauses must describe the edit or explicitly keep the same plan.
            if all(correction(part, choices) or re.fullmatch(
                    r'.+不变|(?:仍|还)?(?:按|照|换)(?:原|这|上|新).+|.+重新核对', part) for part in details):
                return Resume(named, bool(details))


def explicit_resume(text, choices=()):
    return before_wait(text) == text and resume_command(text, choices) is not None
