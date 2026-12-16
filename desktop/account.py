"""Public account projection. Credentials stay in the plan installation."""
from hashlib import sha256
from http.client import HTTPConnection
import os
from threading import Event, Lock
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from runtime import Stop
from runtime.files import ordinary
from app import execute
from channel import direct
from connection import DIRECT, installation


def offline(*args):
    raise Stop('simulation_offline')


class Connection:
    def __init__(self, home, ui, config, *, transport=direct, browser=os.startfile):
        self.home = ordinary(home)
        self.simulation = config['mode'] == 'simulation'
        self.report = {}
        self.read_lock = Lock()
        self.transport = offline if self.simulation else transport
        self.browser = offline if self.simulation else browser
        self.confirmation = ordinary(ui / 'credits.confirmed')
        self.cancelled = Event()
        self.callback = None
        if self.simulation and not (self.home / 'session.dpapi').exists():
            self.synthetic_login(config.get('fakeAccount', 'plan_authorized'))
        self.status()

    def synthetic_login(self, kind):
        # No refresh token or browser. Exercise the same DPAPI store and plan status reader.
        with installation(self.home) as (record, save):
            if kind != 'disconnected':
                tokens = dict(access='synthetic-access', scopes=[] if kind == 'identity_only' else [DIRECT],
                              expires=0 if kind == 'expired' else time.time() + 86400 * 365)
                if kind == 'verification_pending':
                    tokens['pending_id'] = 'synthetic-pending'
                record.update(connection=uuid4().hex, tokens=tokens)
                save()

    def plan(self, action):
        result = execute(action, home=self.home, evidence=None, send=self.transport,
                         open_browser=offline if self.simulation else self.open_browser,
                         now=time.time, consent=action == 'login')
        if result.get('error') != 'connection_busy':
            self.report = result
        return result

    def read(self):
        # Polling the UI must not contend with our own short approval reads.
        with self.read_lock:
            return self.plan('status')

    def current(self):
        report = self.read()
        if report.get('error'):
            raise Stop(report['error'])
        return report

    @staticmethod
    def binding(connection):
        return sha256(connection.encode()).hexdigest()

    def confirmed(self, connection):
        return self.simulation or (self.confirmation.is_file()
                                   and self.confirmation.read_text('ascii') == self.binding(connection))

    def status(self):
        report = self.read()
        # Only the display may use the last known state while a request holds the plan lock.
        return self.project(self.report if report.get('error') == 'connection_busy' else report)

    def project(self, report):
        status = report.get('state', 'disconnected')
        expired = report.get('expired', False)
        allowed = status == 'plan_authorized' and not expired
        renewable = report.get('renewable', False)
        confirmed = (allowed or renewable) and self.confirmed(report['connection'])
        message = {'disconnected':'请连接 ChatGPT。可以先查看和修改本机记录。',
                   'identity_only':'已登录，还需在浏览器中允许使用套餐。',
                   'verification_pending':'身份验证尚未完成，请重新连接。',
                   'plan_authorized':'套餐已授权。' + ('已由本人确认点数关闭。' if confirmed
                                                      else '请在 ChatGPT 用量设置核实应用点数已关闭。')}[status]
        if renewable:
            message = '连接已到期。执行已获准的请求时，会尝试续期。'
        elif expired and status == 'plan_authorized':
            message = '登录已到期，请重新连接。'
        if self.simulation:
            message = '模拟套餐，未连接真实账号。' + ('' if allowed else message)
        return dict(loggedIn=status != 'disconnected', authorized=allowed, expired=expired,
                    renewable=renewable, status=status, creditsOff=confirmed, message=message)

    def preview_binding(self):
        if self.simulation:
            return None
        report = self.current()
        if report['state'] == 'plan_authorized' and (not report['expired'] or report['renewable']):
            return self.binding(report['connection'])

    def approve(self, args, expected=None):
        report = self.current()
        status = self.project(report)
        if not (status['authorized'] or status['renewable']):
            raise Stop('no_plan_permission')
        binding = self.binding(report['connection'])
        if expected is not None and binding != expected:
            raise Stop('stale_proposal')
        if not status['creditsOff']:
            if args.get('creditsOff') is not True:
                raise Stop('cost_boundary_required')
            self.confirmation.write_text(binding, encoding='ascii')
        return None if self.simulation else binding

    def require(self, expected, connection):
        if connection is None:
            report = self.current()
            status = self.project(report)
            if not (status['authorized'] or status['renewable']):
                raise Stop('no_plan_permission')
            connection = report['connection']
        if not self.simulation and (not connection or expected != self.binding(connection)
                                    or not self.confirmed(connection)):
            raise Stop('no_request_permission')

    def open_browser(self, url):
        params = parse_qs(urlsplit(url).query)
        self.callback = params['redirect_uri'][0], params['state'][0]
        if self.cancelled.is_set():
            raise Stop('cancelled')
        self.browser(url)

    def cancel(self):
        self.cancelled.set()
        if self.callback:
            # Only our own pending loopback callback can accept this cancellation.
            uri, nonce = self.callback
            target = urlsplit(uri)
            if target.hostname != '127.0.0.1' or target.path != '/auth/callback':
                raise Stop('invalid_state')
            peer = HTTPConnection('127.0.0.1', target.port, timeout=2)
            try:
                peer.request('GET', target.path + '?' + urlencode(dict(state=nonce, error='access_denied')))
                peer.getresponse().read()
            except OSError:
                pass
            finally:
                peer.close()

    def login(self):
        if self.simulation:
            if self.cancelled.is_set():
                raise Stop('cancelled')
            self.synthetic_login('plan_authorized')
        else:
            try:
                report = self.plan('login')
            finally:
                self.callback = None
            if report.get('error'):
                raise Stop(report['error'])
        return dict(account=self.status())

    def disconnect(self):
        result = self.plan('disconnect')
        if result.get('state') != 'disconnected' or result.get('error') in ('connection_busy','local_io_failure'):
            raise Stop(result.get('error') or 'connection_busy')
        revoked = result.get('revocation_confirmed') is True
        return dict(account=self.status(), revocationConfirmed=revoked,
                    text='本机已断开。' + ('已确认远端撤销。' if revoked else '远端撤销未确认。'))
