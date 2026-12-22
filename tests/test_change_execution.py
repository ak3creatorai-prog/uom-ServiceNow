from datetime import datetime,timezone,timedelta
from uuid import UUID
import pytest
from app.extensions import db
from app.models import AppUser, Ticket, TicketCategory, ChangeExecution, ChangeDetail, ChangeScheduleRevision
from app.services import change_service as svc
from app.services.permission_service import set_permissions
from app.services.change_approval_service import TECH
from test_change_foundation import foundation
from test_change_drafts import draft
from test_change_approvals import approvals,act
from test_change_scheduling import scheduled,approve,new_approved,window,schedule
from test_change_configuration import write

def action(c,p,v,name,**fields):
    return write(c,'POST',p+'/actions',dict(expectedVersion=v,action=name,**fields))
def get(c,p): return c.get(p).json['data']
def finish(c,p,v,outcome='SUCCESSFUL',**fields):
    data=dict(outcome=outcome,completionSummary='Done',validationSummary='Tests pass',actualDowntimeMinutes=0,
        serviceDisruption=False,planDeviated=False,followUpRequired=False)
    data.update(fields)
    return action(c,p,v,'COMPLETE_IMPLEMENTATION',**data)
def close(c,p,v): return action(c,p,v,'CLOSE_CHANGE',reviewSummary='Reviewed',reviewFindings='Validated')
def link(c,p,v,number,rel='RELATED_TO'):
    return write(c,'POST',p+'/links',dict(expectedVersion=v,relatedTicketNumber=number,relationship=rel))

@pytest.fixture
def started(approvals):
    ctx,c,p=approvals
    approve(c,p)
    r=action(c['AGENT'],p,6,'START_IMPLEMENTATION')
    assert r.status_code==200,r.json
    return ctx,c,p

def test_full_success_and_immutable_baseline(started):
    ctx,c,p=started
    e=get(c['AGENT'],p)['execution']['record']
    assert e['actualStartAt'] and e['baseline']['status']=='APPROVED' and e['scheduleRevisionId'] is None
    assert action(c['AGENT'],p,7,'START_IMPLEMENTATION').status_code==403
    assert write(c['ADMIN'],'PATCH',p,dict(expectedVersion=7,title='Changed')).status_code==409
    assert act(c['ADMIN'],p,7,'CANCEL').status_code==409
    assert act(c['TECH'],p,7,'REVOKE_APPROVAL').status_code==409
    assert finish(c['ADMIN'],p,7).status_code==403
    assert finish(c['AGENT'],p,7,actualDowntimeMinutes=-1).status_code==422
    assert finish(c['AGENT'],p,7,actualDowntimeMinutes=5).status_code==422
    assert finish(c['AGENT'],p,7,planDeviated=True).status_code==422
    assert finish(c['AGENT'],p,7,actualDowntimeMinutes=5,downtimeExplanation='Existing outage').status_code==200
    assert get(c['VIEWER'],p)['status']=='REVIEW'
    assert close(c['AGENT'],p,8).status_code==403
    assert close(c['TECH'],p,8).status_code==200
    result=get(c['VIEWER'],p)
    assert result['status']=='CLOSED'
    assert result['execution']['record']['actualEndAt']
    assert result['execution']['record']['reviewSummary']=='Reviewed'
    assert result['execution']['record']['completionTeamId']==str(ctx[2])
    assert c['VIEWER'].get(p.replace('/api/v1','')).status_code==200
    assert write(c['ADMIN'],'POST',p+'/comments',dict(expectedVersion=9,commentText='No')).status_code==409

def test_scheduled_early_start_and_emergency_proposal(scheduled):
    ctx,c,p,dates=scheduled
    assert action(c['ADMIN'],p,7,'START_IMPLEMENTATION',reason='Early').status_code==403
    assert action(c['AGENT'],p,7,'START_IMPLEMENTATION').status_code==422
    r=action(c['AGENT'],p,7,'START_IMPLEMENTATION',reason='Approved early start')
    assert r.status_code==200,r.json
    e=get(c['AGENT'],p)['execution']['record']
    assert e['startVarianceMinutes']<0 and e['scheduleRevisionId']
    assert schedule(c['AGENT'],p,8,'RESCHEDULE',window(8),reason='No').status_code==409

