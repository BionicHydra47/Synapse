"""Perform a real upgrade and rollback in new folders; keep all versions and synthetic evidence."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys

first, second, evidence = (Path(x).resolve() for x in sys.argv[1:])
evidence.mkdir()
app = evidence / '桌面 程序'
root = evidence / '模拟 资料'
for name in ('work/task', 'ui/draft', 'work/budget', 'work/memory', 'work/output/result', 'plan/session.dpapi'):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('合成样本 ' + name, encoding='utf-8')

def hashes():
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}

baseline = hashes()
print('synthetic files', baseline, flush=True)

def entry(setup, action):
    sub = subprocess.run([setup, action, app], timeout=90, capture_output=True)
    assert sub.returncode == 0, (action, sub.returncode, sub.stderr)
    assert hashes() == baseline, action
    return (app / 'current').read_text().strip()

a = entry(first, '--install')
b = entry(second, '--install')
assert a != b and (app / 'previous').read_text().strip() == a
print('upgrade', a, '->', b, flush=True)
assert entry(second, '--rollback') == a
assert entry(second, '--rollback') == b
print('rollback and switch back preserved six files', flush=True)

# Both version trees are intact. Only replace the private copy of the launcher
# with inert text. Invoke the verified installer, never the altered entry.
changed = shutil.copytree(app, evidence / '入口已修改的副本')
marker = b'not an executable - isolated maintenance regression'
(changed / 'Synapse.exe').write_bytes(marker)
rollback = subprocess.run([second, '--rollback', changed], timeout=90, capture_output=True)
current = (changed / 'current').read_text().strip()
previous = (changed / 'previous').read_text().strip()
print('altered entry rollback', rollback.returncode, 'pointers', current, previous, flush=True)
assert rollback.returncode != 0 and (current, previous) == (b, a)
assert (changed / 'Synapse.exe').read_bytes() == marker and hashes() == baseline
print('changed entry rejected before rollback, both versions and synthetic data retained', flush=True)
