"""End-to-end local Flask/SQLite tests; Supabase calls are mocked."""
import base64
import json
from datetime import timedelta
from uuid import uuid4

import pytest
from flask import g
from sqlalchemy import select, text

from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.models.identity import AppUser, Team, UserTeam, UserSecurityAudit
from app.models.permissions import UserPermission, UserPermissionHistory
from app.account_security import now
from app.auth import login_required
from app import auth, admin_management as admin

class LocalConfig(TestConfig):
    SUPABASE_SECRET_KEY = 'test-only'
    SUPABASE_URL = 'https://example.invalid'

@pytest.fixture
def ctx(monkeypatch):
    app = create_app(LocalConfig)
    @app.get('/protected-test')
    @login_required
    def protected():
        return str(g.current_user.id)
    remote = {}
    emails = []
    def create(email, password=None):
        uid = uuid4()
        remote[email] = {'id': str(uid), 'email': email, 'password': password,
                         'email_confirmed_at': '2026-01-01'}
        return {'id': str(uid)}
    def invite(email):
        emails.append(email)
        return create(email)
    def get_remote(uid):
        return next((v for v in remote.values() if v['id'] == str(uid)), None)
    def admin_password(uid, password, confirm_email=False):
        get_remote(uid)['password'] = password
        return {'id':str(uid)}
    def auth_login(email, password):
        r = remote.get(email)
        if not r or r['password'] != password:
            return None
        return {'user': {'id': r['id']}, 'access_token': r['id']}
    def set_password(token, value):
        get_remote(token)['password'] = value
    monkeypatch.setattr(admin, 'create_auth_user', create)
    monkeypatch.setattr(admin, 'invite_user_with_redirect', invite)
    monkeypatch.setattr(admin, 'get_auth_user', get_remote)
    monkeypatch.setattr(admin, 'admin_set_password', admin_password)
    monkeypatch.setattr(admin, 'send_password_recovery', lambda email: emails.append(email))
    monkeypatch.setattr(auth, '_supabase_password_login', auth_login)
    monkeypatch.setattr(auth, 'set_password', set_password)
    with app.app_context():
        with db.engine.begin() as conn:
            conn.execute(text("ATTACH DATABASE ':memory:' AS ims"))
            for table in (AppUser.__table__, Team.__table__, UserTeam.__table__, UserSecurityAudit.__table__, UserPermission.__table__, UserPermissionHistory.__table__):
                table.create(conn)
            # Only columns needed by existing deactivation guard.
            conn.execute(text("CREATE TABLE ims.tickets (id TEXT PRIMARY KEY, assignee_id TEXT, status TEXT, ticket_type TEXT DEFAULT 'INCIDENT')"))
        r = create('admin@example.test', 'AdminPass12345!')
        owner = AppUser(username='admin', email='admin@example.test', display_name='Admin',
                        role='ADMIN', auth_user_id=__import__('uuid').UUID(r['id']))
        db.session.add(owner)
        db.session.commit()
        admin_id = owner.id
    client = app.test_client()
    login(client, 'admin', 'AdminPass12345!')
    return app, client, remote, emails, admin_id


def csrf(client, page=None):
    if page:
        client.get(page)
    with client.session_transaction() as session:
        return session['csrf']

def login(client, name, password):
    return client.post('/login', data={'csrf_token': csrf(client, '/login'),
                                      'identifier': name, 'password': password})

def provision(ctx, username='agent', method='TEMPORARY'):
    app, client, remote, emails, _ = ctx
    response = client.post('/admin/users/invite', data={
        'csrf_token': csrf(client, '/admin/users'), 'username': username,
        'display_name': username.title(), 'email': username+'@example.test',
        'role': 'AGENT', 'activation_method': method})
    with app.app_context():
        u = db.session.scalar(select(AppUser).where(AppUser.username==username))
        assert u and not u.is_active and u.must_change_password
        uid = u.id
    return response, uid

def change(client, temporary, password='PersonalPassword123!'):
    return client.post('/change-password', data={
        'csrf_token': csrf(client, '/change-password'), 'temporary_password': temporary,
        'password': password, 'confirm_password': password})

def inspect(app, uid):
    with app.app_context():
        u = db.session.get(AppUser,uid)
        return u.is_active, u.activation_status, u.must_change_password, u.session_version