def test_emergency_confirms_proposal_and_dependencies(approvals,draft):
    ctx,c,p=approvals
    dates=window()
    assert write(c['AGENT'],'PATCH',p+'/assessment',dict(expectedVersion=3,**dates)).status_code==200
    p2=new_approved(ctx,c,draft)
    second=get(c['AGENT'],p2)['ticketNumber']
    first=get(c['AGENT'],p)['ticketNumber']
    assert link(c['AGENT'],p,4,second,'DEPENDS_ON').status_code==200
    assert link(c['AGENT'],p2,6,first,'DEPENDS_ON').status_code==422
    approve(c,p,5)
    r=action(c['AGENT'],p,8,'START_IMPLEMENTATION',reason='Early')
    assert r.status_code==409,r.json
    assert 'Prerequisite' in r.json['data']['conflicts'][0]['reasons'][0]
    r=action(c['AGENT'],p,8,'START_IMPLEMENTATION',reason='Early',conflictToken=r.json['data']['conflictToken'])
    assert r.status_code==200,r.json
    data=get(c['AGENT'],p)
    assert data['scheduleStatus']=='CONFIRMED' and data['scheduleHistory'][1]['status']=='SUPERSEDED'
    assert len(data['scheduleAcknowledgements'])==1

def test_rollback_handover_and_admin_recovery(started):
    ctx,c,p=started
    payload=dict(expectedVersion=7,assigneeId=str(ctx[1]['SPARE']))
    assert write(c['ADMIN'],'POST',p+'/assign',payload).status_code==422
    assert write(c['ADMIN'],'POST',p+'/assign',dict(payload,handoverReason='Handover')).status_code==200
    assert action(c['AGENT'],p,8,'START_ROLLBACK',reason='Failed').status_code==403
    assert action(c['SPARE'],p,8,'START_ROLLBACK',reason='Failed').status_code==200
    assert finish(c['SPARE'],p,9,'ROLLED_BACK').status_code==403
    assert action(c['SPARE'],p,9,'FINISH_ROLLBACK',rollbackResult='SUCCESSFUL',reason='Restored').status_code==200
    assert action(c['SPARE'],p,10,'START_ROLLBACK',reason='Again').status_code==403
    assert finish(c['SPARE'],p,10,'ROLLED_BACK').status_code==422
    assert finish(c['SPARE'],p,10,'ROLLED_BACK',followUpDetails='No further work',lessonsLearned='Test first').status_code==200
    data=get(c['ADMIN'],p)
    assert data['status']=='ROLLED_BACK' and len(data['execution']['implementers'])==2
    assert write(c['ADMIN'],'POST',p+'/assign',dict(expectedVersion=11,assigneeId=str(ctx[1]['AGENT']),handoverReason='No')).status_code==409
    assert action(c['ADMIN'],p,11,'RECOVER_REVIEW',reason='No').status_code==403
    person=db.session.get(AppUser,ctx[1]['SPARE']); person.is_active=False; person.activation_status='INACTIVE'; db.session.commit()
    assert action(c['ADMIN'],p,11,'RECOVER_REVIEW',reason='Implementer unavailable').status_code==200
    assert close(c['TECH'],p,12).status_code==200

