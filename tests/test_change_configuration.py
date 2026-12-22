"""Test actual Flask configuration routes against isolated SQLite fixtures."""
from datetime import datetime, timezone
import pytest
from app.extensions import db
from app.models import AppUser
from test_change_foundation import foundation


def signed_client(ctx, role='ADMIN'):
    app, users, _ = ctx
    user = db.session.get(AppUser, users[role])
    client = app.test_client()
    with client.session_transaction() as sess:
        sess.update(user_id=str(user.id), auth_user_id=str(user.auth_user_id), session_version=user.session_version,
                    last_seen=int(datetime.now(timezone.utc).timestamp()), csrf='test-csrf')
    return client


def write(client, method, path, data):
    return client.open(path, method=method, json=data, headers={'X-CSRF-Token':'test-csrf'})


@pytest.mark.parametrize('section',['environments','services','categories'])
def test_catalogue_crud(foundation, section):
    client = signed_client(foundation)
    base = '/api/v1/admin/change-'+section
    created = write(client,'POST', base, {'name':'Test master'})
    assert created.status_code == 201, created.json
    uid = created.json['data']['id']
    assert write(client,'POST',base,{'name':'TEST MASTER'}).status_code == 422
    assert write(client,'PATCH',base+'/'+uid,{'name':'Renamed','isActive':False}).status_code == 200
    listing = client.get('/api/v1/changes/configuration').json['data'][section]
    assert listing == []
    all_records = client.get(base).json['data']
    if section == 'categories':
        all_records = all_records['categories']
    assert all_records[0]['name'] == 'Renamed'
    assert all_records[0]['isActive'] is False


def test_category_subcategory(foundation):
    c = signed_client(foundation)
    base = '/api/v1/admin/change-categories'
    uid = write(c,'POST',base,{'name':'Network'}).json['data']['id']
    sub = write(c,'POST',f'{base}/{uid}/subcategories',{'name':'Firewall'})
    assert sub.status_code == 201
    subid = sub.json['data']['id']
    assert write(c,'PATCH',base+'/'+uid,{'isActive':False}).status_code == 200
    assert c.get('/api/v1/changes/configuration').json['data']['subcategories'] == []
    assert write(c,'POST',f'{base}/{uid}/subcategories',{'name':'Blocked'}).status_code == 422
    assert write(c,'PATCH',f'/api/v1/admin/change-subcategories/{subid}',{'isActive':False}).status_code == 200


@pytest.mark.parametrize('role',['AGENT','VIEWER'])
def test_admin_only(foundation,role):
    c = signed_client(foundation,role)
    assert c.get('/api/v1/admin/change-environments').status_code == 403
    assert write(c,'POST','/api/v1/admin/change-environments',{'name':'X'}).status_code == 403
    assert c.get('/admin/change-configuration/').status_code == 403
    assert c.get('/api/v1/changes/configuration').status_code == 200


def test_api_requires_csrf_and_login(foundation):
    app, _, _ = foundation
    assert app.test_client().get('/api/v1/changes/configuration').status_code == 401
    c = signed_client(foundation)
    assert c.post('/api/v1/admin/change-services',json={'name':'X'}).status_code == 400
    assert write(c,'POST','/api/v1/admin/change-services',{'name':'X','isActive':'false'}).status_code == 422


def test_ui_form_and_templates(foundation):
    c = signed_client(foundation)
    for path in ('/admin/','/admin/change-configuration/','/admin/change-configuration/categories',
                 '/admin/change-configuration/environments','/admin/change-configuration/services','/admin/users'):
        # Main admin route is /admin (no trailing slash).
        res = c.get(path.rstrip('/') if path=='/admin/' else path)
        assert res.status_code == 200, (path,res.status_code)
    response = c.post('/admin/change-configuration/environments/save',
                      data={'csrf_token':'test-csrf','name':'Production','is_active':'1'}, follow_redirects=True)
    assert response.status_code == 200 and b'Production' in response.data
