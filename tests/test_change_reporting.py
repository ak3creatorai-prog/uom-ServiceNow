"""Local Phase 6B regression tests; never connect to a live database."""
import csv
import io
from datetime import datetime, timedelta, timezone
from uuid import UUID
from openpyxl import load_workbook
from app.extensions import db
from app.models import Ticket, ChangeExecution, ChangeScheduleRevision, Team, ChangeApprovalDecision, ChangeApprovalCycle
from app.services import change_reporting_service as reports
from app.change_reports import export_matrix
from test_change_foundation import foundation
from test_change_drafts import draft
from test_change_approvals import approvals, act
from test_change_execution import started, action, finish, close
from test_change_scheduling import scheduled
from test_change_configuration import write

URL='/api/v1/changes/reports'

def fetch(c,kind='details',**filters):
    r=c.get(URL,query_string={'kind':kind,**filters})
    assert r.status_code==200,r.json
    return r.json['data']

def row(data,index=0):
    return dict(zip(data['headers'],data['items'][index]['values']))

def test_permissions_exports_and_pages(approvals):
    ctx,c,p=approvals
    assert fetch(c['VIEWER'])['matchedChanges']==1
    assert fetch(c['VIEWER'],scope='my')['matchedChanges']==0
    assert fetch(c['AGENT'],scope='my')['matchedChanges']==1
    assert fetch(c['AGENT'],q='no match')['matchedChanges']==0
    for kind in reports.KINDS:
        assert c['VIEWER'].get('/changes/reports/',query_string={'kind':kind}).status_code==200
        assert c['VIEWER'].get('/changes/reports/export/'+kind+'/csv').status_code==403
        for fmt in ('csv','xlsx'):
            response=c['AGENT'].get('/changes/reports/export/'+kind+'/'+fmt)
            assert response.status_code==200
            if fmt=='csv':assert list(csv.reader(io.StringIO(response.data.decode('utf-8-sig'))))[0][:2]==list(reports.HEADERS[kind][:2])
            else:assert list(load_workbook(io.BytesIO(response.data)).active.values)[0][:2]==reports.HEADERS[kind][:2]
    assert ctx[0].test_client().get(URL).status_code==401
    assert c['AGENT'].get(URL+'?date_from=2026-05-02&date_to=2026-05-01').status_code==400
    assert c['AGENT'].get(URL+'?date_basis=invalid').status_code==400
    assert c['AGENT'].get(URL+'?team=invalid').status_code==400
    assert c['AGENT'].get(URL+'?kind=invalid').status_code==400
    assert c['AGENT'].get(URL+'?status=bogus').status_code==400

def test_approval_cycles_turnaround_and_history(approvals):
    ctx,c,p=approvals
    assert act(c['AGENT'],p,3,'SUBMIT_APPROVAL').status_code==200
    assert act(c['TECH'],p,4,'APPROVE').status_code==200
    assert act(c['BUS'],p,5,'REJECT','Revise').status_code==200
    assert act(c['AGENT'],p,6,'SUBMIT_APPROVAL').status_code==200
    assert act(c['TECH'],p,7,'APPROVE').status_code==200
    assert act(c['BUS'],p,8,'APPROVE').status_code==200
    # Controlled isolated timestamps: each Technical decision takes 60m,
    # each Business decision 120m from Technical approval.
    for cycle in db.session.scalars(db.select(ChangeApprovalCycle)):
        base=datetime(2026,7,1,9,tzinfo=timezone.utc)
        cycle.submitted_at=base
        for d in db.session.scalars(db.select(ChangeApprovalDecision).where(ChangeApprovalDecision.cycle_id==cycle.id)):
            d.decided_at=base+timedelta(hours=1 if d.stage=='TECHNICAL' else 3)
    db.session.commit()
    report=fetch(c['ADMIN'],'approvals')
    assert report['totalRows']==4
    assert {row(report,i)['Cycle state'] for i in range(4)}=={'REJECTED','APPROVED'}
    assert row(report)['Submitted (UK)']=='2026-07-01T10:00:00+01:00'
    assert row(report)['Stage minutes']==60
    data=fetch(c['ADMIN'],'analytics')['analytics']
    group={(x['stage'],x['group']):(x['count'],x['average']) for x in data['stages']}
    assert group['TECHNICAL','All decisions']==(2,60)
    assert group['BUSINESS','Rejected cycle']==(1,120)
    assert group['BUSINESS','Approved cycle']==(1,120)
    assert fetch(c['ADMIN'],'audit')['totalRows']>4

