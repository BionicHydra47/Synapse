"""Run from the worktree with a cache and a fresh evidence directory. No account is opened."""
import hashlib
from pathlib import Path
import subprocess
import sys

cache, evidence = (Path(x).resolve() for x in sys.argv[1:3])
repo = Path(__file__).resolve().parents[2]
evidence.mkdir()
target = evidence / '专用 安装'
package = evidence / '发行 甲'
subprocess.run([sys.executable, '-I', '-S', '-B', '-X', 'utf8', repo / 'windows/build.py',
                '--fixture', *sys.argv[3:], '--cache', cache, '--output', package], check=True)
installer = package / 'SynapseSetup.exe'
subprocess.run([installer, '--install', target], check=True, timeout=90)
assert (target / 'Synapse.exe').is_file()
pointer = (target / 'current').read_text().strip()
version = target / 'versions' / pointer
manifest = version / 'files.sha256'
assert hashlib.sha256(manifest.read_bytes()).hexdigest() == pointer.split('-')[0]
for item in ('python/python.exe', 'node/node.exe', 'desktop/web/index.html', 'runtime/worker.py',
             'plan/verify.cjs', 'Microsoft.Web.WebView2.Core.dll', 'WebView2Loader.dll'):
    assert (version / item).is_file(), item
print('installed', version, flush=True)
