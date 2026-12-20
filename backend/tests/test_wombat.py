"""Wombat: the family, members by email, access per app, the service API the apps use, the import."""
import pytest

import api_import
import auth
from conftest import KEYS, ok, service, sign_up


def me(c):
    return ok(c.get('/api/me'))


def test_first_user_creates_the_family_then_sign_up_closes(client):
    c = client()
    m = sign_up(c)
    assert m['role'] == 'admin' and [a['id'] for a in m['apps']] == ['kooka', 'wallaby', 'pelican']
    assert ok(c.get('/api/family'))['people'][0]['name'] == 'Fil'
    r = client().post('/api/signup', json={'name': 'X', 'email': 'x@example.com', 'password': 'secret123', 'consent': True})
    assert r.status_code == 403 and 'Wombat' in r.get_json()['error']
    assert ok(client().get('/api/me'))['signup_open'] is False


def test_members_people_and_access(admin, client):
    f = ok(admin.post('/api/family/members', json={'name': 'Sara', 'email': 'Sara@Example.com', 'apps': ['kooka', 'pelican']}), 201)
    sara = next(m for m in f['members'] if m['email'] == 'sara@example.com')
    assert sara['access'] == {'kooka': 'full', 'pelican': 'full'} and not sara['signed_in']
    assert admin.post('/api/family/members', json={'name': 'Sara', 'email': 'sara@example.com'}).status_code == 409
    f = ok(admin.put(f"/api/family/members/{sara['id']}", json={'apps': {'pelican': 'limited', 'wallaby': 'full'}, 'name': 'Sara R.'}))
    sara = next(m for m in f['members'] if m['id'] == sara['id'])
    assert sara['access'] == {'pelican': 'limited', 'wallaby': 'full'} and sara['name'] == 'Sara R.'
    f = ok(admin.post('/api/family/people', json={'name': 'Luca', 'birth_date': '2025-01-10', 'kind': 'child'}), 201)
    assert any(p['name'] == 'Luca' and p['kind'] == 'child' for p in f['people'])
    assert admin.post('/api/family/people', json={'name': 'luca'}).status_code == 409
    # The only admin cannot step down or leave
    uid = me(admin)['user']['id']
    assert admin.put(f'/api/family/members/{uid}', json={'role': 'member'}).status_code == 400
    # Removing a member keeps their person
    f = ok(admin.delete(f"/api/family/members/{sara['id']}"))
    assert any(p['name'] == 'Sara R.' and p['user_id'] is None for p in f['people'])
    assert all(m['email'] != 'sara@example.com' for m in f['members'])


def test_member_signs_in_with_the_provider(admin, client, monkeypatch):
    import oidc
    ok(admin.post('/api/family/members', json={'name': 'Sara', 'email': 'sara@example.com'}), 201)

    class Fake:
        user = None
        def authorize_redirect(self, url):
            from flask import redirect
            return redirect('https://id.example/auth')
        def authorize_access_token(self):
            return {'userinfo': self.user}
    fake = Fake()
    monkeypatch.setattr(oidc, 'PROVIDERS', {'pocketid': 'Pocket ID'})
    monkeypatch.setattr(oidc, '_client', lambda pid: fake)
    s = client()
    s.get('/api/oidc/pocketid/login')
    fake.user = {'sub': 'sara-sub', 'email': 'sara@example.com', 'email_verified': True, 'iss': 'https://id.example'}
    r = s.get('/api/oidc/pocketid/callback?code=x&state=y')
    assert r.status_code == 302 and r.headers['Location'].endswith('#/')
    m = me(s)
    assert m['user']['name'] == 'Sara' and m['family']['name'] == me(admin)['family']['name'] and m['role'] == 'member'
    # A stranger cannot get in (sign-up closed)
    s2 = client()
    s2.get('/api/oidc/pocketid/login')
    fake.user = {'sub': 'x', 'email': 'stranger@example.com', 'email_verified': True, 'iss': 'https://id.example'}
    assert 'signup' in s2.get('/api/oidc/pocketid/callback').headers['Location']
    assert s2.post('/api/oidc/complete', json={'consent': True}).status_code == 403


def test_service_needs_a_key(client, admin):
    assert client().post('/api/service/whoami', json={'subject': 'x'}).status_code == 401
    assert client().post('/api/service/whoami', json={'subject': 'x'}, headers={'Authorization': 'Bearer nope'}).status_code == 401


def test_whoami_and_snapshots(admin, client):
    ok(admin.post('/api/family/members', json={'name': 'Sara', 'email': 'sara@example.com', 'apps': ['pelican']}), 201)
    ok(admin.post('/api/family/people', json={'name': 'Luca', 'kind': 'child', 'birth_date': '2025-01-10'}), 201)
    c = client()
    # Unknown person
    assert ok(service(c, 'kooka', 'POST', '/whoami', json={'issuer': 'https://id', 'subject': 's1', 'email': 'nobody@x.it',
                                                              'email_verified': True})) == {'known': False}
    # First time: matched by verified email, then by issuer + subject
    w = ok(service(c, 'kooka', 'POST', '/whoami', json={'issuer': 'https://id', 'subject': 'fil-sub', 'email': 'fil@example.com',
                                                           'email_verified': True}))
    assert w['known'] and w['user']['name'] == 'Fil' and len(w['families']) == 1
    snap = w['families'][0]
    assert [m['email'] for m in snap['members']] == ['fil@example.com']   # Sara has no Kooka access
    assert {p['name']: p['kind'] for p in snap['people']} == {'Fil': 'adult', 'Sara': 'adult', 'Luca': 'child'}
    w2 = ok(service(c, 'kooka', 'POST', '/whoami', json={'issuer': 'https://id', 'subject': 'fil-sub', 'email': 'other@x.it'}))
    assert w2['user']['hub_id'] == w['user']['hub_id']
    # An unverified email is not enough
    assert ok(service(c, 'kooka', 'POST', '/whoami', json={'issuer': 'https://id', 'subject': 'other', 'email': 'sara@example.com',
                                                              'email_verified': False}))['known'] is False
    # Sara may use Pelican only
    w = ok(service(c, 'kooka', 'POST', '/whoami', json={'issuer': 'https://id', 'subject': 'sara', 'email': 'sara@example.com',
                                                           'email_verified': True}))
    assert w['known'] and w['families'] == []
    w = ok(service(c, 'pelican', 'POST', '/whoami', json={'issuer': 'https://id', 'subject': 'sara'}))
    assert len(w['families'][0]['members']) == 2
    # Version check: unchanged until something changes
    fid, v = snap['hub_id'], snap['version']
    assert ok(service(c, 'kooka', 'GET', f'/families/{fid}?version={v}'))['unchanged']
    ok(admin.put('/api/family', json={'name': 'Casa Rossi'}))
    assert ok(service(c, 'kooka', 'GET', f'/families/{fid}?version={v}'))['name'] == 'Casa Rossi'
    assert service(c, 'kooka', 'GET', '/families/999').status_code == 404
    assert set(ok(admin.get('/api/family'))['seen']) == {'kooka', 'pelican'}


