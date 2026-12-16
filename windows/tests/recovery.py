"""A new synthetic install, no removal. Reject foreign directories, broken archives and unsafe switching."""
from pathlib import Path
import subprocess
import sys

package, evidence = (Path(x).resolve() for x in sys.argv[1:])
installer = package / 'SynapseSetup.exe'
evidence.mkdir()
foreign = evidence / '其他项目'
foreign.mkdir()
(foreign / 'mine.txt').write_bytes(b'other-project')
assert subprocess.run([installer, '--install', foreign], capture_output=True).returncode
assert [x.name for x in foreign.iterdir()] == ['mine.txt']
target = evidence / '测试 应用'
def install():
    subprocess.run([installer, '--install', target], check=True, timeout=90)
    return (target / 'current').read_text().strip()

original = install()
archive = (package / 'payload.zip').read_bytes()
image = bytearray(installer.read_bytes())
offset = image.index(archive)
image[offset + len(archive) // 2] ^= 128
broken = evidence / 'broken.exe'
broken.write_bytes(image)
assert subprocess.run([broken, '--install', target], capture_output=True, timeout=90).returncode
assert (target / 'current').read_text().strip() == original
print('foreign directory and corrupt archive rejected; active version retained', flush=True)
before = target / 'versions' / original
page = before / 'desktop/web/index.html'
mine = before / 'my-work.txt'
mine.write_bytes(b'new file')
page.write_bytes(b'user edited copy')
repaired = install()
assert repaired != original and page.read_bytes() == b'user edited copy'
assert (target / 'versions' / repaired / 'desktop/web/index.html').read_bytes() == (
    package / 'payload/desktop/web/index.html').read_bytes()
assert subprocess.run([installer, '--rollback', target], capture_output=True).returncode
assert (target / 'current').read_text().strip() == repaired
print('repair switched to checked copy; damaged rollback refused', flush=True)
preview = subprocess.run([installer, '--preview-uninstall', target], check=True, capture_output=True)
# Two releases plus launcher and both pointers. Omit the altered page and the unrelated added file.
release_count = sum(p.is_file() for p in (package / 'payload').rglob('*'))
assert int(preview.stdout) == release_count * 2 + 3 - 1, preview.stdout
assert page.read_bytes() == b'user edited copy' and mine.read_bytes() == b'new file'
assert install() == repaired
print('preview only; preserved user changes and confirmed reinstall', flush=True)

entry = target / 'Synapse.exe'
edited = bytearray(entry.read_bytes())
edited[-1] ^= 1
entry.write_bytes(edited)
pointers = {name: (target / name).read_bytes() for name in ('current', 'previous')}
for action in ('--install', '--preview-uninstall'):
    attempt = subprocess.run([installer, action, target], capture_output=True, timeout=90)
    assert attempt.returncode != 0, action
    assert entry.read_bytes() == edited
    assert all((target / name).read_bytes() == data for name, data in pointers.items())
print('altered launcher blocked installation and removal preview; pointers and launcher preserved', flush=True)
