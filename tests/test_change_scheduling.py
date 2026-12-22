from datetime import datetime,timedelta,timezone
from uuid import UUID
from sqlalchemy import select
from app.extensions import db
from app.models import ChangeDetail,ChangeScheduleRevision,ChangeScheduleAcknowledgement
from app.services import change_service as svc
from test_change_foundation import foundation
from test_change_drafts import draft,create
from test_change_approvals import approvals,act
from test_change_configuration import write
import pytest

def window(days=5,hours=2):
    start=(datetime.now(timezone.utc)+timedelta(days=days)).replace(second=0,microsecond=0)
    return dict(plannedStartAt=svc.iso(start),plannedEndAt=svc.iso(start+timedelta(hours=hours)))

def schedule(c,p,version,action='CONFIRM_SCHEDULE',dates=None,**extra):
    return write(c,'POST',p+'/actions',dict(expectedVersion=version,action=action,**(dates or {}),**extra))

def approve(c,p,v=3):
    assert act(c['AGENT'],p,v,'SUBMIT_APPROVAL').status_code==200
    assert act(c['TECH'],p,v+1,'APPROVE').status_code==200
    assert act(c['BUS'],p,v+2,'APPROVE').status_code==200

@pytest.fixture
def scheduled(approvals):
    ctx,c,p=approvals
    approve(c,p)
    dates=window()
    r=schedule(c['AGENT'],p,6,dates=dates)
    assert r.status_code==200,r.json
    return ctx,c,p,dates

def new_approved(ctx,c,draft,key='second'):
    _,data,sid=draft
    record=create(ctx,dict(data,changeType='EMERGENCY',assigneeId=str(ctx[1]['AGENT'])),key).json['data']
    p='/api/v1/changes/'+record['id']
    assert act(c['AGENT'],p,1,'START_ASSESSMENT').status_code==200
    assert write(c['AGENT'],'PATCH',p+'/assessment',dict(expectedVersion=2,businessJustification='Need',technicalRisk='LOW',businessImpact='LOW',implementationComplexity='LOW',implementationPlan='Plan',testPlan='Test',rollbackPlan='Rollback',rollbackCriteria='Criteria',expectedDowntimeMinutes=0,affectedServiceIds=[sid])).status_code==200
    approve(c,p)
    return p

def test_confirmation_and_rescheduling(approvals):
    ctx,c,p=approvals
    approve(c,p)
    dates=window()
    assert schedule(c['VIEWER'],p,6,dates=dates).status_code==403
    assert schedule(c['BUS'],p,6,dates=dates).status_code==403
    assert schedule(c['AGENT'],p,6,dates=window(-2)).status_code==422
    assert schedule(c['AGENT'],p,6,dates=dates).status_code==200
    assert c['AGENT'].get(p).json['data']['status']=='SCHEDULED'
    assert schedule(c['AGENT'],p,7,'RESCHEDULE',window(6)).status_code==422
    assert schedule(c['AGENT'],p,7,'RESCHEDULE',window(6),reason='Replan').status_code==200
    data=c['AGENT'].get(p).json['data']
    assert data['scheduleHistory'][0]['status']=='CONFIRMED'
    assert data['scheduleHistory'][1]['status']=='SUPERSEDED'
    assert data['approval']['history'][0]['state']=='APPROVED'
    assert write(c['AGENT'],'PATCH',p+'/assessment',dict(expectedVersion=8,plannedStartAt=dates['plannedStartAt'],plannedEndAt=dates['plannedEndAt'],scheduleReason='Cannot bypass')).status_code==409
    assert c['AGENT'].get(p.replace('/api/v1','')).status_code==200