EXPORTS = {
    'kooka': [{'local_id': 4, 'name': 'Famiglia di Fil', 'members': [{'email': 'fil@example.com', 'name': 'Fil', 'role': 'admin'},
                                                                     {'email': 'sara@example.com', 'name': 'Sara', 'role': 'member'}],
                 'people': [{'local_id': 7, 'name': 'Luca', 'kind': 'adult'}, {'local_id': 8, 'name': 'Nonna Anna', 'kind': 'adult'}]},
                {'local_id': 9, 'name': 'Altra', 'members': [{'email': 'x@x.it', 'name': 'X', 'role': 'admin'}], 'people': []}],
    'wallaby': [{'local_id': 1, 'name': 'Famiglia', 'members': [{'email': 'fil@example.com', 'name': 'Fil', 'role': 'admin'}],
                 'people': [{'local_id': 3, 'name': 'luca', 'kind': 'child', 'birth_date': '2025-01-10'}]}],
}


def test_import(admin, monkeypatch):
    def fake(app):
        if app['id'] == 'pelican':
            raise RuntimeError('not reachable (ConnectionError)')
        return EXPORTS[app['id']]
    monkeypatch.setattr(api_import, 'fetch_export', fake)
    p = ok(admin.get('/api/import/preview'))
    by = {a['id']: a for a in p['apps']}
    assert by['kooka']['selected'] == 4 and by['wallaby']['selected'] == 1 and not by['pelican']['ok']
    assert [m['email'] for m in p['members'] if not m['exists']] == ['sara@example.com']
    groups = {g['key']: g for g in p['groups']}
    assert set(groups) == {'luca', 'nonna anna'}
    luca = groups['luca']
    assert luca['kind'] == 'child' and luca['birth_date'] == '2025-01-10' and len(luca['sources']) == 2
    r = ok(admin.post('/api/import/apply', json={'selected': {'kooka': 4, 'wallaby': 1},
                                                 'members': [m for m in p['members'] if not m['exists']],
                                                 'groups': p['groups']}))
    assert r == {'families': 2, 'members': 1, 'people': 2, 'linked': 3, 'merges': {}}
    f = ok(admin.get('/api/family'))
    assert {pp['name'] for pp in f['people']} == {'Fil', 'Sara', 'Luca', 'Nonna Anna'}
    # The apps now get their own ids back
    from flask import Flask  # noqa
    import app as appmod  # noqa
    w = ok(service(admin, 'wallaby', 'POST', '/whoami', json={'issuer': 'i', 'subject': 's', 'email': 'fil@example.com',
                                                              'email_verified': True}))
    snap = w['families'][0]
    assert snap['local_id'] == 1 and next(x for x in snap['people'] if x['name'] == 'Luca')['local_id'] == 3
    # Importing again: everything already there, nothing duplicated
    p = ok(admin.get('/api/import/preview'))
    assert all(m['exists'] for m in p['members']) and all(g['target'] for g in p['groups'])
    r = ok(admin.post('/api/import/apply', json={'selected': {'kooka': 4}, 'members': [], 'groups': p['groups']}))
    assert r['people'] == 0
    assert len(ok(admin.get('/api/family'))['people']) == 4


def test_import_is_admin_only(admin, client):
    ok(admin.post('/api/family/members', json={'name': 'Sara', 'email': 'sara@example.com'}), 201)
    # Sara signs in with a password set by nobody: simulate by giving her a session
    import db
    with db.transaction() as conn:
        uid = conn.execute("SELECT id FROM users WHERE email = 'sara@example.com'").fetchone()[0]
    s = client()
    with s.session_transaction() as sess:
        sess['uid'], sess['ver'] = uid, 1
    assert s.get('/api/import/preview').status_code == 403
    assert s.post('/api/family/members', json={'name': 'X', 'email': 'x@x.it'}).status_code == 403
    assert ok(s.get('/api/family'))['role'] == 'member'


def _session_for(client, email):
    import db
    with db.transaction() as conn:
        uid = conn.execute('SELECT id FROM users WHERE email = ?', (email,)).fetchone()[0]
    s = client()
    with s.session_transaction() as sess:
        sess['uid'], sess['ver'] = uid, 1
    return s, uid


def test_shortcuts_per_person(admin, client):
    f = ok(admin.post('/api/family/members', json={'name': 'Tata', 'email': 'tata@example.com', 'apps': ['pelican']}), 201)
    tata = next(m['id'] for m in f['members'] if m['email'] == 'tata@example.com')
    me_id = me(admin)['user']['id']
    ok(admin.post('/api/family/shortcuts', json={'name': 'Vaultwarden', 'url': 'vault.example.com', 'icon': 'lock',
                                                 'everyone': False, 'members': [me_id]}), 201)
    links = ok(admin.post('/api/family/shortcuts', json={'name': 'Meteo', 'url': 'https://meteo.example.com', 'description': 'Previsioni'}), 201)
    assert [l['url'] for l in links] == ['https://vault.example.com', 'https://meteo.example.com']
    # Validation
    for bad in ('javascript:alert(1)', 'data:text/html,x', 'ftp://x.it', 'https://'):
        assert admin.post('/api/family/shortcuts', json={'name': 'X', 'url': bad}).status_code == 400, bad
    nas = ok(admin.post('/api/family/shortcuts', json={'name': 'NAS', 'url': 'nas.local:5001'}), 201)
    assert nas[-1]['url'] == 'https://nas.local:5001'
    ok(admin.delete(f"/api/family/shortcuts/{nas[-1]['id']}"))
    assert admin.post('/api/family/shortcuts', json={'name': 'X', 'url': 'https://x.it', 'everyone': False, 'members': []}).status_code == 400
    assert admin.post('/api/family/shortcuts', json={'name': '', 'url': 'https://x.it'}).status_code == 400
    # Each one sees their own
    assert [l['name'] for l in me(admin)['shortcuts']] == ['Vaultwarden', 'Meteo']
    s, _ = _session_for(client, 'tata@example.com')
    assert [l['name'] for l in ok(s.get('/api/shortcuts'))] == ['Meteo']
    assert s.get('/api/family/shortcuts').status_code == 403
    assert s.post('/api/family/shortcuts', json={'name': 'X', 'url': 'https://x.it'}).status_code == 403
    # Show Vaultwarden to the babysitter too, move it after Meteo
    vault = links[0]['id']
    ok(admin.put(f'/api/family/shortcuts/{vault}', json={'name': 'Vaultwarden', 'url': 'https://vault.example.com',
                                                        'everyone': False, 'members': [me_id, tata]}))
    links = ok(admin.post(f'/api/family/shortcuts/{vault}/move', json={'direction': 1}))
    assert [l['name'] for l in links] == ['Meteo', 'Vaultwarden'] and links[1]['members'] == sorted([me_id, tata])
    assert [l['name'] for l in ok(s.get('/api/shortcuts'))] == ['Meteo', 'Vaultwarden']
    # Removing the babysitter removes her from the links
    ok(admin.delete(f'/api/family/members/{tata}'))
    assert ok(admin.get('/api/family/shortcuts'))[1]['members'] == [me_id]
    ok(admin.delete(f'/api/family/shortcuts/{vault}'))
    assert [l['name'] for l in me(admin)['shortcuts']] == ['Meteo']



