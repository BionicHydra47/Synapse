"""B04-only pipe and origin fixture. No application or account imports."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
from threading import Thread


def send(**data):
    sys.stdout.buffer.write(json.dumps(data).encode() + b'\n')
    sys.stdout.buffer.flush()


config = json.loads(sys.stdin.buffer.readline())
if config.get('op') != 'start' or config.get('mode') != 'simulation':
    send(ok=False, message='此测试包只允许 --simulation <空白测试目录>')
    raise SystemExit(1)
root = Path(config['root'])
root.mkdir(exist_ok=True)
sequence = len(list(root.glob('ready-*.json'))) + 1
code = secrets.token_urlsafe(32)


class Page(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != '/':
            return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write((Path(__file__).parent / 'web/index.html').read_bytes())

    def do_POST(self):
        global code
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if (self.path != '/api/session' or self.headers.get('Origin') != origin or not code
                or data != {'launch': code}):
            return self.send_error(403)
        code = None
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{"ok":true,"token":"fixture"}')
        info = dict(pid=os.getpid(), python=sys.executable, port=server.server_port,
                    ua=self.headers.get('User-Agent'))
        temp = root / f'pending-{sequence}.json'
        temp.write_text(json.dumps(info), encoding='utf-8')
        temp.rename(root / f'ready-{sequence}.json')
        if sequence == 2:
            send(op='exited')


with ThreadingHTTPServer(('127.0.0.1', 0), Page) as server:
    origin = f'http://127.0.0.1:{server.server_port}'
    Thread(target=server.serve_forever, daemon=True).start()
    send(ok=True, origin=origin, launch=code)
    denied = False
    for line in sys.stdin.buffer:
        if json.loads(line) == {'op': 'close'}:
            if not denied:
                denied = True
                send(ok=False, code='unsaved', message='草稿未能保存，请重试')
                (root / 'close-denied').touch()
                continue
            send(ok=True, background=False)
            break
    server.shutdown()