def test_conflict_acknowledgement_adjacent_and_scheduled_edit(scheduled,draft):
    ctx,c,p,dates=scheduled
    p2=new_approved(ctx,c,draft)
    res=schedule(c['AGENT'],p2,6,dates=dates)
    assert res.status_code==409,res.json
    details=res.json['data']
    assert len(details['conflicts'])==1
    reasons=details['conflicts'][0]['reasons']
    assert {'Same owning team','Same assignee','Same affected service and environment'}==set(reasons)
    assert schedule(c['AGENT'],p2,6,dates=dates,conflictToken='bad').status_code==409
    assert schedule(c['AGENT'],p2,6,dates=dates,conflictToken=details['conflictToken']).status_code==200
    assert len(c['AGENT'].get(p2).json['data']['scheduleAcknowledgements'])==1
    # A later edit requires a fresh acknowledgement.
    edit=dict(expectedVersion=7,title='Revised title')
    r=write(c['AGENT'],'PATCH',p2,edit)
    assert r.status_code==409
    assert write(c['AGENT'],'PATCH',p2,dict(edit,conflictToken=r.json['data']['conflictToken'])).status_code==200
    # An adjacent window is not a conflict.
    p3=new_approved(ctx,c,draft,'third')
    start=svc.uk_timestamp(dates['plannedEndAt'])
    adjacent=dict(plannedStartAt=svc.iso(start),plannedEndAt=svc.iso(start+timedelta(hours=1)))
    assert schedule(c['AGENT'],p3,6,dates=adjacent).status_code==200

def test_hold_reserve_resume_expired_and_revocation(scheduled,draft):
    ctx,c,p,dates=scheduled
    assert act(c['AGENT'],p,7,'HOLD','Waiting').status_code==200
    data=c['AGENT'].get(p).json['data']
    assert data['holdPreviousStatus']=='SCHEDULED' and data['scheduleStatus']=='CONFIRMED'
    other=new_approved(ctx,c,draft)
    r=schedule(c['AGENT'],other,6,dates=dates)
    assert r.status_code==409 and r.json['data']['conflicts'][0]['status']=='ON_HOLD'
    assert schedule(c['AGENT'],other,6,dates=dates,conflictToken=r.json['data']['conflictToken']).status_code==200
    r=act(c['AGENT'],p,8,'RESUME')
    assert r.status_code==409
    assert write(c['AGENT'],'POST',p+'/actions',dict(expectedVersion=8,action='RESUME',reason='Reason',conflictToken=r.json['data']['conflictToken'])).status_code==200
    assert act(c['AGENT'],p,9,'HOLD','Waiting again').status_code==200
    d=db.session.get(ChangeDetail,UUID(p.rsplit('/',1)[1]))
    rev=db.session.get(ChangeScheduleRevision,d.current_schedule_revision_id)
    rev.planned_start_at=datetime.now(timezone.utc)-timedelta(days=2)
    rev.planned_end_at=datetime.now(timezone.utc)-timedelta(days=1)
    db.session.commit()
    assert act(c['AGENT'],p,10,'RESUME').status_code==422
    assert schedule(c['AGENT'],p,10,'RESCHEDULE',window(12),reason='New dates').status_code==200
    assert c['AGENT'].get(p).json['data']['status']=='ON_HOLD'
    assert act(c['TECH'],p,11,'REVOKE_APPROVAL','New concern').status_code==200
    data=c['AGENT'].get(p).json['data']
    assert data['status']=='ASSESSMENT' and data['holdPreviousStatus'] is None and data['scheduleStatus']=='PROPOSED'
    assert data['scheduleHistory'][1]['status']=='RELEASED'

def test_hold_assessment_and_approved(approvals):
    ctx,c,p=approvals
    assert act(c['AGENT'],p,3,'HOLD','Awaiting data').status_code==200
    assert act(c['AGENT'],p,4,'RESUME').status_code==200
    assert c['AGENT'].get(p).json['data']['status']=='ASSESSMENT'
    approve(c,p,5)
    assert act(c['AGENT'],p,8,'HOLD','Awaiting schedule').status_code==200
    assert act(c['AGENT'],p,9,'RESUME').status_code==200
    assert c['AGENT'].get(p).json['data']['status']=='APPROVED'