SERVICES_YAML = """---
# For configuration options and examples, please see:
# https://gethomepage.dev/configs/services/

- Multimedia:
    - Jellyfin:
        icon: jellyfin.png
        href: https://jellyfin.example.it
        description: Streaming Video
        container: jellyfin

    - Photos:
        icon: synology-photos
        href: https://photos.example.it
        description: Backup Foto e Video

- Sicurezza & Conoscenza:
    - Vaultwarden:
        icon: vaultwarden.png # comment
        href: https://vault.example.it
        description: Password Manager
        container: vaultwarden

- IRC:
    - kwIRC:
        icon: https://myhome.example.it/images/logo.png
        href: https://myhome.example.it
        description: Just Another IRC client

- Sistema:
    - Logout:
        icon: mdi-logout
        href: https://homepage.example.it/oauth2/sign_out?rd=https%3A%2F%2Fid.example.it%2Fend-session
        description: Termina la sessione OIDC
        #server: my-docker-host
        container: homepage-oauth2-proxy
    - Only a widget:
        widget:
          type: glances
"""


def test_import_homepage_services_yaml(admin, client):
    ok(admin.post('/api/family/shortcuts', json={'name': 'Vault', 'url': 'https://vault.example.it', 'icon': 'lock'}), 201)
    r = ok(admin.post('/api/family/shortcuts/import', json={'yaml': SERVICES_YAML}))
    assert r['added'] == ['Jellyfin', 'Photos', 'kwIRC', 'Logout'] and r['updated'] == ['Vaultwarden']
    assert r['skipped'] == ['Only a widget']
    links = {l['name']: l for l in r['links']}
    assert [l['name'] for l in r['links']] == ['Vaultwarden', 'Jellyfin', 'Photos', 'kwIRC', 'Logout']
    assert links['Jellyfin']['group'] == 'Multimedia' and links['Vaultwarden']['group'] == 'Sicurezza & Conoscenza'
    assert links['Jellyfin']['icon'] == 'jellyfin.png' and links['Jellyfin']['icon_kind'] == 'image'
    assert links['Logout']['icon_kind'] == 'mono' and links['Logout']['url'].endswith('end-session')
    assert links['kwIRC']['icon_kind'] == 'image' and links['kwIRC']['icon_url'].startswith(f"/api/icons/{links['kwIRC']['id']}?v=")
    assert all(l['everyone'] for l in r['links'])
    # Importing again changes nothing
    r = ok(admin.post('/api/family/shortcuts/import', json={'yaml': SERVICES_YAML}))
    assert r['added'] == [] and len(r['links']) == 5
    # A new link goes to the end of its group
    links = ok(admin.post('/api/family/shortcuts', json={'name': 'Immich', 'url': 'https://immich.example.it', 'icon': 'sh-immich', 'group': 'Multimedia'}), 201)
    assert [l['name'] for l in links] == ['Vaultwarden', 'Jellyfin', 'Photos', 'Immich', 'kwIRC', 'Logout']
    assert [l['group'] for l in me(admin)['shortcuts']][:4] == ['Sicurezza & Conoscenza'] + ['Multimedia'] * 3
    # Bad input
    for bad in ('', 'a: [', 'just text', '- 1\n- 2'):
        assert admin.post('/api/family/shortcuts/import', json={'yaml': bad}).status_code == 400, bad


def test_shortcut_icons(admin, monkeypatch):
    import icons
    for spec, kind in (('lock', 'builtin'), ('jellyfin.png', 'image'), ('Jellyfin', 'image'), ('mdi-logout', 'mono'),
                       ('si-gitea', 'mono'), ('sh-immich.svg', 'image'), ('https://x.it/a.png', 'image'),
                       ('../etc/passwd', 'builtin'), ('javascript:alert(1)', 'builtin')):
        links = ok(admin.post('/api/family/shortcuts', json={'name': spec, 'url': 'https://x.it', 'icon': spec}), 201)
        assert links[-1]['icon_kind'] == kind, spec
    assert icons.resolve('jellyfin')[1].endswith('/png/jellyfin.png')
    assert icons.resolve('sh-immich.svg')[1].endswith('/selfhst/icons/svg/immich.svg')
    assert icons.resolve('mdi-logout')[1].endswith('/svg/logout.svg')
    # The family apps' logos come with Wombat: nothing to download
    links = ok(admin.post('/api/family/shortcuts', json={'name': 'Posta', 'url': 'https://x.it', 'icon': 'Quokka'}), 201)
    assert (links[-1]['icon'], links[-1]['icon_url']) == ('quokka', '/apps/quokka.svg')
    assert icons.fetch('quokka.svg') is None
    # Downloaded once, then served from the data folder; something that is not an image is refused
    calls = []

    class Resp:
        def __init__(self, data, ctype):
            self.status_code, self.url, self.headers, self.data = 200, 'https://cdn.example/x', {'Content-Type': ctype}, data
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def iter_content(self, n): yield self.data

    answers = {'jellyfin.png': (b'\x89PNG\r\n\x1a\nxxxx', 'image/png'), 'mdi-logout': (b'<svg xmlns="x"><path d="M0"/></svg>', 'text/plain'),
               'https://x.it/a.png': (b'<html>login</html>', 'text/html')}
    monkeypatch.setattr(icons.requests, 'get', lambda url, **kw: calls.append(url) or Resp(*answers[next(k for k in answers if icons.resolve(k)[1] == url)]))
    links = {l['name']: l for l in ok(admin.get('/api/family/shortcuts'))}
    r = admin.get(links['jellyfin.png']['icon_url'])
    assert r.status_code == 200 and r.mimetype == 'image/png' and 'max-age' in r.headers['Cache-Control']
    admin.get(links['jellyfin.png']['icon_url'])
    assert len(calls) == 1
    r = admin.get(links['mdi-logout']['icon_url'])
    assert r.mimetype == 'image/svg+xml' and 'sandbox' in r.headers['Content-Security-Policy']
    assert admin.get(links['https://x.it/a.png']['icon_url']).status_code == 404
    assert admin.get(links['https://x.it/a.png']['icon_url']).status_code == 404 and len(calls) == 3  # not retried at once


