"""Loopback only. Never log query strings, body, origin secrets or exceptions."""
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import json
from pathlib import Path
import re
import secrets
from threading import Thread, Lock

from .service import Stop, failure


WEB = Path(__file__).parent / 'web'
TYPES = {'.html':'text/html; charset=utf-8', '.css':'text/css', '.js':'text/javascript',
         '.svg':'image/svg+xml', '.woff2':'font/woff2', '.png':'image/png', '.ico':'image/x-icon'}


class Listener(ThreadingHTTPServer):
    allow_reuse_address = False

    def replace_page(self):
        with self.gate:
            self.token = None
            self.launch = 'resume.' + secrets.token_urlsafe(32)
            return self.launch

    def handle_error(self, *args):
        pass


class Page(BaseHTTPRequestHandler):
    timeout = 8

    def log_message(self, *args):
        pass

    def only(self, header):
        values = self.headers.get_all(header, [])
        return values[0] if len(values) == 1 else ''

    def respond(self, status, content, kind='application/json'):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        name = 'index.html' if self.path == '/' else self.path[1:]
        file = WEB / name
        if (self.only('Host') == self.server.host and self.path.startswith('/')
                and re.fullmatch(r'[\w.-]+(?:/[\w.-]+)*', name)
                and file.suffix in TYPES and file.resolve().is_relative_to(WEB.resolve())
                and file.is_file()):
            return self.respond(200, file.read_bytes(), TYPES[file.suffix])
        self.respond(404, b'{}')

    def do_POST(self):
        try:
            if self.only('Host') != self.server.host or self.only('Origin') != self.server.origin:
                raise Stop('forbidden')
            if (self.headers.get_content_type() != 'application/json' or 'Transfer-Encoding' in self.headers
                    or not 0 < (length := int(self.only('Content-Length'))) <= 1024 * 1024):
                raise Stop('invalid_request')
            data = json.loads(self.rfile.read(length).decode('utf-8'))
            if not isinstance(data, dict):
                raise Stop('invalid_request')
            if self.path == '/api/session':
                with self.server.gate:
                    if not self.server.launch or data.get('launch') != self.server.launch:
                        raise Stop('forbidden')
                    self.server.launch = None
                    self.server.token = secrets.token_urlsafe(32)
                    result = dict(token=self.server.token)
            elif (self.path == '/api/action' and (token := self.server.token)
                  and secrets.compare_digest(self.only('X-Synapse-Session'), token)):
                result = self.server.service.action(data)
            else:
                raise Stop('forbidden')
            payload = dict(ok=True, data=result)
        except Exception as exc:
            payload = failure(exc)
        try:
            self.respond(200 if payload['ok'] else 403 if payload['code'] == 'forbidden' else 400,
                         json.dumps(payload, ensure_ascii=False).encode())
        finally:
            if payload['ok'] and data.get('op') == 'exit' and result.get('exited'):
                self.server.events.put('exited')


def listen(service):
    server = Listener(('127.0.0.1', 0), Page)
    server.host = f'127.0.0.1:{server.server_port}'
    server.origin = 'http://' + server.host
    server.gate = Lock()
    server.service = service
    server.launch = secrets.token_urlsafe(32)
    server.token = None
    Thread(target=server.serve_forever, args=(.05,), daemon=True).start()
    return server
