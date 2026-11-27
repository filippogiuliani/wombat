"""Backups: checks that jobs (borgmatic, cron scripts…) ping, speaking Healthchecks.io's ping protocol, so borgmatic's
`healthchecks` hook works with Wombat's address.

  /ping/<uuid>/start   the job started
  /ping/<uuid>         it succeeded           (also /ping/<uuid>/0: exit status 0)
  /ping/<uuid>/fail    it failed              (also /ping/<uuid>/<1-255>)
  /ping/<uuid>/log     a message, no change of state
GET, HEAD or POST, no sign-in: the UUID in the address is the secret. The body (borgmatic sends its log) is kept, at
most 100 KB, with the time and the kind; pings older than 90 days are deleted.

State of a check (see state()): new (no ping yet, not late), ok, running (a start without an end, for less than an
hour), failed (the last end was a fail), late (no success for longer than period + grace).

A background job (every 5 minutes, and right after a ping) emails the family's admins when a check turns failed or
late, and once more when it is back to ok: never twice for the same problem."""
import re
import threading
import time
import uuid as uuidlib
from datetime import datetime

from flask import Blueprint, Response, abort, g, jsonify, request

import db
import i18n
from auth import BASE_URL, client_ip, rate_limit, require_admin
from common import body, text
from famkit import mail

bp = Blueprint('checks', __name__)        # /api/checks…, signed in
ping_bp = Blueprint('ping', __name__)     # /ping/…, no sign-in

BODY_LIMIT = 100 * 1024
KEEP_DAYS = 90
RUNNING_FOR = 3600          # a start without an end counts as "running" for an hour
EVERY = 300                 # the background job
MAX_CHECKS = 50
HISTORY = 200               # pings shown on a check's page
DEFAULT_PERIOD, DEFAULT_GRACE = 24 * 3600, 2 * 3600
PROBLEMS = ('failed', 'late')
UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
RID_RE = re.compile(r'^[0-9A-Za-z-]{1,64}$')
SCHEMA = '''
CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    family_id INTEGER NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    uuid TEXT NOT NULL UNIQUE,                 -- in the ping address: the only secret
    period INTEGER NOT NULL DEFAULT 86400,     -- seconds between runs
    grace INTEGER NOT NULL DEFAULT 7200,       -- seconds of tolerance before "late"
    alerted TEXT NOT NULL DEFAULT '',          -- the last state emailed about: ok | failed | late ('' = none yet)
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS check_pings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    check_id INTEGER NOT NULL REFERENCES checks(id) ON DELETE CASCADE,
    at REAL NOT NULL,                          -- unix time
    kind TEXT NOT NULL,                        -- start | success | fail | log
    exit_status INTEGER,                       -- when the job sent /ping/<uuid>/<status>
    duration REAL,                             -- success/fail: seconds since the start of the run
    body TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,           -- bytes received (the body is cut at 100 KB)
    rid TEXT,                                  -- run id (?rid=), pairs a start with its end
    remote TEXT NOT NULL DEFAULT '',
    agent TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_check_pings ON check_pings(check_id, at);
CREATE INDEX IF NOT EXISTS idx_check_pings_at ON check_pings(at);
'''

_wake = threading.Event()


# ---------- State ----------

def state(check, last, last_end, now):
    """The state of a check from its last ping (start/success/fail) and its last end (success/fail)."""
    if last is None:
        return 'late' if now - check['created_at'] > check['period'] + check['grace'] else 'new'
    if last['kind'] == 'start' and now - last['at'] < RUNNING_FOR:
        return 'running'
    if last_end is None:          # only starts, never an end
        since = check['created_at']
    elif last_end['kind'] == 'fail':
        return 'failed'
    else:
        since = last_end['at']
    return 'late' if now - since > check['period'] + check['grace'] else ('ok' if last_end else 'new')


def _pings(conn, check_id):
    """(last start/success/fail, last success/fail, last success) of a check."""
    one = lambda where: conn.execute(f'SELECT * FROM check_pings WHERE check_id = ? AND {where} ORDER BY at DESC, id DESC LIMIT 1',
                                     (check_id,)).fetchone()
    return one("kind != 'log'"), one("kind IN ('success', 'fail')"), one("kind = 'success'")


