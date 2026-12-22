from uuid import uuid4
import pytest
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import select
from app.extensions import db
from app.models import (TicketNumberCounter, TicketCategory, ChangeEnvironment, ChangeService, ChangeActionRequest,
    TicketStatusHistory, TicketTeamHistory, TicketAssignmentHistory, TicketComment, TicketAuditLog, ChangeScheduleRevision)
from app.services.change_service import risk, uk_timestamp, ChangeError
from test_change_foundation import foundation
from test_change_configuration import signed_client, write

@compiles(JSONB,'sqlite')
def compile_jsonb(element, compiler, **kw):
    return 'JSON'

@pytest.fixture
def draft(foundation):
    _, users, team=foundation
    for m in (ChangeActionRequest,TicketStatusHistory,TicketTeamHistory,TicketAssignmentHistory,TicketComment,TicketAuditLog):
        m.__table__.create(db.engine)
    cat=TicketCategory(name='Change',ticket_type='CHANGE_REQUEST')
    env=ChangeEnvironment(name='Production',created_by=users['ADMIN'],updated_by=users['ADMIN'])
    service=ChangeService(name='Network',created_by=users['ADMIN'],updated_by=users['ADMIN'])
    db.session.add_all([cat,env,service,TicketNumberCounter(ticket_type='CHANGE_REQUEST',last_number=0)])
    db.session.commit()
    data=dict(title='Network upgrade',description='Test change',categoryId=str(cat.id),environmentId=str(env.id),owningTeamId=str(team))
    return foundation,data,str(service.id)

def create(ctx,data,key='test-key',role='AGENT'):
    c=signed_client(ctx,role)
    return c.post('/api/v1/changes',json=data,headers={'X-CSRF-Token':'test-csrf','Idempotency-Key':key})

@pytest.mark.parametrize('t,i,r',[(t,i,r) for t,row in zip(('LOW','MEDIUM','HIGH'),(('LOW','LOW','MEDIUM'),('LOW','MEDIUM','HIGH'),('MEDIUM','HIGH','CRITICAL'))) for i,r in zip(('LOW','MEDIUM','HIGH'),row)])
def test_risk(t,i,r):
    assert risk(t,i)==r

@pytest.mark.parametrize('value',['2027-03-28T01:30+00:00','2027-07-15T09:00+00:00','2027-10-31T01:30','2027-01-15T09:00:30+00:00'])
def test_invalid_uk(value):
    with pytest.raises(ChangeError): uk_timestamp(value)

def test_ambiguous_explicit_offsets():
    assert uk_timestamp('2027-10-31T01:30+00:00') != uk_timestamp('2027-10-31T01:30+01:00')

