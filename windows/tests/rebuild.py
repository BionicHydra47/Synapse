"""Build one release from two clean checkouts and compare the actual distribution bytes."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


cache, other, evidence = (Path(arg).resolve() for arg in sys.argv[1:])
repo = Path(__file__).resolve().parents[2]
assert not repo.samefile(other), 'use another checkout of the same commit'
evidence.mkdir()
builds = []
for checkout, name in ((repo, '发行 甲'), (other, '发行 乙')):
    output = evidence / name
    subprocess.run([sys.executable, '-I', '-S', '-B', '-X', 'utf8', checkout / 'windows/build.py',
                    '--cache', cache, '--output', output], cwd=checkout, check=True)
    source = json.loads((output / 'payload/build.json').read_text(encoding='utf-8'))
    assert source['fixture'] is None
    hashes = {}
    for artifact in ('Synapse.exe', 'payload/Window.exe', 'payload/files.sha256', 'payload.zip', 'SynapseSetup.exe'):
        with (output / artifact).open('rb') as stream:
            hashes[artifact] = hashlib.file_digest(stream, 'sha256').hexdigest()
    print(checkout, source['source'], hashes, flush=True)
    builds.append((source['source'], hashes))

(first, a), (second, b) = builds
assert first == second, 'use the same commit in both checkouts'
assert a == b, [name for name in a if a[name] != b[name]]
print('identical launcher, window, inventory, payload and installer', flush=True)
