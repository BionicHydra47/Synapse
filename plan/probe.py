"""One read-only demonstration on synthetic data."""
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys

from channel import Stop, reject
from connection import RESOURCE


EFFORTS = {'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}


def catalog(channel, access):
    response = channel.json(RESOURCE + '/models', access=access)
    models = []
    for item in response['models']:
        slug = item.get('slug', '')
        if item.get('visibility') != 'list' or not re.fullmatch(r'[\w.-]{1,80}', slug, re.ASCII):
            continue
        display = item.get('display_name', slug)
        levels = item.get('supported_reasoning_levels') or item.get('supported_reasoning_efforts')
        levels = [v.get('effort') if isinstance(v, dict) else v for v in (levels or [])]
        models.append(dict(slug=slug, name=display if re.fullmatch(r'[\w .()+-]{1,80}', display) else slug,
                           efforts=[v for v in levels if v in EFFORTS] or None))
    astra = next((m for m in models if '6.3-astra' in m['slug'].lower()
                  or '6.3 astra' in m['name'].lower()), None)
    channel.report.update(models=models, astra_6_3='listed' if astra else 'not_listed',
                          astra_max='listed' if astra and 'max' in (astra['efforts'] or []) else 'unknown')
    return models


def choose(models, model, effort):
    item = next((m for m in models if m['slug'] == model), None)
    if item is None:
        raise Stop('model_not_listed')
    if effort is not None and effort not in (item['efforts'] or []):
        raise Stop('effort_not_listed')


TOOL = {'type': 'namespace', 'name': 'synapse', 'description': 'Local synthetic test data',
        'tools': [{'type': 'function', 'name': 'read_value', 'description': 'Read the synthetic sample',
                   'strict': True, 'parameters': {'type': 'object', 'required': ['key'],
                   'properties': {'key': {'type': 'string', 'enum': ['sample']}},
                   'additionalProperties': False}}]}


def complete(stream, event):
    data = []
    for line in stream:
        line = line.rstrip(b'\r\n')
        if line.startswith(b'data:'):
            data.append(line[5:].lstrip())
        elif not line and data:
            raw = b'\n'.join(data)
            data.clear()
            if raw == b'[DONE]':
                break
            item = json.loads(raw)
            kind = item['type']
            if kind == 'response.completed':
                result = item['response']
                if result['status'] != 'completed' or result.get('error'):
                    raise Stop('inconsistent_completion')
                return result
            if kind in ('response.failed', 'response.incomplete', 'error'):
                reject(item.get('response', {'error': item}), event, kind)
    raise Stop('stream_interrupted')


def tool_arguments(raw, error='invalid_parameters'):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise Stop(error)
        return obj

    try:
        return json.loads(raw, object_pairs_hook=unique)
    except (TypeError, ValueError):
        raise Stop(error) from None


def tool_call(items, folder, report):
    calls = [item for item in items if item['type'] == 'function_call']
    if len(calls) != 1 or any(item['type'] not in ('function_call', 'reasoning', 'message') for item in items):
        raise Stop('expected_one_call')
    call = calls[0]
    call_id = call.get('call_id', '')
    if (call.get('namespace') != 'synapse' or call.get('name') != 'read_value'
            or call.get('status', 'completed') != 'completed'
            or not re.fullmatch(r'call_[\w-]{1,100}', call_id, re.ASCII)
            or tool_arguments(call.get('arguments'), 'unapproved_tool_call') != {'key': 'sample'}):
        raise Stop('unapproved_tool_call')
    report['call'] = dict(tool='synapse.read_value', arguments={'key': 'sample'}, call_id=call_id)
    runner = Path(__file__).with_name('read_value.py')
    result = subprocess.run([sys.executable, '-I', '-S', '-B', runner, folder, call_id],
                            timeout=10, capture_output=True)
    if result.returncode or not re.fullmatch(b'[0-9a-f]{24}', result.stdout):
        raise Stop('tool_failed')
    return dict(type='function_call_output', call_id=call_id, output=result.stdout.decode('ascii'))


def final_answer(items):
    if any(item['type'] not in ('reasoning', 'message') for item in items):
        raise Stop('unexpected_output')
    messages = [item for item in items if item['type'] == 'message'
                and item.get('phase') in (None, 'final_answer') and item['role'] == 'assistant']
    if len(messages) != 1 or messages[0].get('status', 'completed') != 'completed':
        raise Stop('missing_final_answer')
    parts = messages[0]['content']
    if any(p['type'] != 'output_text' for p in parts):
        raise Stop('non_text_answer')
    return ''.join(p['text'] for p in parts).strip()


def trial(channel, state, save, folder, model, effort, now):
    report = channel.report
    report.update(rounds=[], requested_model=model, requested_effort=effort,
                  tool_round_trip='unverified', attribution='unknown')
    sample = secrets.token_hex(12)
    (folder / 'sample.txt').write_text(sample, encoding='ascii')
    prompt = 'Call synapse.read_value once with key sample. Reply with only its exact returned value.'
    body = dict(model=model, input=[dict(role='user', content=prompt)], tools=[TOOL],
                store=False, stream=True, tool_choice='required', parallel_tool_calls=False)
    if effort:
        body['reasoning'] = {'effort': effort}
    for attempt in (1, 2):
        if state['tokens']['expires'] <= now():
            raise Stop('expired_during_trial')
        # Persist before dispatch, including failed and ambiguous attempts.
        state['attempts'] = attempt
        save()
        report['install_attempts'] = attempt
        with channel.request(RESOURCE + '/responses', access=state['tokens']['access'], body=body) as reply:
            result = complete(reply, report['http'][-1])
        usage = result.get('usage') or {}
        returned = result.get('model', '')
        level = (result.get('reasoning') or {}).get('effort')
        report['rounds'].append(dict(
            completed=True, returned_model=returned if re.fullmatch(r'[\w.-]{1,80}', returned, re.ASCII) else None,
            returned_effort=level if level in EFFORTS else None,
            usage={k: usage[k] if type(usage.get(k)) is int else None
                   for k in ('input_tokens', 'output_tokens', 'total_tokens')}))
        if attempt == 1:
            output = tool_call(result['output'], folder, report)
            if output['output'] != sample:
                raise Stop('sample_changed')
            body['input'].extend(result['output'])
            body['input'].append(output)
            body['tool_choice'] = 'none'
        else:
            if final_answer(result['output']) != sample:
                raise Stop('answer_mismatch')
            report.update(answer=sample, tool_round_trip='verified')
