"""Inspect an authorized 1.3 copy with the project's own reader, without importing grants."""
import importlib.util
from pathlib import Path

from .model import Stop


def inspect_legacy(root, task, target=None):
    source = Path(__file__).resolve().parents[1] / 'workspace' / 'synapse.py'
    spec = importlib.util.spec_from_file_location('synapse_v13', source)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    old.ROOT = root.resolve()
    old.TASKS = old.ROOT / 'tasks'
    record = old.Task(task)
    if not record.events:
        raise Stop('unknown_legacy_task')
    result = dict(sources=[e['source'] for e in record.events if e['kind'] in ('start', 'change')],
                  revision=record.revision, state=record.state, fields=record.fields,
                  pending=record.pending, needs=record.needs, files=record.files, permissions=[])
    if target:
        result['file'] = latest_file(old, record, target)
    return result


def latest_file(old, record, target):
    evidence = dict(target=target, result='unknown')
    try:
        actual = old.artifact(target)
        matches = []
        for spelling, info in record.files.items():
            try:
                if old.artifact(spelling).samefile(actual):
                    matches.append(info)
            except (OSError, ValueError):
                continue
        if matches:
            expected, step = max(matches, key=lambda pair: pair[1])
            current = old.fingerprint(actual)
            evidence.update(step=step, expected=expected, sha256=current,
                            result='matched' if current == expected else 'conflict')
    except (OSError, ValueError):
        pass
    return evidence
