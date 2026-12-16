"""All OpenAI traffic goes through one non-retrying, non-redirecting channel."""
from contextlib import contextmanager
from http.client import HTTPException
import json
import re
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class Stop(Exception):
    """Only sanitized reason codes cross the CLI boundary."""


class InterruptedSuccess(Stop):
    """HTTP 200 arrived, but the response was interrupted."""


INVALID_REFRESH = {'invalid_grant', 'invalid_refresh_token', 'token_expired', 'refresh_token_expired',
                   'refresh_token_invalidated', 'refresh_token_reused'}


def reject(body, event, fallback):
    """Keep error classification without saving messages, rejected values or HTML."""
    value = body.get('error') if isinstance(body, dict) else None
    if isinstance(value, dict):
        code, param = value.get('code'), value.get('param')
        if isinstance(param, str) and re.fullmatch(r'[a-z_.\[\]0-9]{1,60}', param):
            event['param'] = param
        event['error_shape'] = 'object'
    else:
        code = value
        event['error_shape'] = 'code' if value else 'detail' if isinstance(body, dict) and 'detail' in body else 'other'
    if isinstance(code, str) and (code in INVALID_REFRESH or code in {'invalid_client', 'invalid_request',
            'insufficient_quota', 'rate_limit_exceeded', 'invalid_token', 'access_denied'}
            or re.fullmatch(r'(subscription_sharing|chatpass_v2)_[a-z_]{1,55}', code)):
        event['code'] = code
        raise Stop(code)
    raise Stop(fallback)


class Channel:
    def __init__(self, send, report, record):
        self.record = record
        self.send = send
        self.report = report
        self.report['http'] = []

    @contextmanager
    def request(self, url, *, form=None, access=None, body=None):
        req = Request(url, data=urlencode(form).encode() if form else None)
        if access:
            req.add_header('Authorization', f'Bearer {access}')
        if body is not None:
            req.data = json.dumps(body).encode()
            req.add_header('Content-Type', 'application/json')
            req.add_header('Accept', 'text/event-stream')
        event = dict(method=req.get_method(), url=url)
        if body is not None:
            event.update(store=body['store'], stream=body['stream'], input_items=len(body['input']))
            if body['input'][-1].get('type') == 'function_call_output':
                event['output_for'] = body['input'][-1]['call_id']
        self.report['http'].append(event)
        self.record()
        try:
            with self.send(req) as reply:
                event['status'] = reply.status
                request_id = reply.headers.get('x-request-id', '')
                if re.fullmatch(r'(req_)?[a-fA-F0-9-]{6,64}', request_id):
                    event['request_id'] = request_id
                if reply.status != 200:
                    try:
                        body = json.loads(reply.read(65536))
                    except ValueError:
                        body = None
                    reject(body, event, f'http_{reply.status}')
                yield reply
        except (OSError, HTTPException):
            if event.get('status') == 200:
                raise InterruptedSuccess('network_interrupted') from None
            raise Stop('network_interrupted') from None

    def json(self, url, **kwargs):
        with self.request(url, **kwargs) as reply:
            return json.load(reply)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def direct(request):
    """Use TLS directly. No API keys, redirects, SDK retries or alternate endpoints."""
    if request.type != 'https' or request.host not in ('auth.openai.com', 'api.openai.com'):
        raise Stop('untrusted_destination')
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        return opener.open(request, timeout=90)
    except HTTPError as error:
        return error
