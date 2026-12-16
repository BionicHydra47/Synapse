"""Compare a trusted setup, its Git inputs and fresh installations before launching them."""
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def inventory(root):
    return {file.relative_to(root).as_posix(): digest(file)
            for file in root.rglob('*') if file.is_file()}


def check(folder, source, setup_hash, installs):
    setup = folder / 'SynapseSetup.exe'
    launcher = folder / 'Synapse.exe'
    payload = folder / 'payload'
    manifest = payload / 'files.sha256'
    archive = folder / 'payload.zip'
    assert re.fullmatch('[a-f0-9]{40}', source)
    assert digest(setup) == setup_hash.lower()
    image = setup.read_bytes()
    assert launcher.read_bytes() in image and archive.read_bytes() in image
    hashes = {str(path.relative_to(folder)): digest(path) for path in (setup, launcher, manifest, archive)}
    assert hashes == json.loads((folder / 'sha256.json').read_bytes())
    build = json.loads((payload / 'build.json').read_bytes())
    assert build['source'] == source and build['fixture'] is None
    expected = {'files.sha256': digest(manifest)}
    for line in manifest.read_text('utf-8').splitlines():
        checksum, name = line.split('  ', 1)
        assert name not in expected
        expected[name] = checksum
    assert inventory(payload) == expected, 'unpacked program differs from inventory'
    with ZipFile(archive) as package:
        assert len(package.namelist()) == len(expected)
        assert {name: sha256(package.read(name)).hexdigest() for name in package.namelist()} == expected
    sources = [name for name in expected if name.startswith(('desktop/', 'runtime/', 'plan/', 'workspace/'))]
    sources.append('Slogan.txt')
    inputs = ['windows/' + name for name in ('Setup.cs', 'Launch.cs', 'Site.cs', 'Window.cs', 'app.manifest', 'Synapse.ico')]
    for name in sources + inputs:
        root = folder if name in inputs else payload
        original = subprocess.check_output(['git', 'show', source + ':' + name], cwd=Path(__file__).resolve().parents[2])
        assert (root / name).read_bytes() == original, name
    print('source', source, 'fixture', build['fixture'], 'git', len(sources), 'compiler inputs', len(inputs))
    print('hashes', hashes, 'payload files', len(expected) - 1, flush=True)
    for app in installs:
        current = (app / 'current').read_text().strip()
        assert re.fullmatch(expected['files.sha256'] + '-[a-f0-9]{8}', current)
        assert digest(app / 'Synapse.exe') == hashes['Synapse.exe'], 'fresh launcher differs'
        assert inventory(app / 'versions' / current) == expected, 'installed program differs'
        print('verified fresh installation', app, current, flush=True)


if __name__ == '__main__':
    package, source, checksum, *apps = sys.argv[1:]
    check(Path(package).resolve(), source, checksum, [Path(app).resolve() for app in apps])