def test_full_draft(draft):
    ctx,data,sid=draft
    c=signed_client(ctx,'AGENT')
    a=signed_client(ctx,'ADMIN')
    v=signed_client(ctx,'VIEWER')
    resp=create(ctx,data)
    assert resp.status_code==201,resp.json
    record=resp.json['data']; path='/api/v1/changes/'+record['id']
    assert record['ticketNumber']=='CHG-000001' and record['status']=='NEW' and record['priority']=='MEDIUM'
    assert create(ctx,data).status_code==200
    assert create(ctx,dict(data,title='Different')).status_code==409
    assert create(ctx,data,'viewer-key','VIEWER').status_code==403
    assert v.get(path).status_code==200
    assert v.get('/changes/').status_code==200
    assert b'CHG-000001' not in v.get('/').data
    assert b'CHG-000001' in v.get('/?scope=all').data
    assert b'CHG-000001' not in v.get('/reports/').data
    assert c.get('/changes/new').status_code==200
    assert c.get('/changes/'+record['id']).status_code==200
    assert write(c,'PATCH',path+'/assessment',{'expectedVersion':1}).status_code==409
    assert write(v,'PATCH',path,{'expectedVersion':1,'title':'Blocked'}).status_code==403
    assert write(c,'POST',path+'/actions',{'expectedVersion':1,'action':'START_ASSESSMENT'}).status_code==200
    response=write(c,'PATCH',path+'/assessment',dict(expectedVersion=2,technicalRisk='HIGH',businessImpact='HIGH',expectedDowntimeMinutes=30,affectedServiceIds=[sid],plannedStartAt='2027-01-15T09:00+00:00',plannedEndAt='2027-01-15T10:00+00:00'))
    assert response.status_code==200,response.json
    assert response.json['data']['overallRisk']=='CRITICAL'
    assert c.get('/changes/'+record['id']).status_code==200
    assert any('mitigation' in e.lower() for e in c.get(path).json['data']['assessmentReadiness'])
    assert write(c,'PATCH',path+'/assessment',{'expectedVersion':3,'overallRisk':'LOW'}).status_code==400
    assert write(c,'PATCH',path+'/assessment',{'expectedVersion':3,'expectedDowntimeMinutes':61}).status_code==422
    assert write(c,'PATCH',path+'/assessment',{'expectedVersion':2,'expectedDowntimeMinutes':1}).status_code==409
    assert write(c,'PATCH',path+'/assessment',{'expectedVersion':3,'plannedEndAt':'2027-01-15T11:00+00:00'}).status_code==422
    assert write(c,'PATCH',path+'/assessment',{'expectedVersion':3,'plannedEndAt':'2027-01-15T11:00+00:00','scheduleReason':'More time'}).status_code==200
    rows=db.session.scalars(select(ChangeScheduleRevision).order_by(ChangeScheduleRevision.revision_number)).all()
    assert [r.schedule_status for r in rows]==['SUPERSEDED','PROPOSED']
    assert write(c,'POST',path+'/actions',{'expectedVersion':4,'action':'SUBMIT_APPROVAL'}).status_code==422
    assert write(c,'POST',path+'/actions',{'expectedVersion':4,'action':'CANCEL','reason':'No longer needed'}).status_code==403
    assert write(c,'POST',path+'/comments',{'expectedVersion':4,'commentText':'New comment'}).status_code==200
    assert write(a,'POST',path+'/actions',{'expectedVersion':5,'action':'CANCEL','reason':'No longer needed'}).status_code==200
    assert write(a,'PATCH',path,{'expectedVersion':6,'title':'Blocked'}).status_code==409
    assert c.get(path+'/activity').json['data']['comments'][0]['text'].startswith('[System activity]')
    assert v.get('/api/v1/changes').json['data']['total']==1
    assert v.get('/api/v1/changes?scope=my').json['data']['total']==0

def test_assessment_readiness(draft):
    ctx,data,sid=draft; c=signed_client(ctx,'AGENT')
    data.update(changeType='EMERGENCY',assigneeId=str(ctx[1]['AGENT']))
    record=create(ctx,data).json['data']; path='/api/v1/changes/'+record['id']
    assert write(c,'POST',path+'/actions',{'expectedVersion':1,'action':'START_ASSESSMENT'}).status_code==200
    assessment=dict(expectedVersion=2,businessJustification='Need',technicalRisk='LOW',businessImpact='LOW',implementationComplexity='LOW',implementationPlan='Plan',testPlan='Test',rollbackPlan='Rollback',rollbackCriteria='Criteria',expectedDowntimeMinutes=0,affectedServiceIds=[sid])
    r=write(c,'PATCH',path+'/assessment',assessment)
    assert r.status_code==200,r.json
    assert c.get(path).json['data']['assessmentReadiness']==[]

def test_invalid_creation(draft):
    ctx,data,_=draft
    assert create(ctx,dict(data,environmentId=str(uuid4()))).status_code==422
    assert create(ctx,dict(data,priority='P1')).status_code==422
    assert create(ctx,dict(data,assigneeId=str(ctx[1]['VIEWER']))).status_code==422
    assert create(ctx,dict(data,title='x'*251)).status_code==422
    assert create(ctx,dict(data,status='APPROVED')).status_code==400