def test_schedule_overlap_and_locked_baseline(scheduled):
    ctx,c,p,dates=scheduled
    ticket_id=UUID(p.rsplit('/',1)[1])
    revision=db.session.query(ChangeScheduleRevision).filter_by(ticket_id=ticket_id,schedule_status='CONFIRMED').one()
    day=reports.utc(revision.planned_start_at).astimezone(reports.svc.UK).date().isoformat()
    assert fetch(c['VIEWER'],date_basis='planned',date_from=day,date_to=day)['matchedChanges']==1
    assert fetch(c['VIEWER'],date_basis='actual',date_from=day,date_to=day)['matchedChanges']==0
    assert action(c['AGENT'],p,7,'START_IMPLEMENTATION',reason='Approved early start').status_code==200
    e=db.session.get(ChangeExecution,ticket_id)
    assert e.schedule_revision_id==revision.id
    data=fetch(c['VIEWER'],'analytics')['analytics']['summary']
    assert data['on_time_rate']==100
    assert row(fetch(c['VIEWER']))['Start variance (min)']<0

def test_completion_team_clarifications_and_closed_rates(started):
    ctx,c,p=started
    assert finish(c['AGENT'],p,7).status_code==200
    assert fetch(c['ADMIN'],'analytics')['analytics']['summary']['success_rate'] is None
    assert action(c['TECH'],p,8,'REQUEST_CLARIFICATION',reason='Check evidence').status_code==200
    clarification=fetch(c['ADMIN'],'clarifications')
    assert row(clarification)['State']=='AWAITING_RESPONSE'
    assert row(fetch(c['ADMIN']))['Unresolved clarification count']==1
    e=db.session.get(ChangeExecution,UUID(p.rsplit('/',1)[1]))
    original=e.completion_summary
    from app.models import ChangeClarification
    q=db.session.scalar(db.select(ChangeClarification.id))
    assert action(c['AGENT'],p,9,'RESPOND_CLARIFICATION',clarificationId=str(q),reason='Response not a correction').status_code==200
    assert action(c['TECH'],p,10,'RESOLVE_CLARIFICATION',clarificationId=str(q),reason='Confirmed').status_code==200
    assert close(c['TECH'],p,11).status_code==200
    # Simulate later current-team difference in the isolated database.
    # Reporting must still use completion ownership.
    t=db.session.get(Ticket,e.ticket_id)
    team=Team(name='Different current team')
    db.session.add(team);db.session.flush();t.owning_team_id=team.id;db.session.commit()
    data=fetch(c['VIEWER'],'analytics')['analytics']
    assert data['summary']['success_rate']==100
    assert data['summary']['on_time_rate'] is None
    assert data['teams'][0]['team']!='Different current team'
    assert fetch(c['VIEWER'],completion_team=str(ctx[2]))['matchedChanges']==1
    assert fetch(c['VIEWER'],completion_team=str(team.id))['matchedChanges']==0
    assert row(fetch(c['VIEWER']))['Completion summary']==original
    assert row(fetch(c['VIEWER'],'clarifications'))['Response']=='Response not a correction'

def test_export_matrix_preserves_long_text_and_formula_safety():
    value='=SUM(1,1)'+'a'*36000
    headers,rows=export_matrix(['Title','Variance','JSON'],[[value,-12.5,'a\x00b']])
    assert headers[:3]==['Title','Title (part 2)','Title (part 3)']
    assert rows[0][0].startswith("'=")
    assert ''.join(rows[0][:3])[1:]==value
    assert rows[0][3]==-12.5 and rows[0][4]=='a\\u0000b'

def test_date_overlap_uk_boundaries():
    f,lower,upper=reports.parse({'date_from':'2026-03-29','date_to':'2026-03-29'})
    assert (upper-lower).total_seconds()==23*3600
    f,lower,upper=reports.parse({'date_from':'2026-10-25','date_to':'2026-10-25'})
    assert (upper-lower).total_seconds()==25*3600

def test_cross_midnight_planned_and_actual_overlap(scheduled):
    ctx,c,p,_=scheduled
    tid=UUID(p.rsplit('/',1)[1])
    revision=db.session.query(ChangeScheduleRevision).filter_by(ticket_id=tid,schedule_status='CONFIRMED').one()
    # A future planned window straddles UK midnight.
    date=(datetime.now(timezone.utc)+timedelta(days=8)).astimezone(reports.svc.UK).date()
    start=datetime.combine(date,datetime.min.time(),reports.svc.UK).astimezone(timezone.utc)-timedelta(hours=1)
    revision.planned_start_at=start
    revision.planned_end_at=start+timedelta(hours=2)
    db.session.commit()
    assert fetch(c['VIEWER'],date_basis='planned',date_from=date.isoformat(),date_to=date.isoformat())['matchedChanges']==1
    next_day=(date+timedelta(days=1)).isoformat()
    assert fetch(c['VIEWER'],date_basis='planned',date_from=next_day,date_to=next_day)['matchedChanges']==0
    assert action(c['AGENT'],p,7,'START_IMPLEMENTATION',reason='Approved early start').status_code==200
    assert finish(c['AGENT'],p,8).status_code==200
    result=fetch(c['VIEWER'],'analytics')['analytics']['summary']
    assert result['on_time_completion_rate']==100
    assert result['avg_end_variance']<0
