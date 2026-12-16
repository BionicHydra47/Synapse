"""Front door to the Synapse ChatGPT plan diagnostic."""
import hashlib
import json
from pathlib import Path
import os
import sys
import subprocess
from uuid import uuid4

from channel import Channel, Stop, direct
from connection import DIRECT, RESOURCE, disconnect, installation, login, refresh
from probe import catalog, choose, trial


def describe(state, report, now):
    tokens = state.get('tokens')
    if not tokens:
        report['state'] = 'disconnected'
        return
    pending = 'pending_id' in tokens or tokens.get('refreshing', False)
    report['plan_scope'] = DIRECT in tokens['scopes'] and not pending
    report['connection'] = state['connection']
    report['state'] = 'plan_authorized' if DIRECT in tokens['scopes'] else 'identity_only'
    if pending:
        report['state'] = 'verification_pending'
    report['expired'] = tokens['expires'] <= now()
    report['renewable'] = bool(report['expired'] and report['plan_scope'] and state.get('subject')
                               and state.get('client') and isinstance(tokens.get('refresh'), str)
                               and tokens['refresh'].strip())
    report['install_attempts'] = state.get('attempts', 0)


def execute(action, *, home, evidence, send, open_browser, now, consent=False,
            credits_off=False, weekly_cap=None, model=None, effort=None):
    report = dict(state='disconnected', usage='https://chatgpt.com/settings/usage', action=action,
                  started=now(), attempts=0, pid=os.getpid(), python=sys.version.split()[0])
    report['source'] = 'direct' if send is direct else 'simulation'
    code = Path(__file__).parent
    files = ('__main__.py', 'app.py', 'channel.py', 'connection.py', 'probe.py', 'read_value.py', 'verify.cjs')
    report['program_sha256'] = hashlib.sha256(b''.join((code / f).read_bytes() for f in files)).hexdigest()
    folder = None
    if evidence:
        report['run'] = uuid4().hex
        folder = evidence / report['run']
        folder.mkdir(parents=True)

    def record(data):
        if folder:
            (folder / 'report.json').write_text(json.dumps(data, indent=2), encoding='utf-8')

    def checkpoint():
        # A pre-send file left by an interruption cannot attest to dispatch.
        event = report['http'][-1]
        event['dispatch'] = 'unknown'
        try:
            record(dict(report, attempts=None) if event['url'] == RESOURCE + '/responses' else report)
        except OSError:
            event['dispatch'] = 'not_sent'
            raise

    def dispatch(request):
        event = report['http'][-1]
        event['dispatch'] = 'attempted'
        if request.full_url == RESOURCE + '/responses':
            report['attempts'] += 1
        reply = send(request)
        event['dispatch'] = 'responded'
        return reply

    channel = Channel(dispatch, report, checkpoint)
    state = {}
    try:
        if action != 'login' and not (home / 'session.dpapi').exists():
            if action == 'status':
                return report
            raise Stop('sign_in_required')
        with installation(home) as (state, save):
            if action == 'login':
                report['registration'] = 'reuse' if 'client' in state else 'new'
                login(state, save, channel, open_browser, now, consent)
                report['identity_verified'] = True
            elif action == 'disconnect':
                disconnect(state, save, channel)
            elif action in ('probe', 'models'):
                if not state.get('tokens'):
                    raise Stop('sign_in_required')
                if DIRECT not in state['tokens']['scopes']:
                    raise Stop('no_plan_permission')
                if credits_off is True and weekly_cap is None:
                    report['cost_boundary'] = 'user_confirmed_app_credits_off'
                elif not credits_off and type(weekly_cap) is int and 0 < weekly_cap < 100:
                    report['cost_boundary'] = {'user_confirmed_app_weekly_cap_percent': weekly_cap}
                else:
                    raise Stop('cost_boundary_required')
                if action == 'probe' and state.get('attempts'):
                    raise Stop('trial_already_started')
                refresh(state, save, channel, now)
                describe(state, report, now)
                if report['state'] != 'plan_authorized':
                    raise Stop('no_plan_permission')
                models = catalog(channel, state['tokens']['access'])
                if action == 'probe':
                    choose(models, model, effort)
                    trial(channel, state, save, folder, model, effort, now)
    except Stop as error:
        report['error'] = str(error)
    except (ValueError, KeyError, TypeError, AttributeError):
        report['error'] = 'invalid_response'
    except (OSError, subprocess.SubprocessError):
        report['error'] = 'local_io_failure'
    except KeyboardInterrupt:
        report['error'] = 'cancelled'
    finally:
        describe(state, report, now)
        report['finished'] = now()
        try:
            record(report)
        except OSError:
            report['report_error'] = 'local_io_failure'
            report.setdefault('error', 'local_io_failure')
    return report
