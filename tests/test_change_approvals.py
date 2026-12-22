from uuid import uuid4
import pytest
from app.extensions import db
from app.models import AppUser, ChangeApprovalCycle, ChangeApprovalDecision
from app.services.permission_service import set_permissions
from app.services.change_approval_service import TECH,BUS
from test_change_drafts import draft, create
from test_change_foundation import foundation
from test_change_configuration import signed_client,write

@pytest.fixture
def approvals(draft):
    ctx,data,sid=draft
    for role,codes in [('TECH',[TECH,BUS]),('BUS',[BUS]),('SPARE',[TECH])]:
        u=AppUser(username=role.lower(),email=role.lower()+'@test.invalid',display_name=role,role='AGENT',auth_user_id=uuid4())
        db.session.add(u); db.session.flush()
        ctx[1][role]=u.id
        set_permissions(u.id,codes,ctx[1]['ADMIN'])
    db.session.commit()
    clients={r:signed_client(ctx,r) for r in ('AGENT','ADMIN','TECH','BUS','SPARE','VIEWER')}
    data.update(changeType='EMERGENCY',assigneeId=str(ctx[1]['AGENT']))
    record=create(ctx,data).json['data']
    path='/api/v1/changes/'+record['id']
    c=clients['AGENT']
    assert write(c,'POST',path+'/actions',dict(expectedVersion=1,action='START_ASSESSMENT')).status_code==200
    assert write(c,'PATCH',path+'/assessment',dict(expectedVersion=2,businessJustification='Need',technicalRisk='LOW',businessImpact='LOW',implementationComplexity='LOW',implementationPlan='Plan',testPlan='Test',rollbackPlan='Rollback',rollbackCriteria='Criteria',expectedDowntimeMinutes=0,affectedServiceIds=[sid])).status_code==200
    return ctx,clients,path

def act(client,path,version,action,reason='Reason'):
    return write(client,'POST',path+'/actions',dict(expectedVersion=version,action=action,reason=reason))

def test_sequential_approval_and_retained_edits(approvals):
    ctx,c,p=approvals
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code==200
    assert c['AGENT'].get(p).json['data']['status']=='PENDING_APPROVAL'
    assert c['TECH'].get('/api/v1/changes/my-approvals').json['data'][0]['stage']=='TECHNICAL'
    assert c['TECH'].get('/changes/my-approvals').status_code==200
    assert c['BUS'].get('/api/v1/changes/my-approvals').json['data']==[]
    assert act(c['BUS'],p,4,'APPROVE').status_code==403
    assert act(c['ADMIN'],p,4,'APPROVE').status_code==403
    assert act(c['TECH'],p,4,'APPROVE','').status_code==422
    assert write(c['AGENT'],'PATCH',p,dict(expectedVersion=4,title='Locked')).status_code==409
    assert act(c['TECH'],p,4,'APPROVE').status_code==200
    assert act(c['TECH'],p,5,'APPROVE').status_code==403
    assert act(c['BUS'],p,4,'APPROVE').status_code==409
    assert c['BUS'].get('/api/v1/changes/my-approvals').json['data'][0]['stage']=='BUSINESS'
    assert write(c['ADMIN'],'POST',p+'/assign',dict(expectedVersion=5,assigneeId=str(ctx[1]['TECH']))).status_code==422
    assert act(c['BUS'],p,5,'APPROVE').status_code==200
    assert c['AGENT'].get(p).json['data']['status']=='APPROVED'
    assert write(c['AGENT'],'PATCH',p,dict(expectedVersion=6,title='Edited after approval')).status_code==200
    history=c['ADMIN'].get(p+'/approvals').json['data']['history']
    assert history[0]['state']=='APPROVED'
    assert history[0]['decisions'][0]['snapshot']['title']=='Network upgrade'
    assert write(c['AGENT'],'PATCH',p+'/assessment',dict(expectedVersion=7,technicalRisk='HIGH',businessImpact='HIGH')).status_code==422
    assert write(c['AGENT'],'PATCH',p+'/assessment',dict(expectedVersion=7,technicalRisk='HIGH',businessImpact='HIGH',riskMitigationPlan='Mitigate')).status_code==200
    assert c['AGENT'].get(p.replace('/api/v1','')).status_code==200
    assert write(c['AGENT'],'PATCH',p,dict(expectedVersion=8,changeType='NORMAL')).status_code==200
    assert c['AGENT'].get(p).json['data']['status']=='ASSESSMENT'
    assert c['ADMIN'].get(p+'/approvals').json['data']['history'][0]['state']=='INVALIDATED'

def test_rejection_withdrawal_revocation(approvals):
    ctx,c,p=approvals
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code==200
    assert act(c['TECH'],p,4,'APPROVE').status_code==200
    assert act(c['BUS'],p,5,'REJECT','Revise').status_code==200
    assert act(c['AGENT'],p,6,'SUBMIT_APPROVAL').status_code==200
    assert act(c['AGENT'],p,7,'WITHDRAW_APPROVAL').status_code==200
    assert act(c['AGENT'],p,8,'SUBMIT_APPROVAL').status_code==200
    assert act(c['TECH'],p,9,'APPROVE').status_code==200
    assert act(c['BUS'],p,10,'APPROVE').status_code==200
    assert act(c['ADMIN'],p,11,'REVOKE_APPROVAL').status_code==403
    assert act(c['TECH'],p,11,'REVOKE_APPROVAL').status_code==200
    assert c['AGENT'].get(p).json['data']['status']=='ASSESSMENT'
    h=c['ADMIN'].get(p+'/approvals').json['data']['history']
    assert [x['state'] for x in h]==['REVOKED','WITHDRAWN','REJECTED']
    assert len(h[0]['decisions'])==2