def _describe(conn, c, now, admin):
    last, last_end, last_ok = _pings(conn, c['id'])
    out = {'id': c['id'], 'name': c['name'], 'period': c['period'], 'grace': c['grace'],
           'state': state(c, last, last_end, now), 'created_at': c['created_at'],
           'last_ping': last['at'] if last else None,
           'running_since': last['at'] if last and last['kind'] == 'start' else None,
           'last_success': {'at': last_ok['at'], 'duration': last_ok['duration']} if last_ok else None,
           'last_end': {'at': last_end['at'], 'kind': last_end['kind'], 'duration': last_end['duration']} if last_end else None}
    if admin:
        out['uuid'] = c['uuid']
        out['url'] = ping_url(c['uuid'])
    return out


def ping_url(uid):
    base = BASE_URL or request.host_url.rstrip('/')
    return f'{base}/ping/{uid}'


# ---------- Pings (no sign-in) ----------

@ping_bp.route('/ping/<uid>', methods=['GET', 'POST', 'HEAD'])
@ping_bp.route('/ping/<uid>/<what>', methods=['GET', 'POST', 'HEAD'])
def ping(uid, what=''):
    uid = uid.lower()
    if what in ('', 'success'):
        kind, status = 'success', None
    elif what in ('start', 'fail', 'log'):
        kind, status = what, None
    elif what.isdigit() and int(what) <= 255:
        status = int(what)
        kind = 'success' if status == 0 else 'fail'
    else:
        return _text('invalid url format', 400)
    with db.transaction() as conn:
        c = conn.execute('SELECT id FROM checks WHERE uuid = ?', (uid,)).fetchone() if UUID_RE.match(uid) else None
    if not c:
        rate_limit(f'ping:{client_ip()}', 30, 60)       # someone guessing addresses
        return _text('not found', 404)
    raw = request.stream.read(BODY_LIMIT + 1) if request.method == 'POST' else b''
    size = max(len(raw), request.content_length or 0)
    rid = request.args.get('rid', '')
    rid = rid if RID_RE.match(rid) else None
    now = time.time()
    with db.transaction() as conn:
        duration = None
        if kind in ('success', 'fail'):
            # the run's start: the last one since the previous end (with the same run id when the job sends one)
            q = ("SELECT at FROM check_pings WHERE check_id = ? AND kind = 'start' AND at > COALESCE("
                 "(SELECT MAX(at) FROM check_pings WHERE check_id = ? AND kind IN ('success', 'fail')), 0)")
            args = [c['id'], c['id']]
            if rid:
                q += ' AND rid = ?'
                args.append(rid)
            start = conn.execute(q + ' ORDER BY at DESC LIMIT 1', args).fetchone()
            duration = round(now - start['at'], 1) if start else None
        conn.execute('INSERT INTO check_pings (check_id, at, kind, exit_status, duration, body, size, rid, remote, agent) '
                     'VALUES (?,?,?,?,?,?,?,?,?,?)',
                     (c['id'], now, kind, status, duration, raw[:BODY_LIMIT].decode('utf-8', 'replace'), size, rid,
                      client_ip()[:64], (request.headers.get('User-Agent') or '')[:200]))
    if kind != 'log':
        _wake.set()          # tell at once, not at the next round, when it failed
    return _text('OK')


def _text(message, code=200):
    return Response(message, code, mimetype='text/plain')


# ---------- Alerts ----------

def evaluate(now=None):
    """One round: email the admins about the checks whose state crossed into or out of a problem; old pings deleted."""
    now = now or time.time()
    sent = 0
    with db.transaction() as conn:
        conn.execute('DELETE FROM check_pings WHERE at < ?', (now - KEEP_DAYS * 86400,))
        for c in conn.execute('SELECT * FROM checks').fetchall():
            last, last_end, last_ok = _pings(conn, c['id'])
            st = state(c, last, last_end, now)
            if st in PROBLEMS and c['alerted'] not in PROBLEMS:
                kind = 'check_' + st
            elif st == 'ok' and c['alerted'] in PROBLEMS:
                kind = 'check_ok'
            elif st == 'ok' and not c['alerted']:
                conn.execute("UPDATE checks SET alerted = 'ok' WHERE id = ?", (c['id'],))   # nothing to say yet
                continue
            else:
                continue
            conn.execute('UPDATE checks SET alerted = ? WHERE id = ?', (st, c['id']))
            log = ''
            if st == 'failed' and last_end and last_end['body']:
                log = '\n'.join(last_end['body'].rstrip().splitlines()[-40:])[-4000:]
            for admin in conn.execute('''SELECT u.email, u.language FROM members m JOIN users u ON u.id = m.user_id
                                         WHERE m.family_id = ? AND m.role = 'admin' ''', (c['family_id'],)):
                lang = admin['language'] or i18n.DEFAULT
                subject, text_ = i18n.email(kind, lang, name=c['name'], link=_link(c['id']),
                                            when=_when(last_ok['at']) if last_ok else i18n.tr('never', lang),
                                            log=('\n\n' + i18n.tr('The end of its log:', lang) + '\n\n' + log) if log else '')
                mail.send(admin['email'], subject, text_)
                sent += 1
    return sent