def test_direct_creation_first_login_and_audit(ctx):
    app, admin_client, remote, emails, actor = ctx
    response, uid = provision(ctx)
    temporary = remote['agent@example.test']['password']
    assert response.status_code == 200 and temporary in response.get_data(as_text=True)
    assert 'no-store' in response.headers['Cache-Control']
    assert not emails
    with admin_client.session_transaction() as s:
        assert temporary not in str(dict(s))
    assert temporary not in admin_client.get('/admin/users').get_data(as_text=True)
    user = app.test_client()
    assert login(user, 'agent', temporary).location.endswith('/change-password')
    assert user.get('/protected-test').location.endswith('/change-password')
    assert user.get('/admin/users').location.endswith('/change-password')
    with user.session_transaction() as s:
        assert 'user_id' not in s and 'access_token' not in s and temporary not in str(dict(s))
    assert change(user, temporary, temporary).location.endswith('/change-password')
    assert change(user, 'wrong').location.endswith('/change-password')
    assert inspect(app, uid)[:3] == (False,'PENDING_ACTIVATION',True)
    assert change(user, temporary).location == '/'
    assert user.get('/protected-test').status_code == 200
    assert user.get('/admin/users').status_code == 403
    assert inspect(app,uid)[:3] == (True,'ACTIVE',False)
    assert login(app.test_client(), 'agent', temporary).location.endswith('/login')
    assert login(app.test_client(), 'agent', 'PersonalPassword123!').location == '/'
    with app.app_context():
        logs = db.session.scalars(select(UserSecurityAudit).where(UserSecurityAudit.user_id==uid)).all()
        assert {l.action for l in logs} == {'USER_CREATED','PASSWORD_SETUP_COMPLETED'}
        assert logs[0].actor_id in (uid,actor)
        assert all(temporary not in str(l.__dict__) for l in logs)

def test_expiry_and_regeneration(ctx):
    app, a, remote, _, _ = ctx
    _, uid = provision(ctx)
    old = remote['agent@example.test']['password']
    u = app.test_client()
    assert login(u, 'agent', old).location.endswith('/change-password')
    with app.app_context():
        user=db.session.get(AppUser,uid)
        user.temporary_password_expires_at=now()-timedelta(seconds=1)
        db.session.commit()
    assert u.get('/change-password').location.endswith('/login')
    assert login(app.test_client(), 'agent', old).location.endswith('/login')
    r=a.post(f'/admin/users/{uid}/activate',data={'csrf_token':csrf(a,'/admin/users'),'activation_method':'TEMPORARY'})
    new=remote['agent@example.test']['password']
    assert new != old and new in r.get_data(as_text=True)
    assert login(app.test_client(),'agent',old).location.endswith('/login')
    assert login(app.test_client(),'agent',new).location.endswith('/change-password')

def test_reset_revokes_old_cookies_and_blocks_self_reset(ctx):
    app,a,remote,_,actor=ctx
    _,uid=provision(ctx)
    p=remote['agent@example.test']['password']
    old=app.test_client()
    login(old,'agent',p)
    change(old,p)
    assert old.get('/protected-test').status_code==200
    r=a.post(f'/admin/users/{uid}/reset-password',data={'csrf_token':csrf(a,'/admin/users'),'activation_method':'TEMPORARY'})
    assert r.status_code==200
    new=remote['agent@example.test']['password']
    newer=app.test_client()
    login(newer,'agent',new)
    change(newer,new)
    # Old auth cookie isn't restored even after account becomes active again.
    assert old.get('/protected-test').location.endswith('/login')
    assert newer.get('/protected-test').status_code==200
    assert a.post(f'/admin/users/{actor}/reset-password',data={'csrf_token':csrf(a,'/admin/users'),'activation_method':'TEMPORARY'}).status_code==302
    assert inspect(app,actor)[0]

def token(uid, method, timestamp):
    claims={'sub': uid, 'amr':[{'method':method,'timestamp':timestamp}]}
    return 'header.'+base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')+'.signature'