def test_import_merges_a_family_made_separately(admin, monkeypatch):
    """Sara had made her own Kooka family: it is proposed for merging, and merged on request."""
    exports = {
        'kooka': [{'local_id': 4, 'name': 'Famiglia di Fil', 'members': [{'email': 'fil@example.com', 'name': 'Fil', 'role': 'admin'}],
                     'people': [{'local_id': 7, 'name': 'Luca', 'kind': 'adult'}]},
                    {'local_id': 10, 'name': 'Famiglia di Sara', 'members': [{'email': 'sara@example.com', 'name': 'Sara', 'role': 'admin'}],
                     'people': [{'local_id': 11, 'name': 'luca', 'kind': 'adult'}, {'local_id': 12, 'name': 'Nonna', 'kind': 'adult'}]},
                    {'local_id': 20, 'name': 'Estranei', 'members': [{'email': 'x@x.it', 'name': 'X', 'role': 'admin'}], 'people': []}],
        'wallaby': [], 'pelican': [],
    }
    monkeypatch.setattr(api_import, 'fetch_export', lambda app: exports[app['id']])
    ok(admin.post('/api/family/members', json={'name': 'Sara', 'email': 'sara@example.com'}), 201)
    p = ok(admin.get('/api/import/preview'))
    do = next(a for a in p['apps'] if a['id'] == 'kooka')
    assert do['selected'] == 4 and do['merge_candidates'] == [10] and do['merge'] == []   # strangers are never proposed
    assert {g['key'] for g in p['groups']} == {'luca'}
    # Choosing to merge: Sara's people join the proposal
    p = ok(admin.get('/api/import/preview?merge_kooka=10,20'))
    do = next(a for a in p['apps'] if a['id'] == 'kooka')
    assert do['merge'] == [10]
    groups = {g['key']: g for g in p['groups']}
    assert set(groups) == {'luca', 'nonna'} and len(groups['luca']['sources']) == 2
    calls = []
    monkeypatch.setattr(api_import, 'merge_in_app', lambda app, into, fams: calls.append((app['id'], into, fams)) or {'items': 3, 'families': 1})
    r = ok(admin.post('/api/import/apply', json={'selected': {'kooka': 4}, 'merge': {'kooka': [10]}, 'members': [],
                                                 'groups': p['groups']}))
    assert calls == [('kooka', 4, [10])] and r['merges'] == {'kooka': {'items': 3, 'families': 1}}


def test_merge_in_app_reports_errors(monkeypatch):
    import requests

    class Resp:
        def __init__(self, code, data):
            self.status_code, self._data = code, data
        def json(self):
            return self._data
    app = {'internal_url': 'http://kooka.test', 'key': KEYS['kooka']}
    monkeypatch.setattr(requests, 'post', lambda *a, **k: Resp(200, {'report': {'items': 2}}))
    assert api_import.merge_in_app(app, 1, [2]) == {'items': 2}
    monkeypatch.setattr(requests, 'post', lambda *a, **k: Resp(409, {'error': 'family 2 still has rows'}))
    assert api_import.merge_in_app(app, 1, [2]) == {'error': 'family 2 still has rows'}
    def down(*a, **k):
        raise requests.ConnectionError('x')
    monkeypatch.setattr(requests, 'post', down)
    assert 'not reachable' in api_import.merge_in_app(app, 1, [2])['error']


def test_wallaby_reaches_kooka_through_wombat(admin, client, monkeypatch):
    import service
    fid, uid = me(admin)['family']['id'], me(admin)['user']['id']
    calls = []

    class R:
        status_code = 201
        def json(self): return {'added': [{'title': 'Zucchine'}], 'skipped': []}

    monkeypatch.setattr(service.requests, 'request', lambda method, url, **kw: calls.append((method, url, kw)) or R())
    r = ok(service_(client, 'wallaby', 'POST', f'/kooka/families/{fid}/lists/3/items?user={uid}', json={'items': ['Zucchine']}), 201)
    assert r['added'] == [{'title': 'Zucchine'}]
    method, url, kw = calls[0]
    assert url == f'http://kooka.test/api/hub/families/{fid}/lists/3/items'
    assert kw['params'] == {'user': uid, 'level': 'full', 'from': 'wallaby'}
    assert kw['headers']['Authorization'] == 'Bearer ' + KEYS['kooka']
    # Someone outside the family, a wrong key, Kooka asking itself: refused
    assert service_(client, 'wallaby', 'GET', f'/kooka/families/{fid}/lists?user=999').status_code == 403
    assert service_(client, 'kooka', 'GET', f'/kooka/families/{fid}/lists?user={uid}').status_code == 403
    assert client().get(f'/api/service/kooka/families/{fid}/lists?user={uid}').status_code == 401
    # Without access to Wallaby, no relay for Wallaby
    ok(admin.put(f'/api/family/members/{uid}', json={'apps': ['kooka']}))
    assert service_(client, 'wallaby', 'GET', f'/kooka/families/{fid}/lists?user={uid}').status_code == 403
    assert len(calls) == 1


def test_relay_only_what_is_listed(admin, client, monkeypatch):
    import service
    fid, uid = me(admin)['family']['id'], me(admin)['user']['id']
    calls = []

    class R:
        status_code = 200
        def json(self): return [{'id': 3, 'name': 'Spesa'}]

    monkeypatch.setattr(service.requests, 'request', lambda method, url, **kw: calls.append((method, url, kw)) or R())
    # The general address, with the caller's own query parameters passed on (but not user/level/from)
    assert ok(service_(client, 'wallaby', 'GET', f'/apps/kooka/families/{fid}/lists?user={uid}&kind=x&level=full&from=pelican'))
    assert calls[-1][2]['params'] == {'kind': 'x', 'user': uid, 'level': 'full', 'from': 'wallaby'}
    # Not in the list: another path, another method, another pair of apps
    assert service_(client, 'wallaby', 'GET', f'/apps/kooka/families/{fid}/items?user={uid}').status_code == 403
    assert service_(client, 'wallaby', 'DELETE', f'/apps/kooka/families/{fid}/lists?user={uid}').status_code == 403
    assert service_(client, 'wallaby', 'GET', f'/apps/pelican/families/{fid}/lists?user={uid}').status_code == 403
    assert service_(client, 'wallaby', 'GET', f'/apps/kooka/families/{fid}/lists/../items?user={uid}').status_code in (403, 404)
    assert len(calls) == 1
    # The person needs the answering app too, when the rule says so
    monkeypatch.setitem(service.ALLOWED, ('wallaby', 'pelican'), [('GET', r'/documents', True)])
    assert ok(service_(client, 'wallaby', 'GET', f'/apps/pelican/families/{fid}/documents?user={uid}'))
    ok(admin.put(f'/api/family/members/{uid}', json={'apps': ['wallaby']}))
    assert service_(client, 'wallaby', 'GET', f'/apps/pelican/families/{fid}/documents?user={uid}').status_code == 403
    assert len(calls) == 2