def test_path_and_self_approval(approvals):
    ctx,c,p=approvals
    set_permissions(ctx[1]['SPARE'],[],ctx[1]['ADMIN'])
    set_permissions(ctx[1]['BUS'],[],ctx[1]['ADMIN'])
    set_permissions(ctx[1]['AGENT'],[TECH,BUS],ctx[1]['ADMIN'])
    db.session.commit()
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code==422
    set_permissions(ctx[1]['BUS'],[BUS],ctx[1]['ADMIN']); db.session.commit()
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code==200
    assert act(c['AGENT'],p,4,'APPROVE').status_code==403
    assert write(c['ADMIN'],'POST',p+'/assign',dict(expectedVersion=4,assigneeId=str(ctx[1]['TECH']))).status_code==422
    set_permissions(ctx[1]['BUS'],[],ctx[1]['ADMIN']); db.session.commit()
    assert act(c['TECH'],p,4,'APPROVE').status_code==422
    assert act(c['TECH'],p,4,'REJECT').status_code==200
    assert c['AGENT'].get(p).json['data']['status']=='ASSESSMENT'

def test_admin_cancel_and_historical_permission_removal(approvals):
    ctx,c,p=approvals
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code==200
    assert act(c['TECH'],p,4,'APPROVE').status_code==200
    set_permissions(ctx[1]['TECH'],[],ctx[1]['ADMIN']); db.session.commit()
    assert act(c['BUS'],p,5,'APPROVE').status_code==200
    assert act(c['AGENT'],p,6,'CANCEL').status_code==403
    assert act(c['ADMIN'],p,6,'CANCEL').status_code==200
    h=c['ADMIN'].get(p+'/approvals').json['data']['history'][0]
    assert h['state']=='CANCELLED' and len(h['decisions'])==2

def test_technical_revocation_before_business_and_fresh_cycle(approvals):
    ctx,c,p=approvals
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code==200
    assert act(c['TECH'],p,4,'APPROVE').status_code==200
    assert write(c['ADMIN'],'POST',p+'/assign',dict(expectedVersion=5,assigneeId=str(ctx[1]['BUS']))).status_code==422
    assert act(c['TECH'],p,5,'REVOKE_APPROVAL','').status_code==422
    assert act(c['TECH'],p,5,'REVOKE_APPROVAL','New technical concern').status_code==200
    assert act(c['AGENT'],p,6,'SUBMIT_APPROVAL').status_code==200
    h=c['ADMIN'].get(p+'/approvals').json['data']['history']
    assert [r['state'] for r in h]==['PENDING_TECHNICAL','REVOKED']
    assert len(h[1]['decisions'])==1 and h[0]['decisions']==[]

def test_queue_priority_and_normal_dates(approvals,draft):
    ctx,c,p=approvals
    _,data,sid=draft
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code==200
    def new(kind,priority,key):
        record=create(ctx,dict(data,changeType=kind,priority=priority,assigneeId=str(ctx[1]['AGENT'])),key).json['data']
        path='/api/v1/changes/'+record['id']
        assert act(c['AGENT'],path,1,'START_ASSESSMENT').status_code==200
        assert write(c['AGENT'],'PATCH',path+'/assessment',dict(expectedVersion=2,businessJustification='Need',technicalRisk='LOW',businessImpact='LOW',implementationComplexity='LOW',implementationPlan='Plan',testPlan='Test',rollbackPlan='Rollback',rollbackCriteria='Criteria',expectedDowntimeMinutes=0,affectedServiceIds=[sid])).status_code==200
        if kind=='NORMAL':
            assert act(c['AGENT'],path,3,'SUBMIT_APPROVAL').status_code==422
            assert write(c['AGENT'],'PATCH',path+'/assessment',dict(expectedVersion=3,plannedStartAt='2027-01-15T09:00+00:00',plannedEndAt='2027-01-15T10:00+00:00')).status_code==200
            assert act(c['AGENT'],path,4,'SUBMIT_APPROVAL').status_code==200
        else:
            assert act(c['AGENT'],path,3,'SUBMIT_APPROVAL').status_code==200
    new('NORMAL','CRITICAL','normal'); new('EMERGENCY','HIGH','emergency')
    q=c['TECH'].get('/api/v1/changes/my-approvals').json['data']
    assert [(x['changeType'],x['priority']) for x in q]==[('EMERGENCY','HIGH'),('EMERGENCY','MEDIUM'),('NORMAL','CRITICAL')]

def test_viewer_and_csrf_protection(approvals):
    ctx,c,p=approvals
    assert act(c['VIEWER'],p,3,'SUBMIT_APPROVAL').status_code==403
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code==200
    assert c['TECH'].post(p+'/actions',json=dict(expectedVersion=4,action='APPROVE',reason='Test')).status_code==400
    assert c['VIEWER'].get(p+'/approvals').status_code==200
    assert act(c['VIEWER'],p,4,'APPROVE').status_code==403
    assert c['TECH'].get(p.replace('/api/v1','')).status_code==200

def test_failed_approval_form_retains_comment(approvals):
    ctx,c,p=approvals
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code==200
    set_permissions(ctx[1]['BUS'],[],ctx[1]['ADMIN']); db.session.commit()
    r=c['TECH'].post(p.replace('/api/v1','')+'/actions',data=dict(expectedVersion=4,
        csrf_token='test-csrf',action='APPROVE',reason='Retain decision comment'))
    assert r.status_code==422
    assert b'Retain decision comment' in r.data
    assert c['TECH'].get(p).json['data']['version']==4