def test_failed_rollback_and_clarification_with_restricted_link(started):
    ctx,c,p=started
    assert action(c['AGENT'],p,7,'START_ROLLBACK',reason='Failed').status_code==200
    assert action(c['AGENT'],p,8,'FINISH_ROLLBACK',rollbackResult='FAILED',reason='Not restored').status_code==200
    assert finish(c['AGENT'],p,9,'FAILED',serviceDisruption=True,followUpRequired=True,followUpDetails='Repair',lessonsLearned='More tests').status_code==200
    assert close(c['TECH'],p,10).status_code==422
    assert action(c['TECH'],p,10,'REQUEST_CLARIFICATION',reason='Link Incident').status_code==200
    q=get(c['AGENT'],p)['execution']['clarifications'][0]['id']
    cat=TicketCategory(name='Incident',ticket_type='INCIDENT')
    db.session.add(cat);db.session.flush()
    inc=Ticket(ticket_number='INC-000001',ticket_type='INCIDENT',title='Sensitive title',description='Sensitive detail',status='NEW',
        priority_code='P3',category_id=cat.id,owning_team_id=ctx[2],created_by=ctx[1]['AGENT'])
    db.session.add(inc);db.session.commit()
    assert link(c['TECH'],p,11,'INC-000001').status_code==403
    assert link(c['AGENT'],p,11,'INC-000001').status_code==200
    restricted=get(c['VIEWER'],p)['execution']['links'][0]
    assert restricted['restricted'] and restricted['title'] is None and restricted['ticketId'] is None
    assert action(c['AGENT'],p,12,'RESPOND_CLARIFICATION',clarificationId=q,reason='Linked Incident').status_code==200
    assert close(c['BUS'],p,13).status_code==422
    assert action(c['BUS'],p,13,'RESOLVE_CLARIFICATION',clarificationId=q,reason='Confirmed').status_code==200
    assert close(c['BUS'],p,14).status_code==200
    assert c['ADMIN'].get(p.replace('/api/v1','')).status_code==200

def test_signed_attachments_and_evidence(started,monkeypatch):
    from app import change_attachments as a
    ctx,c,p=started
    monkeypatch.setattr(a,'sign_upload',lambda path:'https://storage.example.test/upload')
    monkeypatch.setattr(a,'fetch_uploaded',lambda path:b'hello')
    monkeypatch.setattr(a,'sign_download',lambda path,name:'https://storage.example.test/download')
    payload=dict(expectedVersion=7,filename='test.txt',sizeBytes=5)
    assert write(c['VIEWER'],'POST',p+'/attachments/begin',payload).status_code==403
    r=write(c['AGENT'],'POST',p+'/attachments/begin',payload)
    assert r.status_code==200,r.json
    receipt=r.json['data']['receipt']
    assert write(c['ADMIN'],'POST',p+'/attachments/finalize',dict(expectedVersion=7,receipt=receipt)).status_code==409
    assert write(c['AGENT'],'POST',p+'/attachments/finalize',dict(expectedVersion=7,receipt='tampered')).status_code==422
    r=write(c['AGENT'],'POST',p+'/attachments/finalize',dict(expectedVersion=7,receipt=receipt))
    assert r.status_code==201,r.json
    aid=r.json['data']['id']
    assert c['VIEWER'].get(p.replace('/api/v1','')+'/attachments/'+aid+'/download').status_code==302
    assert finish(c['AGENT'],p,8).status_code==200
    assert write(c['AGENT'],'POST',p+'/attachments/begin',dict(payload,expectedVersion=9)).status_code==403
    assert action(c['TECH'],p,9,'REQUEST_CLARIFICATION',reason='Evidence please').status_code==200
    r=write(c['AGENT'],'POST',p+'/attachments/begin',dict(payload,expectedVersion=10))
    assert r.status_code==200,r.json
    r=write(c['AGENT'],'POST',p+'/attachments/finalize',dict(expectedVersion=10,receipt=r.json['data']['receipt']))
    assert r.status_code==201,r.json
    rows=get(c['ADMIN'],p)['attachments']['rows']
    assert {a['kind'] for a in rows}=={'ordinary','evidence'}
    assert c['ADMIN'].post(p.replace('/api/v1','')+'/attachments/'+r.json['data']['id']+'/remove',data={'expectedVersion':11,'csrf_token':'test-csrf'}).status_code==403
    assert c['AGENT'].get(p.replace('/api/v1','')).status_code==200

def test_start_conflict_unscheduled_running(started,draft):
    ctx,c,p=started
    p2=new_approved(ctx,c,draft)
    r=action(c['AGENT'],p2,6,'START_IMPLEMENTATION')
    assert r.status_code==409,r.json
    assert r.json['data']['conflicts'][0]['status']=='IN_PROGRESS'
    assert action(c['AGENT'],p2,6,'START_IMPLEMENTATION',conflictToken=r.json['data']['conflictToken']).status_code==200