def service_(client, app_id, method, path, **kw):
    return service(client(), app_id, method, path, **kw)


def test_shortcut_status(admin, monkeypatch):
    import requests as rq
    import status
    status.clear()
    answers = {'https://up.example': 302, 'https://broken.example': 502, 'https://nohead.example': 405}
    calls = []

    class R:
        def __init__(self, code): self.status_code = code
        def close(self): pass

    def head(url, **kw):
        calls.append(('HEAD', url))
        if url == 'https://down.example':
            raise rq.ConnectionError()
        return R(answers[url])

    def get(url, **kw):
        calls.append(('GET', url))
        return R(200)

    monkeypatch.setattr(status.requests, 'head', head)
    monkeypatch.setattr(status.requests, 'get', get)
    for name in ('up', 'broken', 'down', 'nohead'):
        ok(admin.post('/api/family/shortcuts', json={'name': name, 'url': f'https://{name}.example'}), 201)
    links = ok(admin.post('/api/family/shortcuts', json={'name': 'quiet', 'url': 'https://quiet.example', 'monitor': False}), 201)
    ids = {l['name']: str(l['id']) for l in links}
    assert links[-1]['monitor'] is False and links[0]['monitor'] is True
    st = ok(admin.get('/api/shortcuts/status'))
    assert set(st) == {ids[n] for n in ('up', 'broken', 'down', 'nohead')}          # 'quiet' is not checked
    assert st[ids['up']]['up'] and st[ids['up']]['code'] == 302                   # a redirect to sign-in = up
    assert not st[ids['broken']]['up'] and not st[ids['down']]['up']
    assert st[ids['nohead']]['up'] and ('GET', 'https://nohead.example') in calls
    n = len(calls)
    ok(admin.get('/api/shortcuts/status'))
    assert len(calls) == n                                                         # kept for a minute


def test_apps_are_told_when_a_family_changes(admin, monkeypatch):
    import push
    import requests as rq
    fid = me(admin)['family']['id']
    monkeypatch.setattr(push, 'ENABLED', True)
    monkeypatch.setattr(push, 'changed', lambda family_id: push._pending.add(family_id))  # no thread: flushed below
    ok(admin.post('/api/family/members', json={'name': 'Sara', 'email': 'sara@example.com', 'apps': ['kooka']}), 201)
    calls = []

    class R:
        status_code = 200

    monkeypatch.setattr(rq, 'post', lambda url, **kw: calls.append((url, kw)) or R())
    told = push.flush()
    assert told == {'kooka': [fid], 'wallaby': [fid], 'pelican': [fid]}
    assert {u for u, _ in calls} == {f'http://{a}.test/api/hub/changed' for a in ('kooka', 'wallaby', 'pelican')}
    assert all(kw['json'] == {'family': fid} for _, kw in calls)
    assert {kw['headers']['Authorization'] for _, kw in calls} == {'Bearer ' + k for k in KEYS.values()}
    assert push.flush() == {}   # nothing pending any more

    def down(url, **kw):
        raise rq.ConnectionError()
    monkeypatch.setattr(rq, 'post', down)
    push._pending.add(fid)
    assert push.flush() == {}   # an app that is down: logged, the periodic refresh catches up


def test_only_documents_between_apps_may_be_big(admin, client, monkeypatch):
    import service
    fid, uid = me(admin)['family']['id'], me(admin)['user']['id']
    big = {'content': 'x' * (2 * 1024 * 1024)}
    assert admin.put('/api/family', json={'name': 'x', **big}).status_code == 413

    class R:
        status_code = 201
        def json(self): return {'id': 5, 'url': 'https://pa/#/doc/5'}
    monkeypatch.setattr(service.requests, 'request', lambda method, url, **kw: R())
    r = service_(client, 'kooka', 'POST', f'/apps/pelican/families/{fid}/documents?user={uid}', json=big)
    assert r.status_code == 201
    # Listed calls of phase 3, and nothing else between those apps
    assert service_(client, 'pelican', 'PUT', f'/apps/kooka/families/{fid}/deadlines/pelican-3?user={uid}', json={}).status_code == 201
    assert service_(client, 'pelican', 'PUT', f'/apps/kooka/families/{fid}/deadlines/other-3?user={uid}', json={}).status_code == 403
    assert service_(client, 'pelican', 'PUT', f'/apps/kooka/families/{fid}/deadlines/pelican-card-3?user={uid}', json={}).status_code == 201
    assert service_(client, 'pelican', 'DELETE', f'/apps/kooka/families/{fid}/deadlines/pelican-card-3?user={uid}').status_code == 201
    assert service_(client, 'pelican', 'PUT', f'/apps/kooka/families/{fid}/deadlines/pelican-card-x?user={uid}', json={}).status_code == 403
    assert service_(client, 'wallaby', 'GET', f'/apps/pelican/families/{fid}/plans?user={uid}&child=4').status_code == 201
    assert service_(client, 'wallaby', 'GET', f'/apps/pelican/families/{fid}/documents?user={uid}').status_code == 403


def test_home_summary_asks_only_the_apps_the_person_uses(admin, monkeypatch):
    import requests as rq
    import summary
    asked = []

    class R:
        status_code = 200
        def __init__(self, url): self.url = url
        def json(self): return {'from': self.url.split('/')[2]}

    def fake(url, **kw):
        asked.append((url, kw['params'], kw['headers']['Authorization']))
        if 'wallaby' in url:
            raise rq.ConnectionError()
        return R(url)
    monkeypatch.setattr(summary.requests, 'get', fake)
    fid, uid = me(admin)['family']['id'], me(admin)['user']['id']
    r = ok(admin.get('/api/home/summary'))
    assert r['apps'] == {'kooka': {'from': 'kooka.test'}, 'wallaby': None, 'pelican': {'from': 'pelican.test'}}
    assert {u for u, _, _ in asked} == {f'http://{a}.test/api/hub/families/{fid}/summary' for a in ('kooka', 'wallaby', 'pelican')}
    assert all(p == {'user': uid, 'level': 'full', 'from': 'wombat'} for _, p, _ in asked)
    ok(admin.put(f'/api/family/members/{uid}', json={'apps': ['pelican']}))
    asked.clear()
    assert set(ok(admin.get('/api/home/summary'))['apps']) == {'pelican'} and len(asked) == 1


def _fake_http(monkeypatch, routes):
    """Answers for widgets.requests.request: {(method, url): json | status code | exception}."""
    import widgets
    calls = []

    class R:
        def __init__(self, data, code=200):
            self.data, self.status_code, self.text = data, code, data if isinstance(data, str) else ''
        def json(self): return self.data

    def request(method, url, **kw):
        calls.append((method, url, kw))
        got = routes.get((method, url))
        if isinstance(got, Exception):
            raise got
        if isinstance(got, int):
            return R(None, got)
        if got is None:
            return R(None, 404)
        return R(got(kw) if callable(got) else got)
    monkeypatch.setattr(widgets.requests, 'request', request)
    widgets.clear()
    return calls


