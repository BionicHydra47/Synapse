"""Exercise a real installer in a dedicated synthetic directory created by install.py."""
from pathlib import Path
import subprocess
import sys

evidence = Path(sys.argv[1]).resolve()
installer = evidence / '发行 甲/SynapseSetup.exe'
target = evidence / '专用 安装'
pointer = (target / 'current').read_text().strip()
subprocess.run([installer, '--install', target], check=True, timeout=90)
assert (target / 'current').read_text().strip() == pointer, 'a healthy identical version was replaced'
print('repeat installation reused checked version', flush=True)

version = target / 'versions' / pointer
with subprocess.Popen([version / 'python/python.exe', '-I', '-S', '-B', '-c', 'print(1,flush=True); input()'],
                      stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
    try:
        assert worker.stdout.readline().strip() == b'1'
        attempt = subprocess.run([installer, '--install', target], capture_output=True, timeout=20)
        assert attempt.returncode != 0, 'busy worker not detected'
    finally:
        worker.communicate(input=b'\n')
print('running package interpreter blocked installation', flush=True)
