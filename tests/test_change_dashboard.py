"""Phase 6A isolated UI/API, lifecycle and metric / drill-down tests."""
from datetime import datetime, timezone, timedelta
from uuid import UUID

from app.extensions import db
from app.models import ChangeExecution, ChangeScheduleRevision, Ticket, AppUser, Team
from app.services import change_dashboard_service as workspace
from app.services.permission_service import set_permissions
from app.services.change_approval_service import TECH
from test_change_foundation import foundation, create_ticket
from test_change_drafts import draft
from test_change_approvals import approvals, act
from test_change_execution import started, action, finish, close, get
from test_change_scheduling import scheduled
from test_change_configuration import write, signed_client


def metrics(client, scope='all'):
    r = client.get('/api/v1/changes/workspace?scope='+scope)
    assert r.status_code == 200, r.json
    return r.json['data']


def assert_drilldowns(client):
    data = metrics(client)
    for key, expected in data['counts'].items():
        r = client.get('/api/v1/changes?scope=all&metric='+key)
        assert r.status_code == 200, (key, r.json)
        assert r.json['data']['total'] == expected, (key, expected, r.json)


def test_pending_approval_and_dashboard_scopes(approvals):
    ctx,c,p = approvals
    assert metrics(c['VIEWER'],'my')['counts']['total'] == 0
    assert metrics(c['VIEWER'])['counts']['total'] == 1
    assert metrics(c['AGENT'],'my')['counts']['total'] == 1
    assert c['VIEWER'].get('/changes/workspace').status_code == 200
    assert c['VIEWER'].get('/changes/workspace?scope=all').status_code == 200
    assert c['VIEWER'].get('/changes/?metric=total').status_code == 200
    assert ctx[0].test_client().get('/api/v1/changes/workspace').status_code == 401
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code == 200
    assert metrics(c['VIEWER'])['counts']['technical'] == 1
    assert metrics(c['VIEWER'])['counts']['business'] == 0
    assert_drilldowns(c['VIEWER'])
    assert act(c['TECH'],p,4,'APPROVE').status_code == 200
    assert metrics(c['VIEWER'])['counts']['technical'] == 0
    assert metrics(c['VIEWER'])['counts']['business'] == 1
    assert_drilldowns(c['VIEWER'])
    assert act(c['BUS'],p,5,'APPROVE').status_code == 200
    assert metrics(c['VIEWER'])['counts']['approved'] == 1


def test_review_clarifications_and_success_rates(started):
    ctx,c,p = started
    assert metrics(c['ADMIN'])['counts']['in_progress'] == 1
    assert finish(c['AGENT'],p,7).status_code == 200
    assert metrics(c['ADMIN'])['success_rate'] is None
    assert metrics(c['ADMIN'])['counts']['implemented'] == 1
    assert metrics(c['ADMIN'])['counts']['review'] == 1
    for role in ('ADMIN','AGENT','VIEWER'):
        assert get(c[role],'/api/v1/changes/my-reviews') == []
    assert len(get(c['TECH'],'/api/v1/changes/my-reviews')) == 1
    assert c['TECH'].get('/changes/my-reviews').status_code == 200
    assert action(c['TECH'],p,8,'REQUEST_CLARIFICATION',reason='Evidence please').status_code == 200
    pending=get(c['AGENT'],'/api/v1/changes/my-clarifications')['pending']
    assert len(pending)==1
    for role in ('ADMIN','TECH','VIEWER'):
        assert not get(c[role],'/api/v1/changes/my-clarifications')['pending']
    assert c['AGENT'].get('/changes/my-clarifications').status_code == 200
    q=pending[0]['clarificationId']
    assert action(c['AGENT'],p,9,'RESPOND_CLARIFICATION',clarificationId=q,reason='Evidence supplied').status_code == 200
    rows=get(c['AGENT'],'/api/v1/changes/my-clarifications')
    assert not rows['pending'] and rows['history'][0]['state']=='RESPONDED'
    assert action(c['TECH'],p,10,'RESOLVE_CLARIFICATION',clarificationId=q,reason='Confirmed').status_code == 200
    assert close(c['TECH'],p,11).status_code == 200
    result=metrics(c['VIEWER'])
    assert result['success_rate']==100 and result['on_time_rate'] is None
    assert result['counts']['successful']==1 and result['counts']['closed_implemented']==1
    assert get(c['AGENT'],'/api/v1/changes/my-clarifications')['history'][0]['state']=='RESOLVED'
    assert_drilldowns(c['VIEWER'])
    assert c['AGENT'].get('/changes/my-clarifications').status_code == 200