def test_widgets_read_the_services_and_keep_keys_on_the_server(admin, client, monkeypatch):
    calls = _fake_http(monkeypatch, {
        ('GET', 'https://kwirc.example/api/widget'): {'items': [{'label': 'Download', 'value': '2 in corso'}, {'label': 'Vetrina', 'value': '5 nuovi'}]},
        ('GET', 'http://jellyfin:8096/Sessions'): [{'NowPlayingItem': {'Name': 'Dune'}, 'PlayState': {'PlayMethod': 'Transcode'}}, {'NowPlayingItem': {'Name': 'Up'}}, {}],
        ('GET', 'http://jellyfin:8096/Items/Counts'): {'MovieCount': 325, 'SeriesCount': 40},
        ('GET', 'http://adguard/control/stats'): {'num_dns_queries': 12345, 'num_blocked_filtering': 2469},
        ('GET', 'http://adguard/control/status'): {'protection_enabled': True},
        ('GET', 'http://prom:9090/api/v1/query'): lambda kw: {'data': {'result': [{'value': [0, {'up': '1', 'disk': '0.42'}[kw['params']['query']]]}]}},
    })
    links = ok(admin.post('/api/family/shortcuts', json={'name': 'kwIRC', 'url': 'https://kwirc.example',
                                                         'widget': {'type': 'kwirc', 'secrets': {'token': 'kw_secret'}}}), 201)
    links = ok(admin.post('/api/family/shortcuts', json={'name': 'Jellyfin', 'url': 'https://jf.example',
                                                         'widget': {'type': 'jellyfin', 'url': 'http://jellyfin:8096', 'secrets': {'api_key': 'jf-key'}}}), 201)
    links = ok(admin.post('/api/family/shortcuts', json={'name': 'AdGuard', 'url': 'http://adguard',
                                                         'widget': {'type': 'adguard', 'secrets': {'username': 'a', 'password': 'p'}}}), 201)
    links = ok(admin.post('/api/family/shortcuts', json={'name': 'Server', 'url': 'http://prom:9090', 'widget': {'type': 'prometheus', 'queries': [
        {'label': 'Backup', 'query': 'up', 'format': 'bool'}, {'label': 'Disco', 'query': 'disk', 'format': 'ratio'}]}}), 201)
    ids = {l['name']: str(l['id']) for l in links}
    # the admin sees the settings, and for keys only whether they are set
    jf = next(l for l in links if l['name'] == 'Jellyfin')
    assert jf['widget']['type'] == 'jellyfin' and jf['widget_secrets'] == {'api_key': True} and 'jf-key' not in str(links)
    data = ok(admin.get('/api/shortcuts/widgets'))
    assert data[ids['kwIRC']]['items'][0] == {'label': 'Download', 'value': '2 in corso'}
    kw = next(c for c in calls if c[1] == 'https://kwirc.example/api/widget')
    assert kw[2]['headers'] == {'Authorization': 'Bearer kw_secret'}
    assert data[ids['Jellyfin']]['items'][:2] == [{'key': 'playing', 'value': '2'}, {'key': 'transcoding', 'value': '1', 'state': 'warn'}]
    assert data[ids['AdGuard']]['items'] == [{'key': 'dns_queries', 'value': '12.345'}, {'key': 'dns_blocked', 'value': '20.0%'},
                                             {'key': 'protection', 'value_key': 'on', 'params': {}, 'state': 'ok'}]
    assert data[ids['Server']]['items'] == [{'label': 'Backup', 'value_key': 'ok', 'params': {}, 'state': 'ok'}, {'label': 'Disco', 'value': '42.0%'}]
    n = len(calls)
    ok(admin.get('/api/shortcuts/widgets'))
    assert len(calls) == n                                                          # kept for a minute
    # saving again without the key keeps it; another kind of widget starts without
    ok(admin.put(f"/api/family/shortcuts/{ids['Jellyfin']}", json={'name': 'Jellyfin', 'url': 'https://jf.example',
                                                                   'widget': {'type': 'jellyfin', 'url': 'http://jellyfin:8096'}}))
    links = ok(admin.get('/api/family/shortcuts'))
    assert next(l for l in links if l['name'] == 'Jellyfin')['widget_secrets'] == {'api_key': True}
    # members see the lines, never the settings
    ok(admin.post('/api/family/members', json={'name': 'Sara', 'email': 'sara@example.com', 'apps': []}), 201)
    sara, _ = _session_for(client, 'sara@example.com')
    seen = ok(sara.get('/api/shortcuts'))
    assert all(l['has_widget'] and 'widget' not in l and 'widget_secrets' not in l for l in seen)
    assert 'jf-key' not in str(seen) and 'jellyfin:8096' not in str(seen)
    assert set(ok(sara.get('/api/shortcuts/widgets'))) == set(ids.values())


def test_widget_errors_are_said_not_raised(admin, monkeypatch):
    import requests as rq
    _fake_http(monkeypatch, {('GET', 'http://down.example/api/widget'): rq.ConnectionError(),
                             ('GET', 'http://locked.example/control/stats'): 401})
    ok(admin.post('/api/family/shortcuts', json={'name': 'Down', 'url': 'http://down.example', 'widget': {'type': 'kwirc'}}), 201)
    links = ok(admin.post('/api/family/shortcuts', json={'name': 'Locked', 'url': 'http://locked.example', 'widget': {'type': 'adguard'}}), 201)
    data = ok(admin.get('/api/shortcuts/widgets'))
    assert sorted(v['error'] for v in data.values()) == ['refused', 'unreachable']
    assert admin.post('/api/family/shortcuts', json={'name': 'X', 'url': 'http://x', 'widget': {'type': 'nope'}}).status_code == 400