def test_permissions_and_retired_catalogue(draft):
    from app.models import AppUser, Team, TicketAssignmentHistory, TicketTeamHistory
    ctx,data,_=draft
    c=signed_client(ctx,'AGENT'); a=signed_client(ctx,'ADMIN')
    row=create(ctx,data).json['data']; path='/api/v1/changes/'+row['id']
    other=AppUser(username='other',email='other@example.test',display_name='Other Agent',role='AGENT',auth_user_id=uuid4())
    team=Team(name='Other team')
    db.session.add_all([other,team]); db.session.commit()
    ctx[1]['OTHER']=other.id
    o=signed_client(ctx,'OTHER')
    assert o.get(path).status_code==200
    assert write(o,'PATCH',path,{'expectedVersion':1,'title':'Forbidden'}).status_code==403
    assert write(o,'POST',path+'/actions',{'expectedVersion':1,'action':'START_ASSESSMENT'}).status_code==403
    assert write(o,'POST',path+'/assign',{'expectedVersion':1,'assigneeId':str(other.id)}).status_code==200
    assert write(o,'PATCH',path,{'expectedVersion':2,'title':'Allowed now'}).status_code==200
    assert write(o,'POST',path+'/transfer-team',{'expectedVersion':3,'owningTeamId':str(team.id)}).status_code==403
    assert write(a,'POST',path+'/transfer-team',{'expectedVersion':3,'owningTeamId':str(team.id)}).status_code==200
    assert db.session.scalar(select(TicketAssignmentHistory.new_assignee_id).where(TicketAssignmentHistory.ticket_id==__import__('uuid').UUID(row['id'])))==other.id
    assert len(db.session.scalars(select(TicketTeamHistory)).all())==2
    assert write(a,'PATCH','/api/v1/admin/change-environments/'+data['environmentId'],{'isActive':False}).status_code==200
    assert write(o,'PATCH',path,{'expectedVersion':4,'title':'Retained environment'}).status_code==200
    assert create(ctx,data,'retired').status_code==422

def test_html_form_and_csrf(draft):
    ctx,data,_=draft
    c=signed_client(ctx,'AGENT')
    assert c.post('/changes/new',data=data).status_code==400
    data.update(priority='MEDIUM',changeType='NORMAL',subcategoryId='',assigneeId='',csrf_token='test-csrf',creationKey='html-key')
    r=c.post('/changes/new',data=data)
    assert r.status_code==302 and '/changes/' in r.location
    assert b'CHG-000001' in c.get(r.location).data
    assert c.post(r.location+'/actions',data=dict(expectedVersion=1,action='START_ASSESSMENT',csrf_token='test-csrf')).status_code==302
    assert b'Save assessment draft' in c.get(r.location).data
    assert c.post(r.location+'/assessment',data=dict(expectedVersion=2,technicalRisk='MEDIUM',businessImpact='HIGH',expectedDowntimeMinutes='0',csrf_token='test-csrf')).status_code==302
    assert b'Risk: High' in c.get(r.location).data

@pytest.mark.parametrize('local,offset,expected',[
    ('2027-01-15T09:30','','2027-01-15T09:30+00:00'),
    ('2027-07-15T09:30','','2027-07-15T09:30+01:00'),
    ('2027-10-31T01:30','+00:00','2027-10-31T01:30+00:00'),
    ('2027-10-31T01:30','+01:00','2027-10-31T01:30+01:00'),
    ('','',None),
])
def test_picker_resolves_uk_offset(local,offset,expected):
    from app.changes import picker_timestamp,picker_defaults
    assert picker_timestamp(local,offset,'Planned start')==expected
    if expected:
        assert picker_defaults(expected)==(local,offset)

@pytest.mark.parametrize('local,offset',[
    ('2027-03-28T01:30',''),('2027-10-31T01:30',''),
    ('2027-07-15T09:30','+00:00'),('2027-01-15T09:30','+01:00'),
    ('2027-02-30T09:30',''),('2027-01-15T09:30:15',''),
])
def test_picker_rejects_invalid_or_ambiguous_time(local,offset):
    from app.changes import picker_timestamp
    with pytest.raises(ChangeError):
        picker_timestamp(local,offset,'Planned start')

