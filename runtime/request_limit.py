"""An explicit service refusal stops one grant and binding, independently of reservations."""
from channel import Stop


def limit_reason(error, http):
    if error in ('insufficient_quota', 'rate_limit_exceeded', 'subscription_sharing_usage_limit_exceeded',
                 'chatpass_v2_usage_limit_exceeded') or any(h.get('status') == 429 for h in http):
        return 'limited'
    if error in ('subscription_sharing_usage_unavailable', 'chatpass_v2_usage_unavailable'):
        return 'unavailable'


def _current(db, grant, binding):
    return grant and grant == db.get('grant') and binding == db.get('scope', {}).get('binding')


def check_limit(db):
    """Check under the workspace lock, both before reserving and just before dispatch."""
    limit = db.get('request_limit')
    if limit and _current(db, limit['grant'], limit['binding']):
        raise Stop('request_limited')


def apply_limit(db, record, grant, binding):
    """Attach the refusal to its event and stop only the original grant and connection."""
    reason = limit_reason(record.get('error'), record.get('http', []))
    record['limit'] = reason
    if not reason or not _current(db, grant, binding):
        return
    remaining = db['remaining']
    record.setdefault('blocked_requests', remaining['requests'])
    remaining['requests'] = 0
    prior = db.get('request_limit')
    if not prior or not _current(db, prior['grant'], prior['binding']):
        db['request_limit'] = dict(grant=grant, binding=binding, event=record['id'], reason=reason)