def test_widget_readers(monkeypatch):
    import widgets
    from datetime import datetime, timedelta, timezone
    soon = (datetime.now(timezone.utc) + timedelta(days=5)).strftime('%Y-%m-%d %H:%M:%S')
    later = (datetime.now(timezone.utc) + timedelta(days=60)).strftime('%Y-%m-%d %H:%M:%S')

    def ubus(kw):
        obj, method = kw['json']['params'][1:3]
        return {'result': {('session', 'login'): [0, {'ubus_rpc_session': 'S'}], ('iwinfo', 'devices'): [0, {'devices': ['wlan0', 'wlan1']}],
                           ('iwinfo', 'assoclist'): [0, {'results': [{}, {}, {}]}],
                           ('system', 'info'): [0, {'uptime': 3 * 86400 + 7200, 'load': [13107, 0, 0]}]}[(obj, method)]}
    _fake_http(monkeypatch, {
        ('POST', 'http://npm:81/api/tokens'): {'token': 'T'},
        ('GET', 'http://npm:81/api/nginx/proxy-hosts'): [{'enabled': 1}, {'enabled': 1}, {'enabled': 0}],
        ('GET', 'http://npm:81/api/nginx/certificates'): [{'expires_on': soon}, {'expires_on': later}],
        ('GET', 'http://portainer:9000/api/endpoints'): [{'Id': 2}],
        ('GET', 'http://portainer:9000/api/endpoints/2/docker/containers/json'): [
            {'State': 'running', 'Status': 'Up 3 days (healthy)'}, {'State': 'running', 'Status': 'Up 1 hour (unhealthy)'}, {'State': 'exited'}],
        ('GET', 'http://grafana/api/health'): {'database': 'ok'},
        ('GET', 'http://grafana/api/alertmanager/grafana/api/v2/alerts'): [{}, {}],
        ('GET', 'https://opnsense/api/routes/gateway/status'): {'items': [{'status': 'none', 'delay': '12.3 ms'}]},
        ('GET', 'https://opnsense/api/diagnostics/traffic/interface'): {'interfaces': {'wan': {'bytes received': '1000', 'bytes transmitted': '500'}}},
        ('GET', 'https://opnsense/api/diagnostics/system/system_resources'): {'memory': {'total': '1000', 'used': '420'}},
        ('POST', 'http://ap1/ubus'): ubus,
    })
    read = lambda kind, url, **sec: widgets._safe_read((1, {'type': kind, 'url': url}, sec))['items']
    assert read('npm', 'http://npm:81', email='e', password='p') == [
        {'key': 'proxy_hosts', 'value_key': 'hosts_value', 'params': {'on': 2, 'off': 1}},
        {'key': 'certificates', 'value_key': 'certs_soon', 'params': {'n': 1}, 'state': 'warn'}]
    assert read('portainer', 'http://portainer:9000', token='t') == [
        {'key': 'containers', 'value_key': 'containers_value', 'params': {'running': 2, 'stopped': 1}},
        {'key': 'unhealthy', 'value': '1', 'state': 'bad'}]
    assert read('grafana', 'http://grafana', token='t')[0] == {'key': 'alerts', 'value': '2', 'state': 'bad'}
    assert read('opnsense', 'https://opnsense', key='k', secret='s') == [
        {'key': 'internet', 'value': '12.3 ms', 'state': 'ok'}, {'key': 'memory', 'value': '42%'}]   # traffic needs two readings
    assert read('openwrt', 'http://ap1', username='u', password='p') == [
        {'key': 'wifi_clients', 'value': '6'}, {'key': 'uptime', 'value': '3 g 2 h'}, {'key': 'load', 'value': '0.20'}]


def test_home_assistant_widget(admin, monkeypatch):
    import widgets
    _fake_http(monkeypatch, {
        ('GET', 'http://ha:8123/api/states'): [
            {'entity_id': 'person.anna', 'state': 'home'}, {'entity_id': 'person.luca', 'state': 'not_home'},
            {'entity_id': 'light.cucina', 'state': 'on'}, {'entity_id': 'light.sala', 'state': 'off'},
            {'entity_id': 'update.core', 'state': 'on'}, {'entity_id': 'sensor.vecchio', 'state': 'unavailable'}],
        ('GET', 'http://ha:8123/api/states/sensor.temp'): {'state': '21.46', 'attributes': {'unit_of_measurement': '°C', 'friendly_name': 'Soggiorno'}},
        ('GET', 'http://ha:8123/api/states/lock.porta'): {'state': 'locked', 'attributes': {}},
    })
    read = lambda **cfg: widgets._safe_read((1, {'type': 'homeassistant', 'url': 'http://ha:8123', **cfg}, {'token': 't'}))
    assert read()['items'] == [
        {'key': 'ha_people', 'value_key': 'ha_people_value', 'params': {'home': 1, 'all': 2}},
        {'key': 'ha_lights', 'value': '1'}, {'key': 'ha_updates', 'value': '1', 'state': 'warn'},
        {'key': 'ha_unavailable_n', 'value': '1', 'state': 'warn'}]
    assert read(entities=[{'label': '', 'entity': 'sensor.temp'}, {'label': 'Porta', 'entity': 'lock.porta'},
                          {'label': 'Garage', 'entity': 'cover.garage'}])['items'] == [
        {'value': '21.5 °C', 'label': 'Soggiorno'}, {'value_key': 'ha_locked', 'params': {}, 'label': 'Porta'},
        {'label': 'Garage', 'value_key': 'ha_missing', 'params': {}, 'state': 'warn'}]
    # The entities are checked when saved
    r = admin.post('/api/family/shortcuts', json={'name': 'Casa', 'url': 'http://ha:8123', 'widget': {
        'type': 'homeassistant', 'entities': [{'label': 'x', 'entity': 'sensor.temp; drop'}], 'secrets': {'token': 't'}}})
    assert r.status_code == 400


def test_home_assistant_observer_widget(monkeypatch):
    import widgets
    row = lambda name, cls, body: f'<tr><td>{name}:</td>\n<td class="{cls}">\n  {body}\n</td></tr>'
    good = row('Supervisor', 'connected', 'Connected') + row('Supported', 'connected', 'Supported') + row('Healthy', 'connected', 'Healthy')
    bad = (row('Supervisor', 'connected', 'Connected') + row('Supported', 'connected', 'Supported')
           + row('Healthy', 'disconnected', 'Unhealthy\n <li class="reason"><a href="https://www.home-assistant.io/more-info/unhealthy/docker">docker</a></li>'))
    down = row('Supervisor', 'disconnected', 'Disconnected') + '<pre class="log">boot…</pre>'
    _fake_http(monkeypatch, {('GET', 'http://ha1:4357'): f'<html>{good}</html>', ('GET', 'http://ha2:4357'): bad,
                             ('GET', 'http://ha3:4357'): down, ('GET', 'http://ha4:4357'): '<html>altro</html>'})
    read = lambda url: widgets._safe_read((1, {'type': 'ha_observer', 'url': url}, {}))
    assert read('http://ha1:4357')['items'] == [
        {'key': 'ha_supervisor', 'value_key': 'ha_connected', 'params': {}, 'state': 'ok'},
        {'key': 'ha_supported', 'value_key': 'ok', 'params': {}, 'state': 'ok'},
        {'key': 'ha_healthy', 'value_key': 'ok', 'params': {}, 'state': 'ok'}]
    assert read('http://ha2:4357')['items'][2] == {'key': 'ha_healthy', 'value_key': 'ha_healthy_no', 'params': {'reasons': 'docker'}, 'state': 'bad'}
    assert read('http://ha3:4357')['items'] == [{'key': 'ha_supervisor', 'value_key': 'ha_disconnected', 'params': {}, 'state': 'bad'}]
    assert read('http://ha4:4357') == {'error': 'not_data', 'params': {}}