def test_assessment_picker_and_failed_form_preserve_all_values(draft):
    ctx,data,sid=draft
    c=signed_client(ctx,'AGENT')
    record=create(ctx,data).json['data']
    page='/changes/'+record['id']; api='/api/v1'+page
    assert write(c,'POST',api+'/actions',{'expectedVersion':1,'action':'START_ASSESSMENT'}).status_code==200
    html=c.get(page).get_data(as_text=True)
    assert 'type="datetime-local"' in html and 'name="plannedStartAtLocal"' in html
    form=dict(expectedVersion=2,csrf_token='test-csrf',technicalRisk='HIGH',businessImpact='HIGH',
              implementationComplexity='MEDIUM',expectedDowntimeMinutes='90',affectedServiceIds=sid,
              businessJustification='Retain justification',implementationPlan='Retain implementation',
              testPlan='Retain tests',rollbackPlan='Retain rollback',rollbackCriteria='Retain criteria',
              riskMitigationPlan='Retain mitigation',communicationPlan='Retain communication',
              assessmentNotes='<script>Retain notes</script>',scheduleReason='Retain revision reason',
              plannedStartAtLocal='2027-07-15T09:00',plannedEndAtLocal='2027-07-15T10:00',
              plannedStartAtOffset='',plannedEndAtOffset='')
    r=c.post(page+'/assessment',data=form)
    html=r.get_data(as_text=True)
    assert r.status_code==422
    assert 'Your entered assessment values are retained' in html
    for text in ('Retain justification','Retain implementation','Retain tests','Retain rollback',
                 'Retain criteria','Retain mitigation','Retain communication','Retain revision reason',
                 '&lt;script&gt;Retain notes&lt;/script&gt;','2027-07-15T09:00','2027-07-15T10:00','Critical'):
        assert text in html
    assert 'value="90"' in html
    assert f'value="{sid}" checked' in html
    saved=c.get(api).json['data']
    assert saved['version']==2 and saved['overallRisk'] is None and saved['plannedStartAt'] is None
    form['expectedDowntimeMinutes']='30'
    assert c.post(page+'/assessment',data=form).status_code==302
    saved=c.get(api).json['data']
    assert saved['version']==3 and saved['overallRisk']=='CRITICAL'
    assert saved['plannedStartAt']=='2027-07-15T09:00+01:00'
    assert saved['plannedEndAt']=='2027-07-15T10:00+01:00'
    assert 'value="2027-07-15T09:00"' in c.get(page).get_data(as_text=True)
    # Stale requests retain the entered text without updating the ticket version.
    form['assessmentNotes']='Stale unsaved notes'
    r=c.post(page+'/assessment',data=form)
    assert r.status_code==409
    assert b'Stale unsaved notes' in r.data
    assert b'Saving this stale form is disabled' in r.data
    assert c.get(api).json['data']['version']==3

def test_failed_picker_preserves_selected_dates(draft):
    ctx,data,_=draft
    c=signed_client(ctx,'AGENT')
    record=create(ctx,data).json['data']
    page='/changes/'+record['id']; api='/api/v1'+page
    assert write(c,'POST',api+'/actions',{'expectedVersion':1,'action':'START_ASSESSMENT'}).status_code==200
    r=c.post(page+'/assessment',data=dict(expectedVersion=2,csrf_token='test-csrf',
        plannedStartAtLocal='2027-10-31T01:30',plannedEndAtLocal='2027-10-31T03:00',
        plannedStartAtOffset='',plannedEndAtOffset='',assessmentNotes='Continue editing'))
    assert r.status_code==422
    assert b'occurs twice' in r.data and b'Continue editing' in r.data
    assert b'value="2027-10-31T01:30"' in r.data and b'value="2027-10-31T03:00"' in r.data