def test_failed_form_retains_data(started):
    ctx,c,p=started
    r=c['AGENT'].post(p.replace('/api/v1','')+'/actions',data=dict(csrf_token='test-csrf',expectedVersion=7,action='COMPLETE_IMPLEMENTATION',
        completionSummary='Keep this text',validationSummary='Test',actualDowntimeMinutes=0,serviceDisruption='no',planDeviated='yes',
        followUpRequired='no',outcome='SUCCESSFUL'))
    assert r.status_code==422 and b'Keep this text' in r.data

def test_reviewer_independence_and_no_eligible_reviewer(started):
    ctx,c,p=started
    # Make the handover implementer a qualified approver, but not an original decision maker.
    payload=dict(expectedVersion=7,assigneeId=str(ctx[1]['SPARE']),handoverReason='Handover')
    assert write(c['ADMIN'],'POST',p+'/assign',payload).status_code==200
    assert finish(c['SPARE'],p,8).status_code==200
    assert close(c['SPARE'],p,9).status_code==403
    for role in ('TECH','BUS'):
        set_permissions(ctx[1][role],[],ctx[1]['ADMIN'])
    db.session.commit()
    assert not get(c['ADMIN'],p)['execution']['reviewerAvailable']
    assert close(c['ADMIN'],p,9).status_code==403
    set_permissions(ctx[1]['ADMIN'],[TECH],ctx[1]['ADMIN']);db.session.commit()
    assert close(c['ADMIN'],p,9).status_code==200

def test_attachment_limits_and_file_validation(started,monkeypatch):
    from app import change_attachments as a
    import io,zipfile
    ctx,c,p=started
    monkeypatch.setattr(a,'sign_upload',lambda path:'https://storage.example.test/upload')
    monkeypatch.setattr(a,'fetch_uploaded',lambda path:b'hello')
    for version in range(7,12):
        r=write(c['AGENT'],'POST',p+'/attachments/begin',dict(expectedVersion=version,filename='log.txt',sizeBytes=5))
        assert r.status_code==200,r.json
        r=write(c['AGENT'],'POST',p+'/attachments/finalize',dict(expectedVersion=version,receipt=r.json['data']['receipt']))
        assert r.status_code==201,r.json
    assert write(c['AGENT'],'POST',p+'/attachments/begin',dict(expectedVersion=12,filename='log.txt',sizeBytes=5)).status_code==422
    assert finish(c['AGENT'],p,12).status_code==200
    assert action(c['TECH'],p,13,'REQUEST_CLARIFICATION',reason='Need evidence').status_code==200
    assert write(c['AGENT'],'POST',p+'/attachments/begin',dict(expectedVersion=14,filename='log.txt',sizeBytes=5)).status_code==200
    with pytest.raises(svc.ChangeError): a.validate_file(b'hello','.pdf',5)
    with pytest.raises(svc.ChangeError): a.validate_file(b'hello','.txt',4)
    for ext,part in [('.docx','word/document.xml'),('.xlsx','xl/workbook.xml')]:
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            z.writestr('[Content_Types].xml','<Types/>')
            z.writestr(part,'<root/>')
        a.validate_file(buf.getvalue(),ext,len(buf.getvalue()))

def test_normal_with_confirmed_dates_and_late_start(approvals):
    ctx,c,p=approvals
    assert write(c['AGENT'],'PATCH',p,dict(expectedVersion=3,changeType='NORMAL')).status_code==200
    assert write(c['AGENT'],'PATCH',p+'/assessment',dict(expectedVersion=4,**window())).status_code==200
    approve(c,p,5)
    assert action(c['AGENT'],p,8,'START_IMPLEMENTATION').status_code==403
    assert schedule(c['AGENT'],p,8).status_code==200
    d=db.session.get(ChangeDetail,UUID(p.rsplit('/',1)[1]))
    revision=db.session.get(ChangeScheduleRevision,d.current_schedule_revision_id)
    revision.planned_start_at=datetime.now(timezone.utc)-timedelta(hours=2)
    revision.planned_end_at=datetime.now(timezone.utc)-timedelta(hours=1)
    db.session.commit()
    assert action(c['AGENT'],p,9,'START_IMPLEMENTATION').status_code==422
    assert action(c['AGENT'],p,9,'START_IMPLEMENTATION',reason='Late due to outage').status_code==200
    assert get(c['AGENT'],p)['execution']['record']['overdue']
