"""Synapse's own Windows installation and OAuth account."""
import base64
from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import msvcrt
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from channel import INVALID_REFRESH, InterruptedSuccess, Stop


ISSUER = 'https://auth.openai.com'
RESOURCE = 'https://api.openai.com/v1'
TOKEN = ISSUER + '/api/accounts/oauth/token'
DYNAMIC = 'dynamic_agent_client'
DIRECT = 'chatgpt.tokens.use.direct'
SCOPE = f'openid profile email offline_access resource.invoke {DIRECT}'


class Blob(ct.Structure):
    _fields_ = [('size', ct.c_uint32), ('data', ct.c_void_p)]


def dpapi(data, *, decrypt=False):
    # CurrentUser, CRYPTPROTECT_UI_FORBIDDEN. Never persist unencrypted JSON.
    raw = ct.create_string_buffer(data)
    source = Blob(len(data), ct.addressof(raw))
    result = Blob()
    api = ct.windll.crypt32
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not fn(ct.byref(source), None, None, None, None, 1, ct.byref(result)):
        raise Stop('storage_protection_failed')
    try:
        return ct.string_at(result.data, result.size)
    finally:
        ct.memset(result.data, 0, result.size)
        ct.windll.kernel32.LocalFree(ct.c_void_p(result.data))


