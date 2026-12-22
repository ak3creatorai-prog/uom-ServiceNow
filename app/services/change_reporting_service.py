"""Phase 6B: filtered, read-only Change reports. No workflow or database writes."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
import json
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select
from ..extensions import db
from ..models import (Ticket, ChangeDetail as Detail, ChangeExecution as Execution,
    ChangeScheduleRevision as Revision, ChangeApprovalCycle as Cycle,
    ChangeApprovalDecision as Decision, ChangeClarification as Clarification,
    TicketAuditLog as Audit, Team, AppUser, ChangeEnvironment, ChangeAffectedService,
    ChangeService, TicketCategory, TicketSubcategory, ChangeImplementer, ChangeLink)
from . import change_service as svc, change_dashboard_service as dashboard

LIMIT = 10000
KINDS = {'details':'Current change details', 'approvals':'Approval history',
         'audit':'Audit history', 'clarifications':'Clarification history', 'analytics':'Change analytics'}
STATUSES = ('NEW','ASSESSMENT','PENDING_APPROVAL','APPROVED','SCHEDULED','IN_PROGRESS',
            'ON_HOLD','ROLLED_BACK','REVIEW','CLOSED','CANCELLED')
OUTCOMES = ('SUCCESSFUL','SUCCESSFUL_WITH_ISSUES','FAILED','ROLLED_BACK','NOT_IMPLEMENTED')
ENUMS = {'scope':('my','all'), 'date_basis':('created','planned','actual','closed'),
    'status':STATUSES, 'change_type':('NORMAL','EMERGENCY'), 'priority':svc.PRIORITIES,
    'risk':('LOW','MEDIUM','HIGH','CRITICAL','UNASSESSED'), 'outcome':OUTCOMES}
ID_FILTERS = {'team':Ticket.owning_team_id,'completion_team':Execution.completion_team_id,
              'assignee':Ticket.assignee_id,'category':Ticket.category_id,'environment':Detail.environment_id}
DEFAULTS = {'scope':'all','date_basis':'created'}

class ReportError(ValueError):
    pass

def utc(value):
    return svc.utc(value) if value is not None else None

def stamp(value):
    return utc(value).astimezone(svc.UK).isoformat(timespec='seconds') if value is not None else None

def minutes(start, end):
    return round((utc(end)-utc(start)).total_seconds()/60, 2) if start is not None and end is not None else None

def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str) if value is not None else ''

def parse(args):
    filters = {k:args.get(k,DEFAULTS.get(k,'' )).strip() for k in (*ENUMS,*ID_FILTERS,'q','date_from','date_to')}
    for key, allowed in ENUMS.items():
        if (key in DEFAULTS or filters[key]) and filters[key] not in allowed:
            raise ReportError('Invalid '+key.replace('_',' ')+'.')
    if len(filters['q'])>250:
        raise ReportError('Search is limited to 250 characters.')
    for key in ID_FILTERS:
        if filters[key]:
            try: UUID(filters[key])
            except ValueError: raise ReportError('Invalid '+key.replace('_',' ')+' identifier.')
    try:
        first = date.fromisoformat(filters['date_from']) if filters['date_from'] else None
        last = date.fromisoformat(filters['date_to']) if filters['date_to'] else None
        if first and last and first>last: raise ReportError('Start date must be on or before end date.')
        lower = datetime.combine(first,time.min,svc.UK).astimezone(timezone.utc) if first else None
        upper = datetime.combine(last+timedelta(days=1),time.min,svc.UK).astimezone(timezone.utc) if last else None
    except (ValueError,OverflowError) as exc:
        if isinstance(exc,ReportError): raise
        raise ReportError('Enter valid dates in YYYY-MM-DD format.') from exc
    return filters,lower,upper

def query(actor, filters, lower, upper, now):
    # For implemented changes use only the immutable locked revision. Before
    # implementation use the currently recorded proposal/confirmed revision.
    planned_id = case((Execution.ticket_id.is_not(None),Execution.schedule_revision_id),
                      else_=Detail.current_schedule_revision_id)
    q=(select(Ticket,Detail,Execution,Revision).join(Detail,Detail.ticket_id==Ticket.id)
        .outerjoin(Execution,Execution.ticket_id==Ticket.id)
        .outerjoin(Revision,and_(Revision.id==planned_id,Revision.ticket_id==Ticket.id))
        .where(Ticket.ticket_type=='CHANGE_REQUEST',dashboard.scope_condition(actor,filters['scope'])))
    for key,col in {'status':Ticket.status,'change_type':Detail.change_type,'priority':Ticket.priority_code,
                    'risk':Detail.overall_risk,'outcome':Execution.outcome}.items():
        if filters[key]:
            q=q.where(col.is_(None) if key=='risk' and filters[key]=='UNASSESSED' else col==filters[key])
    for key,col in ID_FILTERS.items():
        if filters[key]: q=q.where(col==UUID(filters[key]))
    if filters['q']:
        q=q.where(or_(Ticket.ticket_number.icontains(filters['q'],autoescape=True),
                      Ticket.title.icontains(filters['q'],autoescape=True)))
    basis=filters['date_basis']
    if lower is not None or upper is not None:
        if basis in ('created','closed'):
            col=Ticket.created_at if basis=='created' else Ticket.closed_at
            q=q.where(col.is_not(None))
            if lower is not None:q=q.where(col>=lower)
            if upper is not None:q=q.where(col<upper)
        else:
            start,end=(Revision.planned_start_at,Revision.planned_end_at) if basis=='planned' else (
                Execution.actual_start_at,func.coalesce(Execution.actual_end_at,now))
            q=q.where(start.is_not(None))
            # Half-open date range: adjacent windows do not overlap.
            if lower is not None:q=q.where(end>lower)
            if upper is not None:q=q.where(start<upper)
    return q.order_by(Ticket.created_at.desc(),Ticket.id.desc())

def limited(q):
    rows=db.session.execute(q.limit(LIMIT+1)).all()
    if len(rows)>LIMIT: raise ReportError(f'Report exceeds {LIMIT:,} rows. Narrow the filters.')
    return rows

def approval_rows(ids):
    if not ids:return []
    rows=limited(select(Ticket,Cycle,Decision).join(Cycle,Cycle.ticket_id==Ticket.id)
        .outerjoin(Decision,Decision.cycle_id==Cycle.id).where(Ticket.id.in_(ids))
        .order_by(Ticket.ticket_number,Cycle.cycle_number,Decision.decided_at,Decision.stage))
    starts={c.id:d.decided_at for t,c,d in rows if d and d.stage=='TECHNICAL' and d.decision=='APPROVED'}
    return [(t,c,d,minutes(c.submitted_at if d.stage=='TECHNICAL' else starts.get(c.id),d.decided_at) if d else None)
            for t,c,d in rows]

def audit_rows(ids):
    if not ids:return []
    return limited(select(Ticket,Audit).join(Audit,Audit.ticket_id==Ticket.id).where(Ticket.id.in_(ids))
        .order_by(Ticket.ticket_number,Audit.created_at,Audit.id))

def clarifications(ids):
    if not ids:return []
    return limited(select(Ticket,Clarification).join(Clarification,Clarification.ticket_id==Ticket.id)
        .where(Ticket.id.in_(ids)).order_by(Ticket.ticket_number,Clarification.requested_at,Clarification.id))

def catalogue():
    return {key:{r.id:r.name for r in db.session.scalars(select(model).order_by(model.name))}
            for key,model in [('team',Team),('category',TicketCategory),('subcategory',TicketSubcategory),
                              ('environment',ChangeEnvironment),('service',ChangeService)]} | {
        'user':{r.id:r.display_name for r in db.session.scalars(select(AppUser).order_by(AppUser.display_name))}}

def collect_services(ids,names):
    result=defaultdict(list)
    if ids:
        for ticket_id, service_id in db.session.execute(select(ChangeAffectedService.ticket_id,ChangeAffectedService.service_id)
                .where(ChangeAffectedService.ticket_id.in_(ids))):
            result[ticket_id].append(names.get(service_id,str(service_id)))
    return {key:', '.join(sorted(values)) for key,values in result.items()}

def timing(t,e,r,now):
    # Proposed schedules are displayed but not timing baselines.
    locked=bool(e and e.schedule_revision_id and r)
    overrun=bool(locked and utc(e.actual_end_at or now)>utc(r.planned_end_at))
    missed=bool(not e and r and t.status=='SCHEDULED' and r.schedule_status=='CONFIRMED' and utc(r.planned_end_at)<now)
    return dict(variance=minutes(r.planned_start_at,e.actual_start_at) if locked else None,
        end_variance=minutes(r.planned_end_at,e.actual_end_at) if locked else None,
        overrun=overrun,missed=missed,duration=minutes(e.actual_start_at,e.actual_end_at) if e else None,
        rollback=minutes(e.rollback_start_at,e.rollback_end_at) if e else None)

def stats(rows,now):
    counts=defaultdict(int)
    durations=[]; downtimes=[]; variances=[]; end_variances=[]; rollback_durations=[]
    for t,d,e,r in rows:
        v=timing(t,e,r,now)
        counts['total']+=1
        counts['open']+=t.status not in ('CLOSED','CANCELLED')
        counts['emergency']+=d.change_type=='EMERGENCY'
        counts['high_risk']+=d.overall_risk in ('HIGH','CRITICAL')
        counts['missed']+=v['missed']
        counts['overrun']+=v['overrun']
        if v['variance'] is not None:
            counts['scheduled_started']+=1
            counts['on_time']+=utc(e.actual_start_at)<=utc(r.planned_start_at)
            variances.append(v['variance'])
        if v['end_variance'] is not None:
            counts['scheduled_completed']+=1
            counts['on_time_completed']+=utc(e.actual_end_at)<=utc(r.planned_end_at)
            end_variances.append(v['end_variance'])
        if not e:continue
        if v['rollback'] is not None: rollback_durations.append(v['rollback'])
        counts['rollback_attempted']+=e.rollback_start_at is not None
        for result in ('SUCCESSFUL','FAILED','NOT_POSSIBLE'):
            counts['rollback_'+result.lower()]+=e.rollback_result==result
        if e.actual_end_at is not None:
            counts['implemented']+=1
            counts['failed']+=e.outcome=='FAILED'
            counts['rolled_back']+=e.outcome=='ROLLED_BACK'
            durations.append(v['duration'])
            if e.actual_downtime_minutes is not None:downtimes.append(e.actual_downtime_minutes)
            if t.status=='CLOSED' and e.outcome and e.outcome!='NOT_IMPLEMENTED':
                counts['closed_implemented']+=1
                counts['successful']+=e.outcome in ('SUCCESSFUL','SUCCESSFUL_WITH_ISSUES')
                counts['closed_rollback_attempted']+=e.rollback_start_at is not None
    keys=('total','open','emergency','high_risk','implemented','closed_implemented','successful','scheduled_started',
          'on_time','overrun','missed','failed','rolled_back','rollback_attempted','rollback_successful','rollback_failed',
          'rollback_not_possible','closed_rollback_attempted','scheduled_completed','on_time_completed')
    result={key:counts[key] for key in keys}
    result.update(success_rate=dashboard.percent(counts['successful'],counts['closed_implemented']),
        on_time_rate=dashboard.percent(counts['on_time'],counts['scheduled_started']),
        rollback_rate=dashboard.percent(counts['closed_rollback_attempted'],counts['closed_implemented']),
        avg_duration=mean(durations),avg_downtime=mean(downtimes),total_downtime=sum(downtimes),avg_start_variance=mean(variances),
        on_time_completion_rate=dashboard.percent(counts['on_time_completed'],counts['scheduled_completed']),
        avg_end_variance=mean(end_variances),avg_rollback_duration=mean(rollback_durations))
    return result

def mean(values):
    return round(sum(values)/len(values),2) if values else None

def analytics(rows, approvals, names, now):
    teams=defaultdict(list); stages=defaultdict(list); trend=defaultdict(lambda:defaultdict(int))
    distribution=defaultdict(lambda:defaultdict(int))
    for t,d,e,r in rows:
        if e and e.actual_end_at and e.completion_team_id: teams[e.completion_team_id].append((t,d,e,r))
        for label,value in [('Status',t.status),('Type',d.change_type),('Priority',t.priority_code),
                            ('Risk',d.overall_risk or 'UNASSESSED')]:
            distribution[label][value]+=1
        if e and e.actual_end_at:distribution['Outcome'][e.outcome or 'NOT_RECORDED']+=1
        for key,value in [('created',t.created_at),('completed',e.actual_end_at if e else None),('closed',t.closed_at)]:
            if value:trend[utc(value).astimezone(svc.UK).strftime('%Y-%m')][key]+=1
    for t,c,d,elapsed in approvals:
        if d and elapsed is not None:
            stages[(d.stage,'All decisions')].append(elapsed)
            stages[(d.stage,'Approved cycle' if c.state=='APPROVED' else 'Rejected cycle' if c.state=='REJECTED' else 'Other cycle states')].append(elapsed)
    stage_rows=[dict(stage=stage,group=group,count=len(stages[(stage,group)]),average=mean(stages[(stage,group)]))
        for stage in ('TECHNICAL','BUSINESS') for group in ('All decisions','Approved cycle','Rejected cycle','Other cycle states')]
    summary=stats(rows,now)
    for status in STATUSES:summary['status_'+status.lower()]=distribution['Status'].get(status,0)
    for stage in ('PENDING_TECHNICAL','PENDING_BUSINESS'):
        summary[stage.lower()]=len({c.id for t,c,d,_ in approvals if t.status=='PENDING_APPROVAL' and c.state==stage})
    return dict(summary=summary,teams=[dict(team=names['team'].get(key,str(key)),**stats(value,now))
        for key,value in sorted(teams.items(),key=lambda item:names['team'].get(item[0],str(item[0])))],
        stages=stage_rows,trend=[dict(month=k,created=v['created'],completed=v['completed'],closed=v['closed']) for k,v in sorted(trend.items())],
        distributions={key:dict(sorted(value.items())) for key,value in distribution.items()})

DETAIL_HEADERS=('Change','Title','Status','Type','Priority','Risk','Owning team','Assignee',
    'Planned start (UK)','Planned end (UK)','Actual start (UK)','Actual end (UK)','Outcome',
    'Completion team','Created (UK)','Closed (UK)','Updated (UK)','Creator','Category','Subcategory','Environment',
    'Affected services','Description','Business justification','Technical risk','Business impact','Complexity',
    'Implementation plan','Test plan','Rollback plan','Rollback criteria','Mitigation plan','Communication plan',
    'Assessment notes','Expected downtime (min)','Schedule revision','Schedule status','Implementation duration (min)',
    'Start variance (min)','End variance (min)','Overrun','Missed window','Actual downtime (min)',
    'Downtime explanation','Service disruption','Plan deviated','Deviation explanation','Completion summary',
    'Validation summary','Follow-up required','Follow-up details','Lessons learned','Started by','Start reason',
    'Completed by','Rollback start (UK)','Rollback end (UK)','Rollback duration (min)','Rollback result','Rollback reason',
    'Rollback summary','Reviewer','Reviewed (UK)','Review summary','Review findings','Review recommendations',
    'Clarification count','Unresolved clarification count','Locked implementation baseline (JSON)',
    'Current approval cycle state','Hold reason','Recorded implementers','Related ticket references')
APPROVAL_HEADERS=('Change','Title','Cycle','Cycle state','Stage','Decision','Approver','Decided (UK)','Stage minutes',
    'Submitted (UK)','Submitted by','Approved (UK)','Ended (UK)','Ended by','End reason','Comments',
    'Submitted snapshot (JSON)','Decision snapshot (JSON)')
AUDIT_HEADERS=('Change','Title','Action','Actor','Timestamp (UK)','Old values (JSON)','New values (JSON)')
CLARIFICATION_HEADERS=('Change','Title','State','Question','Requested by','Requested (UK)','Response','Responded by',
    'Responded (UK)','Resolution','Resolved by','Resolved (UK)')
ANALYTICS_HEADERS=('Section','Group','Metric','Value','Unit')
HEADERS={'details':DETAIL_HEADERS,'approvals':APPROVAL_HEADERS,'audit':AUDIT_HEADERS,
         'clarifications':CLARIFICATION_HEADERS,'analytics':ANALYTICS_HEADERS}

def detail_values(t,d,e,r,names,services,clarification_counts,extra,now):
    def name(group,id):return names[group].get(id,'')
    def ev(field):return getattr(e,field,None)
    timing_data=timing(t,e,r,now)
    return [t.ticket_number,t.title,t.status,d.change_type,t.priority_code,d.overall_risk,
        name('team',t.owning_team_id),name('user',t.assignee_id) or 'Unassigned',
        stamp(r.planned_start_at) if r else None,stamp(r.planned_end_at) if r else None,
        stamp(ev('actual_start_at')),stamp(ev('actual_end_at')),ev('outcome'),name('team',ev('completion_team_id')),
        stamp(t.created_at),stamp(t.closed_at),stamp(t.updated_at),name('user',t.created_by),
        name('category',t.category_id),name('subcategory',t.subcategory_id),name('environment',d.environment_id),
        services.get(t.id,''),t.description,d.business_justification,d.technical_risk,d.business_impact,d.implementation_complexity,
        d.implementation_plan,d.test_plan,d.rollback_plan,d.rollback_criteria,d.risk_mitigation_plan,d.communication_plan,
        d.assessment_notes,d.expected_downtime_minutes,r.revision_number if r else None,r.schedule_status if r else None,
        timing_data['duration'],timing_data['variance'],timing_data['end_variance'],timing_data['overrun'],timing_data['missed'],
        ev('actual_downtime_minutes'),ev('downtime_explanation'),ev('service_disruption'),ev('plan_deviated'),
        ev('deviation_explanation'),ev('completion_summary'),ev('validation_summary'),ev('follow_up_required'),
        ev('follow_up_details'),ev('lessons_learned'),name('user',ev('started_by')),ev('start_reason'),
        name('user',ev('completed_by')),stamp(ev('rollback_start_at')),stamp(ev('rollback_end_at')),timing_data['rollback'],
        ev('rollback_result'),ev('rollback_reason'),ev('rollback_summary'),name('user',ev('reviewer_id')),stamp(ev('reviewed_at')),
        ev('review_summary'),ev('review_findings'),ev('review_recommendations'),*clarification_counts.get(t.id,(0,0)),json_text(ev('baseline')),extra['approval'].get(t.id),d.hold_reason,
        ', '.join(sorted(extra['implementers'].get(t.id,set()))),'; '.join(sorted(extra['links'].get(t.id,[])))]

def flat_analytics(data):
    result=[]
    def add(section,group,values):
        for k,v in values.items():
            unit='%' if k.endswith('_rate') else 'minutes' if k.startswith('avg_') or k=='total_downtime' else 'count'
            result.append([section,group,k,v,unit])
    add('Summary','All matched changes',data['summary'])
    for r in data['teams']:add('Team at completion',r['team'],{k:v for k,v in r.items() if k!='team'})
    for r in data['stages']:
        result.extend([['Approval turnaround',r['stage']+' / '+r['group'],'Completed decisions',r['count'],'count'],
            ['Approval turnaround',r['stage']+' / '+r['group'],'Average',r['average'],'minutes']])
    for r in data['trend']:add('Monthly cohort activity',r['month'],{k:v for k,v in r.items() if k!='month'})
    for key,value in data['distributions'].items():add('Distribution',key,value)
    return result

def report(actor,args,kind,now=None):
    if kind not in KINDS:raise ReportError('Unknown report type.')
    now=now or datetime.now(timezone.utc)
    filters,lower,upper=parse(args)
    matched=limited(query(actor,filters,lower,upper,now))
    ids=[t.id for t,d,e,r in matched]
    names=catalogue()
    category_ids=set(db.session.scalars(select(TicketCategory.id).where(TicketCategory.ticket_type=='CHANGE_REQUEST')))
    names['category']={id:name for id,name in names['category'].items() if id in category_ids}
    users=names['user']
    data=None
    if kind=='details':
        services=collect_services(ids,names['service'])
        counts={}
        if ids:
            counts={tid:(n,pending) for tid,n,pending in db.session.execute(select(
                Clarification.ticket_id,func.count(Clarification.id),
                func.count(Clarification.id).filter(Clarification.state!='RESOLVED'))
                .where(Clarification.ticket_id.in_(ids)).group_by(Clarification.ticket_id))}
        extra={'approval':{},'implementers':defaultdict(set),'links':defaultdict(list)}
        if ids:
            extra['approval']=dict(db.session.execute(select(Cycle.ticket_id,Cycle.state).where(
                Cycle.ticket_id.in_(ids),Cycle.state.in_(('PENDING_TECHNICAL','PENDING_BUSINESS','APPROVED')))).all())
            for tid,uid in db.session.execute(select(ChangeImplementer.ticket_id,ChangeImplementer.user_id)
                    .where(ChangeImplementer.ticket_id.in_(ids))):
                extra['implementers'][tid].add(users.get(uid,str(uid)))
            # Reference and relationship only: do not disclose protected linked-ticket
            # titles or IDs to someone who cannot access the Incident/Request.
            for tid,relationship,number in db.session.execute(select(ChangeLink.ticket_id,ChangeLink.relationship,Ticket.ticket_number)
                    .join(Ticket,Ticket.id==ChangeLink.related_ticket_id).where(ChangeLink.ticket_id.in_(ids))):
                extra['links'][tid].append(relationship+': '+number)
        rows=[(str(t.id),detail_values(t,d,e,r,names,services,counts,extra,now)) for t,d,e,r in matched]
    elif kind=='approvals':
        rows=[(str(t.id),[t.ticket_number,t.title,c.cycle_number,c.state,d.stage if d else None,
            d.decision if d else None,d.approver_name if d else None,stamp(d.decided_at) if d else None,elapsed,
            stamp(c.submitted_at),users.get(c.submitted_by,''),stamp(c.approved_at),stamp(c.ended_at),users.get(c.ended_by,''),
            c.end_reason,d.comments if d else None,json_text(c.submitted_snapshot),json_text(d.snapshot) if d else ''])
            for t,c,d,elapsed in approval_rows(ids)]
    elif kind=='audit':
        rows=[(str(t.id),[t.ticket_number,t.title,a.action,users.get(a.actor_id,''),stamp(a.created_at),
             json_text(a.old_values),json_text(a.new_values)]) for t,a in audit_rows(ids)]
    elif kind=='clarifications':
        rows=[(str(t.id),[t.ticket_number,t.title,c.state,c.question,users.get(c.requested_by,''),stamp(c.requested_at),
            c.response,users.get(c.responded_by,''),stamp(c.responded_at),c.resolution,users.get(c.resolved_by,''),stamp(c.resolved_at)])
            for t,c in clarifications(ids)]
    else:
        data=analytics(matched,approval_rows(ids),names,now)
        rows=[(None,row) for row in flat_analytics(data)]
    assert all(len(v)==len(HEADERS[kind]) for _,v in rows)
    return dict(kind=kind,filters=filters,headers=HEADERS[kind],rows=rows,matched=len(ids),analytics=data,names=names)