def test_jellyfin_key_is_sent_the_current_way(monkeypatch):
    import widgets
    calls = _fake_http(monkeypatch, {('GET', 'http://jf:8096/Sessions'): [], ('GET', 'http://jf:8096/Items/Counts'): {}})
    widgets._safe_read((1, {'type': 'jellyfin', 'url': 'http://jf:8096'}, {'api_key': ' abc123 '}))
    h = calls[0][2]['headers']
    assert 'Token="abc123"' in h['Authorization'] and h['Authorization'].startswith('MediaBrowser ') and h['X-Emby-Token'] == 'abc123'


def test_quokka_asks_and_tells_the_unread(admin, client, monkeypatch):
    import push
    import service
    monkeypatch.setenv('WOMBAT_APPS', 'kooka,wallaby,pelican,quokka')
    monkeypatch.setenv('WOMBAT_APP_QUOKKA_URL', 'https://mail.example')
    monkeypatch.setenv('WOMBAT_APP_QUOKKA_KEY', 'k-quokka-' + 'q' * 30)
    monkeypatch.setitem(KEYS, 'quokka', 'k-quokka-' + 'q' * 30)
    fid, uid = me(admin)['family']['id'], me(admin)['user']['id']
    ok(admin.put(f'/api/family/members/{uid}', json={'apps': ['kooka', 'pelican', 'quokka']}))
    calls = []

    class R:
        status_code = 201
        def json(self): return {'id': 5}

    monkeypatch.setattr(service.requests, 'request', lambda method, url, **kw: calls.append((method, url)) or R())
    # Who signed in to Quokka with Pocket ID, then Kooka and Pelican on their behalf
    who = ok(service_(client, 'quokka', 'POST', '/whoami', json={'issuer': 'https://id.example', 'subject': 's1',
                                                                 'email': 'fil@example.com', 'email_verified': True}))
    assert who['known'] and [f['hub_id'] for f in who['families']] == [fid]
    assert 'hub_url' in who
    ok(service_(client, 'quokka', 'POST', f'/apps/kooka/families/{fid}/reminders?user={uid}', json={'title': 'x'}), 201)
    ok(service_(client, 'quokka', 'GET', f'/apps/kooka/families/{fid}/calendar/busy?user={uid}&start=2026-12-01'), 201)
    ok(service_(client, 'quokka', 'POST', f'/apps/pelican/families/{fid}/imports?user={uid}', json={}), 201)
    assert [c[1].split('/api/hub/')[1] for c in calls] == [f'families/{fid}/reminders', f'families/{fid}/calendar/busy',
                                                          f'families/{fid}/imports']
    assert service_(client, 'quokka', 'GET', f'/apps/kooka/families/{fid}/lists?user={uid}').status_code == 403
    # Without Kooka for this person: no
    ok(admin.put(f'/api/family/members/{uid}', json={'apps': ['quokka']}))
    assert service_(client, 'quokka', 'POST', f'/apps/kooka/families/{fid}/reminders?user={uid}', json={}).status_code == 403
    # The home summary: Quokka is asked too, at its own address (SnappyMail's ?Name/…)
    import summary
    asked = []

    class S:
        status_code = 200
        def json(self): return {'linked': True, 'unread': 3, 'mailboxes': [{'address': 'fil@example.com', 'unread': 3}]}

    monkeypatch.setattr(summary.requests, 'get', lambda url, **kw: asked.append((url, kw['params'], kw['headers'])) or S())
    assert ok(admin.get('/api/home/summary'))['apps']['quokka']['unread'] == 3
    assert asked[0][0] == f'https://mail.example/?QuokkaHubSummary/{fid}' and asked[0][1]['user'] == uid
    assert asked[0][2]['Authorization'] == 'Bearer k-quokka-' + 'q' * 30
    # Wombat never asks Quokka for families or changes
    import api_import
    posted, exported = [], []
    monkeypatch.setattr(push.requests, 'post', lambda url, **kw: posted.append(url) or R())
    push._pending.add(fid)
    push.flush()
    assert posted and not any('mail.example' in u for u in posted)
    monkeypatch.setattr(api_import, 'fetch_export', lambda app: exported.append(app['id']) or [])
    assert 'quokka' not in [a['id'] for a in ok(admin.get('/api/import/preview'))['apps']]
    assert sorted(exported) == ['kooka', 'pelican', 'wallaby']


def test_beszel_widget(monkeypatch):
    import requests as rq
    import widgets
    up = {'id': '2', 'name': 'nas', 'status': 'up', 'info': {'cpu': 12.4, 'mp': 83.2, 'dp': 91, 'efs': {'backup': 40.5}, 'u': 90000, 'dt': 61.4}}
    down = {'id': '3', 'name': 'pve2', 'status': 'down', 'info': {'cpu': 50, 'mp': 1, 'dp': 1, 'u': 9}}
    state = {'tokens': ['t1'], 'items': [up, down], 'signins': 0}

    def sign_in(kw):
        assert kw['json'] == {'identity': 'r@x.it', 'password': 'p'}
        state['signins'] += 1
        return {'token': state['tokens'][-1]}

    def systems(kw):
        return {'items': state['items'] if kw['headers']['Authorization'] == state['tokens'][-1] else []}
    routes = {('POST', 'http://bz/api/collections/users/auth-with-password'): sign_in,
              ('GET', 'http://bz/api/collections/systems/records'): systems}
    _fake_http(monkeypatch, routes)
    read = lambda **sec: widgets._safe_read((1, {'type': 'beszel', 'url': 'http://bz/'}, sec or {'email': 'r@x.it', 'password': 'p'}))
    got = read()['systems']
    # the one that does not answer comes first, without its old numbers
    assert got[0] == {'name': 'pve2', 'status': 'down', 'bars': []}
    assert got[1] == {'name': 'nas', 'status': 'up', 'uptime': '1 g 1 h', 'temp': {'value': '61 °C', 'state': 'ok'}, 'bars': [
        {'key': 'cpu', 'pct': 12, 'state': 'ok'}, {'key': 'memory', 'pct': 83, 'state': 'warn'},
        {'key': 'disk', 'pct': 91, 'state': 'bad'}, {'label': 'backup', 'pct': 40, 'state': 'ok'}]}
    # one sign-in is kept, and made again when it has expired
    read()
    assert state['signins'] == 1
    state['tokens'].append('t2')
    assert len(read()['systems']) == 2 and state['signins'] == 2
    # nothing shared with the user, and a wrong password (PocketBase answers 400)
    state['items'] = []
    assert read()['error'] == 'beszel_none'
    widgets.clear()
    routes[('POST', 'http://bz/api/collections/users/auth-with-password')] = 400
    assert read()['error'] == 'refused'
    routes[('POST', 'http://bz/api/collections/users/auth-with-password')] = rq.ConnectionError()
    assert read()['error'] == 'unreachable'