def test_schedule_metrics_locked_window(scheduled):
    ctx,c,p,dates=scheduled
    result=metrics(c['VIEWER'])
    assert result['counts']['scheduled']==1 and len(result['upcoming'])==1
    # Simulate evaluating after the scheduled window without starting.
    ticket_id=UUID(p.rsplit('/',1)[1])
    schedule=db.session.query(ChangeScheduleRevision).filter_by(ticket_id=ticket_id,schedule_status='CONFIRMED').one()
    future=schedule.planned_end_at.replace(tzinfo=timezone.utc)+timedelta(seconds=1)
    viewer=db.session.get(AppUser,ctx[1]['VIEWER'])
    assert workspace.dashboard(viewer,'all',future)['counts']['missed']==1
    assert action(c['AGENT'],p,7,'START_IMPLEMENTATION',reason='Approved early start').status_code==200
    data=metrics(c['VIEWER'])
    assert data['counts']['on_time']==1 and data['on_time_rate']==100 and data['counts']['missed']==0
    assert workspace.dashboard(viewer,'all',future)['counts']['overrun']==1
    assert_drilldowns(c['VIEWER'])


def test_combined_scope_and_type_filter(draft):
    ctx,data,_=draft
    from test_change_drafts import create
    assert create(ctx,data).status_code==201
    # An unrelated terminal incident and a viewer-owned request.
    create_ticket(ctx,ticket_type='INCIDENT',status='CLOSED',title='Unrelated incident',resolution_summary='Resolved')
    create_ticket(ctx,ticket_type='SERVICE_REQUEST',status='COMPLETED',title='My completed request',created_by=ctx[1]['VIEWER'],completion_summary='Done',completed_at=datetime.now(timezone.utc))
    db.session.commit()
    v=signed_client(ctx,'VIEWER')
    page=v.get('/')
    assert page.status_code==200
    assert b'My completed request' in page.data and b'Network upgrade' not in page.data
    all_page=v.get('/?scope=all&metric=total')
    assert b'Network upgrade' in all_page.data and b'My completed request' in all_page.data
    assert b'Unrelated incident' not in all_page.data
    assert b'My completed request' not in v.get('/?scope=all&ticket_type=CHANGE_REQUEST').data
    assert b'Network upgrade' in v.get('/?scope=all&ticket_type=CHANGE_REQUEST&metric=open_changes').data

def test_refresh_does_not_extend_session(draft):
    ctx,_,_=draft
    c=signed_client(ctx,'AGENT')
    old=int(datetime.now(timezone.utc).timestamp())-120
    with c.session_transaction() as session:
        session['last_seen']=old
        session.permanent=True
    response=c.get('/',headers={'X-UNow-Background-Refresh':'1'})
    assert response.status_code==200
    assert 'Set-Cookie' not in response.headers
    assert c.get('/changes/workspace',headers={'X-UNow-Background-Refresh':'1'}).status_code==200
    with c.session_transaction() as session:
        assert session['last_seen']==old
    assert c.get('/').status_code==200
    with c.session_transaction() as session:
        assert session['last_seen']>old
        session['last_seen']=int(datetime.now(timezone.utc).timestamp())-1801
    assert c.get('/',headers={'X-UNow-Background-Refresh':'1'}).status_code==302
    with c.session_transaction() as session:
        assert 'user_id' not in session


def test_rollback_counts_and_handover_independence(started):
    ctx,c,p=started
    # A permitted approver becomes a second implementer through handover.
    assert write(c['ADMIN'],'POST',p+'/assign',dict(expectedVersion=7,
        assigneeId=str(ctx[1]['SPARE']),handoverReason='Handover')).status_code==200
    assert action(c['SPARE'],p,8,'START_ROLLBACK',reason='Failed validation').status_code==200
    data=metrics(c['VIEWER'])
    assert data['counts']['rollback_attempted']==1 and data['rollback_rate'] is None
    assert action(c['SPARE'],p,9,'FINISH_ROLLBACK',rollbackResult='SUCCESSFUL',reason='Restored').status_code==200
    assert finish(c['SPARE'],p,10,'ROLLED_BACK',followUpDetails='No further work',lessonsLearned='Test first').status_code==200
    data=metrics(c['VIEWER'])
    assert data['counts']['rolled_back']==1 and data['counts']['rollback_successful']==1
    assert data['counts']['rollback_failed']==0 and data['rollback_rate'] is None
    assert action(c['SPARE'],p,11,'SUBMIT_REVIEW').status_code==200
    assert not get(c['SPARE'],'/api/v1/changes/my-reviews')
    assert len(get(c['TECH'],'/api/v1/changes/my-reviews'))==1
    assert action(c['TECH'],p,12,'REQUEST_CLARIFICATION',reason='Explain rollback').status_code==200
    assert len(get(c['AGENT'],'/api/v1/changes/my-clarifications')['pending'])==1
    pending=get(c['SPARE'],'/api/v1/changes/my-clarifications')['pending']
    assert len(pending)==1
    q=pending[0]['clarificationId']
    assert action(c['SPARE'],p,13,'RESPOND_CLARIFICATION',clarificationId=q,reason='Details provided').status_code==200
    assert action(c['TECH'],p,14,'RESOLVE_CLARIFICATION',clarificationId=q,reason='Confirmed').status_code==200
    assert close(c['TECH'],p,15).status_code==200
    data=metrics(c['VIEWER'])
    assert data['success_rate']==0 and data['rollback_rate']==100
    assert_drilldowns(c['VIEWER'])
