"""Backups: Healthchecks-style pings, the state of each check, alerts by email, who may manage them."""
import time

import checks
from conftest import ok
from test_wombat import _session_for


def _new(admin, **kw):
    made = ok(admin.post('/api/checks', json={'name': 'NAS', **kw}), 201)
    return next(c for c in made if c['name'] == kw.get('name', 'NAS'))


def _age(check_id, seconds):
    """Move a check and its pings back in time."""
    import db
    with db.transaction() as conn:
        conn.execute('UPDATE checks SET created_at = created_at - ? WHERE id = ?', (seconds, check_id))
        conn.execute('UPDATE check_pings SET at = at - ? WHERE check_id = ?', (seconds, check_id))


def test_pings_like_healthchecks(admin, client):
    c = _new(admin)
    assert c['period'] == 86400 and c['grace'] == 7200 and c['state'] == 'new'
    assert c['url'].endswith('/ping/' + c['uuid'])
    anon = client()       # no sign-in: the UUID is the secret
    r = anon.post(f"/ping/{c['uuid']}/start")
    assert r.status_code == 200 and r.get_data(as_text=True) == 'OK'
    assert ok(admin.get('/api/checks'))[0]['state'] == 'running'
    log = 'borgmatic\n' + 'x' * (150 * 1024)
    assert anon.post(f"/ping/{c['uuid']}", data=log).status_code == 200
    d = ok(admin.get(f"/api/checks/{c['id']}"))
    assert d['state'] == 'ok' and d['last_success']['duration'] is not None
    assert [p['kind'] for p in d['pings']] == ['success', 'start']
    assert d['pings'][0]['size'] == len(log) and len(d['last_log']['body']) == checks.BODY_LIMIT
    # GET works too, exit statuses, upper case UUID, log pings do not change the state
    assert anon.get(f"/ping/{c['uuid'].upper()}/log").status_code == 200
    assert ok(admin.get('/api/checks'))[0]['state'] == 'ok'
    assert anon.get(f"/ping/{c['uuid']}/fail").status_code == 200
    assert ok(admin.get('/api/checks'))[0]['state'] == 'failed'
    assert anon.get(f"/ping/{c['uuid']}/0").status_code == 200
    assert ok(admin.get('/api/checks'))[0]['state'] == 'ok'
    assert anon.post(f"/ping/{c['uuid']}/2", data='Error: repository locked').status_code == 200
    d = ok(admin.get(f"/api/checks/{c['id']}"))
    assert d['state'] == 'failed' and d['pings'][0]['exit_status'] == 2 and d['last_log']['body'] == 'Error: repository locked'
    assert ok(admin.get(f"/api/checks/{c['id']}/pings/{d['pings'][0]['id']}"))['body'] == 'Error: repository locked'
    # unknown and malformed addresses
    assert anon.get('/ping/00000000-0000-4000-8000-000000000000').status_code == 404
    assert anon.get(f"/ping/{c['uuid']}/nope").status_code == 400
    assert anon.get('/api/checks').status_code == 401


def test_states_over_time(admin, client):
    c = _new(admin, period=3600, grace=600)
    anon = client()
    now = time.time()
    get = lambda: ok(admin.get('/api/checks'))[0]['state']
    _age(c['id'], 3600 + 601)
    assert get() == 'late'                       # created long ago and never pinged
    anon.get(f"/ping/{c['uuid']}")
    assert get() == 'ok'
    _age(c['id'], 3600 + 601)
    assert get() == 'late'
    anon.get(f"/ping/{c['uuid']}/start")
    assert get() == 'running'
    _age(c['id'], 3601)                          # a start left alone for over an hour: back to the last success
    assert get() == 'late'
    # the run id pairs a start with its end: duration from the right start
    anon.get(f"/ping/{c['uuid']}/start?rid=a1")
    _age(c['id'], 100)
    anon.get(f"/ping/{c['uuid']}/start?rid=b2")
    anon.get(f"/ping/{c['uuid']}?rid=a1")
    d = ok(admin.get(f"/api/checks/{c['id']}"))
    assert d['state'] == 'ok' and d['last_success']['duration'] >= 100
    assert checks.state({'created_at': now, 'period': 60, 'grace': 60}, None, None, now) == 'new'


def test_alerts_once_per_problem(admin, client, outbox):
    c = _new(admin, period=3600, grace=600)
    anon = client()
    outbox.clear()                                                 # the sign-up's email
    anon.get(f"/ping/{c['uuid']}")
    assert checks.evaluate() == 0 and outbox == []               # first ok: nothing to say
    anon.post(f"/ping/{c['uuid']}/fail", data='line 1\nError: no space left on device')
    assert checks.evaluate() == 1
    to, subject, text = outbox[-1]
    assert to == 'fil@example.com' and 'NAS' in subject and 'no space left' in text and '#/backups/' in text
    assert checks.evaluate() == 0                                  # no repeats
    _age(c['id'], 4 * 3600)
    assert checks.evaluate() == 0                                  # failed then late: still the same problem
    anon.get(f"/ping/{c['uuid']}/start")
    assert checks.evaluate() == 0                                  # running: not back to ok yet
    anon.get(f"/ping/{c['uuid']}")
    assert checks.evaluate() == 1 and 'NAS' in outbox[-1][1]       # back to ok
    _age(c['id'], 3600 + 601)
    assert checks.evaluate() == 1 and outbox[-1][1].startswith(('Backup in ritardo', 'Backup late'))
    assert len(outbox) == 3


def test_old_pings_are_deleted(admin, client):
    c = _new(admin)
    anon = client()
    anon.get(f"/ping/{c['uuid']}")
    _age(c['id'], 91 * 86400)
    anon.get(f"/ping/{c['uuid']}")
    checks.evaluate()
    assert len(ok(admin.get(f"/api/checks/{c['id']}"))['pings']) == 1


def test_only_admins_manage_and_see_the_address(admin, client, monkeypatch):
    c = _new(admin)
    c = next(x for x in ok(admin.put(f"/api/checks/{c['id']}", json={'name': 'NAS (borg)', 'period': 7200, 'grace': 900}))
             if x['id'] == c['id'])
    assert (c['name'], c['period'], c['grace']) == ('NAS (borg)', 7200, 900)
    assert admin.post('/api/checks', json={'name': ''}).status_code == 400
    ok(admin.post('/api/family/members', json={'name': 'Sara', 'email': 'sara@example.com', 'apps': []}), 201)
    sara, _ = _session_for(client, 'sara@example.com')
    seen = ok(sara.get('/api/checks'))
    assert seen[0]['name'] == 'NAS (borg)' and 'uuid' not in seen[0] and 'url' not in seen[0]
    assert c['uuid'] not in str(ok(sara.get(f"/api/checks/{c['id']}")))
    assert sara.post('/api/checks', json={'name': 'X'}).status_code == 403
    assert sara.put(f"/api/checks/{c['id']}", json={'name': 'X'}).status_code == 403
    assert sara.delete(f"/api/checks/{c['id']}").status_code == 403
    # another family sees nothing
    import auth
    from conftest import sign_up
    monkeypatch.setattr(auth, 'SIGNUP_OPEN', True)
    other = client()
    sign_up(other, 'altro@example.com', 'Altro')
    assert ok(other.get('/api/checks')) == [] and other.get(f"/api/checks/{c['id']}").status_code == 404
    assert ok(admin.delete(f"/api/checks/{c['id']}")) == []
    assert client().get(f"/ping/{c['uuid']}").status_code == 404