def test_calendar_and_type_invalidation(scheduled):
    ctx,c,p,dates=scheduled
    anchor=dates['plannedStartAt'][:10]
    for view in ('week','month','list'):
        url=f'/api/v1/changes/calendar?view={view}&date={anchor}'
        result=c['VIEWER'].get(url)
        assert result.status_code==200
        assert result.json['data']['rows'][0]['kind']=='Active'
        assert c['VIEWER'].get(url.replace('/api/v1','')).status_code==200
    assert write(c['AGENT'],'PATCH',p,dict(expectedVersion=7,changeType='NORMAL')).status_code==200
    data=c['AGENT'].get(p).json['data']
    assert data['status']=='ASSESSMENT' and data['scheduleStatus']=='PROPOSED'
    assert data['approval']['history'][0]['state']=='INVALIDATED'
    assert act(c['ADMIN'],p,8,'CANCEL','Cancelled').status_code==200
    result=c['VIEWER'].get('/api/v1/changes/calendar?view=month&date='+anchor)
    assert result.json['data']['rows'][0]['kind']=='Historical'

def test_html_conflict_review_preserves_form(scheduled,draft):
    ctx,c,p,dates=scheduled
    other=new_approved(ctx,c,draft)
    url=other.replace('/api/v1','')+'/actions'
    start,end=dates['plannedStartAt'],dates['plannedEndAt']
    form=dict(expectedVersion=6,csrf_token='test-csrf',action='CONFIRM_SCHEDULE',reason='',
              plannedStartAtLocal=start[:16],plannedStartAtOffset='',plannedEndAtLocal=end[:16],plannedEndAtOffset='')
    r=c['AGENT'].post(url,data=form)
    assert r.status_code==409 and b'Review scheduling conflicts' in r.data
    import re
    token=re.search(rb'name="conflictToken" value="([0-9a-f]+)"',r.data).group(1).decode()
    assert c['AGENT'].get(other).json['data']['version']==6
    form['conflictToken']=token
    assert c['AGENT'].post(url,data=form).status_code==302
    assert c['AGENT'].get(other).json['data']['status']=='SCHEDULED'

def test_calendar_exports_and_viewer_restriction(scheduled):
    from openpyxl import load_workbook
    from io import BytesIO
    ctx,c,p,dates=scheduled
    date=dates['plannedStartAt'][:10]
    url='/changes/calendar/export/'
    r=c['ADMIN'].get(url+'csv?view=month&date='+date)
    assert r.status_code==200 and b'CHG-000001' in r.data
    r=c['AGENT'].get(url+'xlsx?view=month&date='+date)
    assert r.status_code==200
    ws=load_workbook(BytesIO(r.data)).active
    assert ws['A2'].value=='CHG-000001'
    assert c['VIEWER'].get(url+'csv?view=month&date='+date).status_code==403

def test_reassignment_and_conflict_token_refresh(scheduled,draft):
    ctx,c,p,dates=scheduled
    p2=new_approved(ctx,c,draft)
    r=schedule(c['AGENT'],p2,6,dates=dates)
    assert r.status_code==409
    old=r.json['data']['conflictToken']
    assert act(c['AGENT'],p,7,'HOLD','Wait').status_code==200
    r=schedule(c['AGENT'],p2,6,dates=dates,conflictToken=old)
    assert r.status_code==409 and r.json['data']['conflictToken']!=old
    assert schedule(c['AGENT'],p2,6,dates=dates,conflictToken=r.json['data']['conflictToken']).status_code==200
    assert write(c['ADMIN'],'POST',p2+'/assign',dict(expectedVersion=7,assigneeId=str(ctx[1]['TECH']))).status_code==422
    payload=dict(expectedVersion=7,assigneeId=str(ctx[1]['SPARE']))
    r=write(c['ADMIN'],'POST',p2+'/assign',payload)
    assert r.status_code==409
    assert write(c['ADMIN'],'POST',p2+'/assign',dict(payload,conflictToken=r.json['data']['conflictToken'])).status_code==200
