"""Assemble a Windows x64 per-user installer from the tracked app and pinned offline archives."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEPS = {
    'python': ('https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip',
               '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'),
    'node': ('https://nodejs.org/dist/v24.24.0/node-v24.24.0-win-x64.zip',
             '97cde0e6f2bfc44422cdb37ea507ca06f257b8bd70852ee532d44684e46561fc'),
    'webview2': ('https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4370.26/'
                 'microsoft.web.webview2.1.0.4370.26.nupkg',
                 '1c0dacac84b70109b3fd42f90c53a0ba942abc3a87590d7a4e0ccd86e4a06cf4'),
}
CSC = Path(os.environ['ProgramFiles']) / 'Microsoft Visual Studio/2022/Community/MSBuild/Current/Bin/Roslyn/csc.exe'
FX = Path(os.environ['SystemRoot']) / 'Microsoft.NET/Framework64/v4.0.30319'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def dependencies(cache, stage):
    for key, (url, digest) in DEPS.items():
        path = cache / url.split('/')[-1]
        if sha(path) != digest:
            raise ValueError(f'{key} SHA-256 校验失败')
        with zipfile.ZipFile(path) as archive:
            if key == 'python':
                archive.extractall(stage / 'python')
                continue
            if key == 'node':
                items = {'node-v24.24.0-win-x64/' + name: 'node/' + name for name in ('node.exe', 'LICENSE')}
            else:
                items = {'lib/net462/' + name: name for name in
                         ('Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll')}
                items['runtimes/win-x64/native/WebView2Loader.dll'] = 'WebView2Loader.dll'
                items.update({name: 'webview2/' + name for name in ('LICENSE.txt', 'NOTICE.txt')})
            for source, dest in items.items():
                target = stage / dest
                target.parent.mkdir(exist_ok=True)
                with archive.open(source) as src, target.open('xb') as dst:
                    shutil.copyfileobj(src, dst)


def git(*args):
    return subprocess.check_output(['git', *args], cwd=REPO)


def application(stage, fixture, revision):
    if not fixture and git('status', '--porcelain', '--', 'windows', 'desktop', 'runtime', 'plan',
                           'workspace/synapse.py', 'Slogan.txt'):
        raise ValueError('先提交交付范围内的改动，再构建正式安装包。')
    names = git('ls-tree', '-r', '--name-only', '-z', revision).decode().strip('\0').split('\0')
    selected = []
    for name in names:
        path = Path(name)
        if name in ('plan/verify.cjs', 'workspace/synapse.py', 'Slogan.txt') or (
                path.parent.as_posix() in ('plan', 'runtime', 'desktop') and path.suffix == '.py') or (
                name.startswith('desktop/web/') and path.suffix in
                {'.html', '.js', '.css', '.svg', '.woff2', '.png', '.webp', '.ico', '.txt'}):
            if fixture and name.startswith('desktop/'):
                continue
            selected.append(name)
    if fixture:
        # A separate product fixture, never selected implicitly when real sources are missing.
        shutil.copytree(HERE / 'tests/fixture', stage / 'desktop', ignore=shutil.ignore_patterns('__pycache__'))
    for name in selected:
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(git('show', revision + ':' + name))
    for name in ('desktop/__main__.py', 'desktop/web/index.html', 'runtime/__main__.py',
                 'plan/connection.py', 'plan/verify.cjs'):
        if not (stage / name).is_file():
            raise ValueError('缺少 ' + name)
    (stage / 'build.json').write_text(json.dumps(
        dict(source=revision, fixture=fixture, dependencies=DEPS), indent=2) + '\n', encoding='utf-8')


def compiler_inputs(out, revision):
    # Roslyn embeds the manifest verbatim. Even a clean checkout can change its line endings.
    inputs = out / 'windows'
    inputs.mkdir()
    for name in ('Site.cs', 'Launch.cs', 'Window.cs', 'Setup.cs', 'app.manifest', 'Synapse.ico'):
        (inputs / name).write_bytes(git('show', f'{revision}:windows/{name}'))
    return inputs


def compile_app(inputs, output, sources, *, refs=(), resources=()):
    libs = ('mscorlib', 'System', 'System.Core', 'System.Windows.Forms', 'System.Drawing',
            'System.IO.Compression', 'System.Web.Extensions')
    subprocess.run([CSC, '/nologo', '/noconfig', '/nostdlib+', '/platform:x64', '/target:winexe',
                    '/deterministic+', '/optimize+', '/utf8output', '/codepage:65001', '/out:' + str(output),
                    '/win32manifest:' + str(inputs / 'app.manifest'), '/win32icon:' + str(inputs / 'Synapse.ico'),
                    *('/r:' + str(FX / (x + '.dll')) for x in libs), *('/r:' + str(x) for x in refs),
                    *('/resource:' + str(x) + ',' + x.name for x in resources),
                    *(str(inputs / name) for name in sources)], cwd=output.parent, check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--fixture', nargs='?', const='B04', choices=['B04', 'B04-next'], help='明确改用 B04 握手替身，禁止正式使用')
    opts = parser.parse_args()
    out = opts.output.resolve()
    out.mkdir(parents=True)
    stage = out / 'payload'
    stage.mkdir()
    revision = git('rev-parse', 'HEAD').decode().strip()
    application(stage, opts.fixture, revision)
    inputs = HERE if opts.fixture else compiler_inputs(out, revision)
    dependencies(opts.cache, stage)
    launcher = out / 'Synapse.exe'
    compile_app(inputs, launcher, ['Site.cs', 'Launch.cs'])
    compile_app(inputs, stage / 'Window.exe', ['Window.cs'], refs=sorted(stage.glob('Microsoft.*.dll')))
    files = sorted(path for path in stage.rglob('*') if path.is_file())
    manifest = stage / 'files.sha256'
    manifest.write_text(''.join(f'{sha(path)}  {path.relative_to(stage).as_posix()}\n' for path in files),
                        encoding='utf-8', newline='\n')
    archive = out / 'payload.zip'
    with zipfile.ZipFile(archive, 'x') as payload:
        for path in [manifest, *files]:
            payload.writestr(zipfile.ZipInfo(path.relative_to(stage).as_posix()), path.read_bytes(),
                             compress_type=zipfile.ZIP_DEFLATED, compresslevel=5)
    pins = out / 'Pins.cs'
    pins.write_text('static class Pins { public const string Payload = "' + sha(archive) +
                    '", Launcher = "' + sha(launcher) + '", Manifest = "' + sha(manifest) + '"; }',
                    encoding='ascii')
    package = out / 'SynapseSetup.exe'
    compile_app(inputs, package, ['Site.cs', 'Setup.cs', pins], resources=[archive, launcher])
    info = {str(path.relative_to(out)): sha(path) for path in (manifest, launcher, archive, package)}
    (out / 'sha256.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
    print(package, info[package.name], flush=True)


if __name__ == '__main__':
    main()