def test_email_invite_and_recovery(ctx,monkeypatch):
    app,a,remote,emails,_=ctx
    r,uid=provision(ctx,method='EMAIL')
    assert r.status_code==302 and emails==['agent@example.test']
    auth_id=remote['agent@example.test']['id']
    monkeypatch.setattr(auth,'auth_user_from_token',lambda t:remote['agent@example.test'])
    monkeypatch.setattr(auth,'set_password',lambda t,p:remote['agent@example.test'].update(password=p))
    user=app.test_client()
    def submit(method,ts):
        return user.post('/accept-invite',data={'csrf_token':csrf(user,'/accept-invite'),'access_token':token(auth_id,method,ts),'password':'EmailPassword123!','confirm_password':'EmailPassword123!'})
    assert submit('password',int(now().timestamp())).status_code==302
    assert not inspect(app,uid)[0]
    assert submit('otp',0).status_code==302
    assert not inspect(app,uid)[0]
    assert submit('otp',int(now().timestamp())).status_code==302
    assert inspect(app,uid)[0]
    assert login(user,'agent','EmailPassword123!').location=='/'
    r=a.post(f'/admin/users/{uid}/reset-password',data={'csrf_token':csrf(a,'/admin/users'),'activation_method':'EMAIL'})
    assert r.status_code==302 and len(emails)==2
    assert not inspect(app,uid)[0]
    assert user.get('/protected-test').location.endswith('/login')
    assert submit('recovery',int(now().timestamp())).status_code==302
    assert inspect(app,uid)[0]

def test_email_cannot_activate_direct_user_and_csrf(ctx,monkeypatch):
    app,a,remote,_,_=ctx
    _,uid=provision(ctx)
    u=app.test_client()
    monkeypatch.setattr(auth,'auth_user_from_token',lambda t:remote['agent@example.test'])
    r=u.post('/accept-invite',data={'csrf_token':csrf(u,'/accept-invite'),'access_token':token(remote['agent@example.test']['id'],'otp',int(now().timestamp())),'password':'OtherPassword123!','confirm_password':'OtherPassword123!'})
    assert r.status_code==302 and not inspect(app,uid)[0]
    assert a.post(f'/admin/users/{uid}/activate',data={'activation_method':'TEMPORARY'}).status_code==400
    assert u.post('/change-password',data={}).status_code==400

def test_failed_reset_stays_inactive(ctx,monkeypatch):
    app,a,remote,_,_=ctx
    _,uid=provision(ctx)
    u=app.test_client()
    p=remote['agent@example.test']['password']
    login(u,'agent',p)
    change(u,p)
    def fail(*args,**kw):
        raise admin.SupabaseInviteError('mock failure')
    monkeypatch.setattr(admin,'admin_set_password',fail)
    r=a.post(f'/admin/users/{uid}/reset-password',data={'csrf_token':csrf(a,'/admin/users'),'activation_method':'EMAIL'})
    assert r.status_code==302
    assert inspect(app,uid)[:3]==(False,'INACTIVE',False)
    assert u.get('/protected-test').location.endswith('/login')

def test_method_switch_reactivation_and_old_setup_cookie(ctx,monkeypatch):
    app,a,remote,emails,_=ctx
    _,uid=provision(ctx)
    old=remote['agent@example.test']['password']
    u=app.test_client()
    login(u,'agent',old)
    assert a.post(f'/admin/users/{uid}/activate',data={'csrf_token':csrf(a,'/admin/users'),'activation_method':'EMAIL'}).status_code==302
    assert emails==['agent@example.test']
    assert u.get('/change-password').location.endswith('/login')
    assert login(app.test_client(),'agent',old).location.endswith('/login')
    r=a.post(f'/admin/users/{uid}/activate',data={'csrf_token':csrf(a,'/admin/users'),'activation_method':'TEMPORARY'})
    assert r.status_code==200
    new=remote['agent@example.test']['password']
    assert new != old
    assert login(app.test_client(),'agent',new).location.endswith('/change-password')

def test_temporary_display_cannot_be_reposted_with_same_csrf(ctx):
    app,a,remote,_,_=ctx
    csrf_value=csrf(a,'/admin/users')
    data={'csrf_token':csrf_value,'username':'other','display_name':'Other','email':'other@example.test','role':'AGENT','activation_method':'TEMPORARY'}
    r=a.post('/admin/users/invite',data=data)
    assert r.status_code==200
    assert a.post('/admin/users/invite',data=data).status_code==400

def test_postgres_migration_model_columns(ctx):
    app,*_=ctx
    with app.app_context():
        assert {'activation_method','must_change_password','temporary_password_expires_at','password_changed_at','session_version'} <= set(AppUser.__table__.columns.keys())
        assert db.metadata.tables['ims.user_security_audit'] is UserSecurityAudit.__table__