def _link(check_id):
    return f"{BASE_URL}/#/backups/{check_id}" if BASE_URL else f'#/backups/{check_id}'


def _when(ts):
    return datetime.fromtimestamp(ts).strftime('%d/%m/%Y %H:%M')


def start_monitor():
    def loop():
        while True:
            _wake.wait(EVERY)
            _wake.clear()
            time.sleep(1)            # a ping's transaction is committed by now
            try:
                evaluate()
            except Exception as e:   # must never stop
                print(f'[checks] error: {e}', flush=True)
    threading.Thread(target=loop, daemon=True, name='checks-monitor').start()


# ---------- API ----------

def _seconds(value, default, low, high):
    if value in (None, ''):
        return default
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        abort(400, 'Invalid request')
    return max(low, min(high, n))


def _own(conn, cid):
    c = conn.execute('SELECT * FROM checks WHERE id = ? AND family_id = ?', (cid, g.family_id)).fetchone()
    if not c:
        abort(404, 'Backup not found')
    return c


def _fields(d):
    name = text(d.get('name'), 80)
    if not name:
        abort(400, 'Name is required')
    return (name, _seconds(d.get('period'), DEFAULT_PERIOD, 60, 365 * 86400),
            _seconds(d.get('grace'), DEFAULT_GRACE, 60, 30 * 86400))


def _list(conn):
    now = time.time()
    admin = g.role == 'admin'
    return [_describe(conn, c, now, admin) for c in conn.execute(
        'SELECT * FROM checks WHERE family_id = ? ORDER BY name COLLATE NOCASE, id', (g.family_id,))]


@bp.get('/checks')
def all_checks():
    with db.transaction() as conn:
        return jsonify(_list(conn))


@bp.post('/checks')
def create():
    require_admin()
    name, period, grace = _fields(body())
    with db.transaction() as conn:
        if conn.execute('SELECT COUNT(*) FROM checks WHERE family_id = ?', (g.family_id,)).fetchone()[0] >= MAX_CHECKS:
            abort(400, 'Too many backups')
        conn.execute('INSERT INTO checks (family_id, name, uuid, period, grace, created_at) VALUES (?,?,?,?,?,?)',
                     (g.family_id, name, str(uuidlib.uuid4()), period, grace, time.time()))
        return jsonify(_list(conn)), 201


@bp.put('/checks/<int:cid>')
def update(cid):
    require_admin()
    name, period, grace = _fields(body())
    with db.transaction() as conn:
        _own(conn, cid)
        conn.execute('UPDATE checks SET name = ?, period = ?, grace = ? WHERE id = ?', (name, period, grace, cid))
        return jsonify(_list(conn))


@bp.delete('/checks/<int:cid>')
def delete(cid):
    require_admin()
    with db.transaction() as conn:
        _own(conn, cid)
        conn.execute('DELETE FROM checks WHERE id = ?', (cid,))
        return jsonify(_list(conn))


@bp.get('/checks/<int:cid>')
def detail(cid):
    """The check, its last pings (without their bodies) and the log of the last run."""
    with db.transaction() as conn:
        c = _own(conn, cid)
        out = _describe(conn, c, time.time(), g.role == 'admin')
        out['pings'] = [dict(r) for r in conn.execute(
            'SELECT id, at, kind, exit_status, duration, size, remote, agent, length(body) > 0 AS has_body '
            'FROM check_pings WHERE check_id = ? ORDER BY at DESC, id DESC LIMIT ?', (cid, HISTORY))]
        run = conn.execute("SELECT id, at, kind, body, size FROM check_pings WHERE check_id = ? AND kind IN ('success', 'fail') "
                           "AND body != '' ORDER BY at DESC, id DESC LIMIT 1", (cid,)).fetchone()
        out['last_log'] = dict(run) if run else None
        return jsonify(out)


@bp.get('/checks/<int:cid>/pings/<int:pid>')
def ping_body(cid, pid):
    with db.transaction() as conn:
        _own(conn, cid)
        r = conn.execute('SELECT id, at, kind, body, size FROM check_pings WHERE id = ? AND check_id = ?', (pid, cid)).fetchone()
        if not r:
            abort(404, 'Backup not found')
        return jsonify(dict(r))


def init(conn):
    conn.executescript(SCHEMA)
