from app.extensions import db
from app.models import AppUser
from test_change_foundation import foundation
from test_change_configuration import signed_client, write

TECH = 'CHANGE_TECHNICAL_APPROVER'
BUS = 'CHANGE_BUSINESS_APPROVER'


def test_grant_both_revoke_and_history(foundation):
    _, users, _ = foundation
    c = signed_client(foundation)
    base = f"/api/v1/admin/users/{users['AGENT']}/change-permissions"
    assert write(c,'PUT',base,{'permissions':[TECH,BUS]}).status_code == 200
    assert write(c,'PUT',base,{'permissions':[TECH,BUS]}).status_code == 200
    assert len(c.get(base+'/history').json['data']) == 2
    assert write(c,'PUT',base,{'permissions':[TECH]}).json['data']['permissions'] == [TECH]
    assert len(c.get(base+'/history').json['data']) == 3
    assert c.get(f"/admin/change-configuration/users/{users['AGENT']}/history").status_code == 200


def test_viewer_rejected_and_non_admin_blocked(foundation):
    _, users, _ = foundation
    c = signed_client(foundation)
    base = f"/api/v1/admin/users/{users['VIEWER']}/change-permissions"
    assert write(c,'PUT',base,{'permissions':[TECH]}).status_code == 422
    assert write(c,'PUT',base,{'permissions':['BAD_CODE']}).status_code == 422
    assert write(signed_client(foundation,'AGENT'),'PUT',base,{'permissions':[TECH]}).status_code == 403


def test_demotion_revokes_permissions(foundation):
    _, users, _ = foundation
    c = signed_client(foundation)
    uid = users['AGENT']
    base = f'/api/v1/admin/users/{uid}/change-permissions'
    assert write(c,'PUT',base,{'permissions':[TECH,BUS]}).status_code == 200
    assert c.post(f'/admin/users/{uid}/update',data={'csrf_token':'test-csrf','role':'VIEWER','is_active':'KEEP'}).status_code == 302
    assert c.get(base).json['data']['permissions'] == []
    assert len(c.get(base+'/history').json['data']) == 4


def test_deactivation_preserves_but_disables_permissions(foundation):
    _, users, _ = foundation
    c = signed_client(foundation)
    uid = users['AGENT']
    base = f'/api/v1/admin/users/{uid}/change-permissions'
    assert write(c,'PUT',base,{'permissions':[TECH]}).status_code == 200
    assert c.post(f'/admin/users/{uid}/update',data={'csrf_token':'test-csrf','role':'AGENT','is_active':'0'}).status_code == 302
    data = c.get(base).json['data']
    assert data['permissions'] == [TECH] and data['effectivePermissions'] == []


def test_manage_user_permission_form(foundation):
    _, users, _ = foundation
    c = signed_client(foundation)
    path = f"/admin/change-configuration/users/{users['AGENT']}/permissions"
    res = c.post(path,data={'csrf_token':'test-csrf','permissions':[TECH]},follow_redirects=True)
    assert res.status_code == 200 and b'Change approval permissions saved.' in res.data
    assert c.get(f"/api/v1/admin/users/{users['AGENT']}/change-permissions").json['data']['permissions'] == [TECH]


def test_deactivation_in_change_review_allowed(foundation):
    from test_change_foundation import create_ticket
    _, users, _ = foundation
    uid = users['AGENT']
    create_ticket(foundation, status='REVIEW', assignee_id=uid)
    db.session.commit()
    c = signed_client(foundation)
    res = c.post(f'/admin/users/{uid}/update',data={'csrf_token':'test-csrf','role':'AGENT','is_active':'0'})
    assert res.status_code == 302
    assert not db.session.get(AppUser, uid).is_active


def test_deactivation_with_active_incident_blocked(foundation):
    from test_change_foundation import create_ticket
    _, users, _ = foundation
    uid = users['AGENT']
    create_ticket(foundation, ticket_type='INCIDENT', status='ASSIGNED', assignee_id=uid)
    db.session.commit()
    c = signed_client(foundation)
    res = c.post(f'/admin/users/{uid}/update',data={'csrf_token':'test-csrf','role':'AGENT','is_active':'0'})
    assert res.status_code == 302
    assert db.session.get(AppUser, uid).is_active