def _replace_session(path, sealed):
    pending = path.with_name('pending.dpapi')
    with pending.open('wb') as out:
        out.write(sealed)
        out.flush()
        os.fsync(out.fileno())
    # Windows readers may briefly deny delete sharing on either file.
    # Keep the installation lock and retry only this sealed replacement.
    for attempt in range(6):
        try:
            os.replace(pending, path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(.05)


# The CRT maps both contention and access denied to EACCES. Only wait for a byte lock.
_lock_file = ct.WinDLL('kernel32', use_last_error=True).LockFile
_lock_file.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
_lock_file.restype = wintypes.BOOL
ERROR_LOCK_VIOLATION = 33


def _wait_for_session_lock(lock):
    handle = msvcrt.get_osfhandle(lock.fileno())
    offset = lock.tell()  # Match the CRT lock at the append handle's current position.
    deadline = time.monotonic() + .2
    while not _lock_file(handle, offset, offset >> 32, 1, 0):
        if ct.get_last_error() != ERROR_LOCK_VIOLATION:
            raise Stop('connection_busy')
        time.sleep(.01)
        if time.monotonic() >= deadline:
            raise Stop('connection_busy')


@contextmanager
def installation(home, *, wait_for_lock=False):
    """Serialize registration and refresh even across Windows processes."""
    home.mkdir(parents=True, exist_ok=True)
    with (home / 'session.lock').open('a+b') as lock:
        if wait_for_lock:
            _wait_for_session_lock(lock)
        else:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise Stop('connection_busy')
        path = home / 'session.dpapi'
        saved = dpapi(path.read_bytes(), decrypt=True) if path.exists() else b'{}'
        state = json.loads(saved)

        def save():
            nonlocal saved
            data = json.dumps(state).encode()
            try:
                _replace_session(path, dpapi(data))
            except (Stop, OSError) as error:
                # The public report must describe the last committed reservation
                # and verification state, never the rejected candidate.
                state.clear()
                state.update(json.loads(saved))
                if isinstance(error, Stop):
                    raise
                raise Stop('local_io_failure') from None
            saved = data

        if not state:
            state['host'] = uuid4().urn
            save()
        yield state, save


def authorize(state, open_browser, consent):
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    params = dict(client_id=state.get('client', DYNAMIC), ext_agent_host_id=state['host'],
                  resource=RESOURCE, response_type='code', scope=SCOPE,
                  state=secrets.token_urlsafe(), nonce=secrets.token_urlsafe(),
                  code_challenge_method='S256',
                  code_challenge=base64.urlsafe_b64encode(digest).decode().rstrip('='))
    if 'client' not in state:
        params['agent_name_hint'] = 'Synapse'
    elif consent:
        params['prompt'] = 'consent'
    done = threading.Event()
    query = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            request = urlsplit(self.path)
            if request.path != '/auth/callback' or self.headers.get('Host') != host or done.is_set():
                self.send_error(404)
                return
            query.update(parse_qs(request.query, keep_blank_values=True))
            done.set()  # Closing the tab must not lose an already delivered callback.
            self.send_response(200)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.end_headers()
            self.wfile.write('请回到 Synapse 查看授权结果。可以关闭本页。'.encode())

    class Local(HTTPServer):
        allow_reuse_address = False

        def get_request(self):
            sock, address = super().get_request()
            sock.settimeout(3)
            return sock, address

        def handle_error(self, *args):
            pass  # Never send the callback to stderr.

    with Local(('127.0.0.1', 0), Callback) as server:
        host = f'127.0.0.1:{server.server_port}'
        params['redirect_uri'] = f'http://{host}/auth/callback'
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            open_browser(ISSUER + '/api/accounts/authorize?' + urlencode(params))
            if not done.wait(300):
                raise Stop('login_timeout')
        finally:
            server.shutdown()
            thread.join()
    if query.get('state') != [params['state']]:
        raise Stop('invalid_state')
    if 'error' in query:
        raise Stop('access_denied' if query['error'] == ['access_denied'] else 'oauth_error')
    return query, verifier, params


def decode(part):
    return base64.b64decode(part + '=' * (-len(part) % 4), altchars=b'-_', validate=True)


def identity(channel, token, client, now, nonce=None):
    header, payload, signature = token.split('.')
    head = json.loads(decode(header))
    if head.get('alg') != 'RS256' or not head.get('kid') or 'crit' in head:
        raise Stop('invalid_signature')
    keys = channel.json(ISSUER + '/.well-known/jwks.json')['keys']
    matches = [k for k in keys if k.get('kid') == head['kid'] and k.get('kty') == 'RSA'
               and k.get('alg', 'RS256') == 'RS256' and k.get('use', 'sig') == 'sig']
    if len(matches) != 1:
        raise Stop('unknown_signing_key')
    package = Path(__file__).resolve().parents[1]
    if Path(sys.executable).resolve() == package / 'python' / 'python.exe':
        node = package / 'node' / 'node.exe'
    else:
        node = Path(os.environ['ProgramFiles']) / 'nodejs' / 'node.exe'
    verify = Path(__file__).with_name('verify.cjs')
    result = subprocess.run([node, verify], timeout=10, capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                            env={'SystemRoot': os.environ['SystemRoot']},
                            input=json.dumps([matches[0], f'{header}.{payload}', signature]).encode())
    if result.returncode or result.stdout != b'valid':
        raise Stop('invalid_signature')
    claims = json.loads(decode(payload))
    audience = claims.get('aud')
    if audience != client and audience != [client]:
        raise Stop('wrong_audience')
    if claims.get('iss') != ISSUER or claims.get('azp', client) != client:
        raise Stop('wrong_issuer_or_client')
    if (type(claims.get('exp')) is not int or claims['exp'] <= now()
            or type(claims.get('iat')) is not int or not 0 < claims['iat'] <= now() + 60
            or claims['iat'] >= claims['exp'] or claims.get('nbf', 0) > now()):
        raise Stop('invalid_identity_time')
    if nonce is not None and claims.get('nonce') != nonce:
        raise Stop('wrong_nonce')
    if not isinstance(claims.get('sub'), str) or not claims['sub']:
        raise Stop('missing_subject')
    return claims['sub']


def credentials(reply, now):
    if (not isinstance(reply, dict) or not isinstance(reply.get('token_type'), str)
            or reply['token_type'].lower() != 'bearer'
            or not isinstance(reply.get('access_token'), str) or not reply['access_token'].strip()
            or not isinstance(reply.get('scope', ''), str)
            or type(reply.get('expires_in')) is not int or reply['expires_in'] <= 0):
        raise Stop('invalid_token_response')
    return dict(access=reply['access_token'], refresh=reply.get('refresh_token'),
                expires=now() + reply['expires_in'], scopes=reply.get('scope', '').split())


def login(state, save, channel, open_browser, now, consent):
    query, verifier, params = authorize(state, open_browser, consent)
    ids = query.get('client_id', [state.get('client')])
    if len(ids) != 1 or not ids[0] or ids[0] == DYNAMIC or state.get('client', ids[0]) != ids[0]:
        raise Stop('invalid_registration')
    if len(query.get('code', [])) != 1 or not query['code'][0]:
        raise Stop('missing_code')
    client = ids[0]
    state['client'] = client
    save()  # Keep the issued registration even if code exchange needs a fresh login.
    reply = channel.json(TOKEN, form=dict(grant_type='authorization_code', code=query['code'][0],
                                         redirect_uri=params['redirect_uri'], client_id=client,
                                         code_verifier=verifier, resource=RESOURCE))
    subject = identity(channel, reply['id_token'], client, now, params['nonce'])
    if state.get('subject', subject) != subject:
        raise Stop('account_mismatch')
    state.update(subject=subject, tokens=credentials(reply, now), connection=uuid4().hex)
    save()


def verify_pending(state, save, channel, now):
    tokens = state['tokens']
    if 'pending_id' in tokens:
        if identity(channel, tokens['pending_id'], state['client'], now) != state['subject']:
            raise Stop('account_mismatch')
        del tokens['pending_id']
        save()


def refresh(state, save, channel, now):
    tokens = state['tokens']
    if tokens.get('refreshing'):
        raise Stop('sign_in_required')
    verify_pending(state, save, channel, now)
    if tokens['expires'] > now() + 60:
        return
    if not tokens.get('refresh'):
        raise Stop('sign_in_required')
    # A crash or failed replacement after exchange must not replay a spent token.
    # Keep the prior sealed identity and mark the exchange before sending.
    tokens['refreshing'] = True
    save()

    def save_rejection():
        try:
            save()
        except Stop as failure:
            # The durable in-progress marker still fences replay. Retain both failures.
            channel.report['http'][-1]['save_error'] = str(failure)

    try:
        reply = channel.json(TOKEN, form=dict(grant_type='refresh_token', client_id=state['client'],
                                             refresh_token=tokens['refresh'], resource=RESOURCE))
    except (ValueError, InterruptedSuccess):
        # HTTP 200 may have spent the old token even if the replacement is unreadable.
        state.pop('tokens')
        save_rejection()
        raise Stop('invalid_token_response') from None
    except Stop as error:
        if str(error) in INVALID_REFRESH:
            state.pop('tokens')
        else:
            del tokens['refreshing']
        save_rejection()
        raise
    # Do not replay a spent refresh token if fetching the signing key fails.
    try:
        renewed = credentials(reply, now)
        if not isinstance(renewed['refresh'], str) or not renewed['refresh'].strip():
            raise Stop('invalid_refresh_response')
    except Stop:
        # A successful exchange may already have consumed the previous refresh token.
        state.pop('tokens')
        save_rejection()
        raise
    if 'id_token' in reply:
        renewed['pending_id'] = reply['id_token']
    state['tokens'] = renewed
    save()
    verify_pending(state, save, channel, now)


def disconnect(state, save, channel):
    tokens = state.pop('tokens', None)
    save()  # From this point even a killed process cannot resume using this grant.
    channel.report['revocation_confirmed'] = False
    if not tokens or not tokens.get('refresh'):
        return
    metadata = channel.json(ISSUER + '/.well-known/openid-configuration')
    revoke = metadata['revocation_endpoint']
    if metadata.get('issuer') != ISSUER or revoke != ISSUER + '/api/accounts/oauth/revoke':
        raise Stop('untrusted_revocation_endpoint')
    form = dict(client_id=state['client'], token_type_hint='refresh_token', token=tokens['refresh'])
    with channel.request(revoke, form=form):
        channel.report['revocation_confirmed'] = True
