"""Scheduling, hold/resume, conflict acknowledgements and calendar."""
import hashlib,json
from datetime import datetime,timedelta,timezone,date
from calendar import monthrange
from sqlalchemy import select,func,or_,and_,text
from ..extensions import db
from ..models import Ticket,ChangeDetail,ChangeScheduleRevision as Revision,ChangeAffectedService,ChangeScheduleAcknowledgement as Ack
from . import change_service as svc
from . import change_approval_service as approval

SCHEDULE_ACTIONS=('CONFIRM_SCHEDULE','RESCHEDULE','HOLD','RESUME')

class ConflictError(svc.ChangeError):
    def __init__(self,conflicts,token):
        super().__init__('Implementation warnings found. Review and acknowledge them before continuing.',409)
        self.conflicts=conflicts
        self.token=token

def serialize_mutations():
    # One transaction advisory lock before any ticket lock. Small team; prevents two
    # concurrent confirmations from both observing the same unreserved window.
    if db.session.get_bind().dialect.name=='postgresql':
        db.session.execute(text('SELECT pg_advisory_xact_lock(72468017)'))

def effective(t,d):
    return d.hold_previous_status if t.status=='ON_HOLD' else t.status

def schedule_actions(t,d,actor):
    if not svc.editor(t,actor): return []
    state=effective(t,d)
    result=[]
    if t.status=='APPROVED': result.append('CONFIRM_SCHEDULE')
    if state=='SCHEDULED' and t.status in ('SCHEDULED','ON_HOLD'): result.append('RESCHEDULE')
    if t.status in ('ASSESSMENT','APPROVED','SCHEDULED'): result.append('HOLD')
    if t.status=='ON_HOLD' and state in ('ASSESSMENT','APPROVED','SCHEDULED'): result.append('RESUME')
    return result

def services(ticket_id):
    return set(db.session.scalars(select(ChangeAffectedService.service_id).where(ChangeAffectedService.ticket_id==ticket_id)))

def conflicts(t,d,start,end):
    if not start or not end: return []
    mine=services(t.id)
    q=select(Ticket,ChangeDetail,Revision).join(ChangeDetail,ChangeDetail.ticket_id==Ticket.id).join(
        Revision,Revision.id==ChangeDetail.current_schedule_revision_id).where(
        Ticket.ticket_type=='CHANGE_REQUEST',Ticket.id!=t.id,Revision.schedule_status=='CONFIRMED',
        or_(Ticket.status.in_(('SCHEDULED','IN_PROGRESS')),and_(Ticket.status=='ON_HOLD',ChangeDetail.hold_previous_status=='SCHEDULED')),
        Revision.planned_start_at<end,Revision.planned_end_at>start)
    result=[]
    for other,detail,revision in db.session.execute(q):
        reasons=[]
        if t.owning_team_id==other.owning_team_id: reasons.append('Same owning team')
        if t.assignee_id and t.assignee_id==other.assignee_id: reasons.append('Same assignee')
        if d.environment_id==detail.environment_id and mine.intersection(services(other.id)):
            reasons.append('Same affected service and environment')
        if reasons:
            result.append(dict(ticketId=str(other.id),ticketNumber=other.ticket_number,title=other.title,status=other.status,
                               revision=revision.revision_number,version=other.version,start=svc.iso(revision.planned_start_at),
                               end=svc.iso(revision.planned_end_at),reasons=reasons))
    return sorted(result,key=lambda x:x['ticketId'])

def acknowledge(t,d,actor,data,action,start,end,found=None):
    found=conflicts(t,d,start,end) if found is None else found
    if not found: return
    raw=dict(ticket=str(t.id),version=t.version,actor=str(actor.id),action=action,
        start=svc.iso(start),end=svc.iso(end),payload={k:v for k,v in data.items() if k!='conflictToken'},conflicts=found)
    token=hashlib.sha256(json.dumps(raw,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if data.get('conflictToken')!=token:
        raise ConflictError(found,token)
    db.session.add(Ack(ticket_id=t.id,actor_id=actor.id,action_name=action,ticket_version=t.version,conflicts=found))
    svc.activity(t,actor,'Scheduling conflicts acknowledged: '+', '.join(f"{x['ticketNumber']} ({', '.join(x['reasons'])})" for x in found))

def check_reserved_edit(t,d,actor,data,action):
    if effective(t,d)!='SCHEDULED': return
    p=svc.proposed(d)
    if not p or p.schedule_status!='CONFIRMED': raise svc.ChangeError('Confirmed schedule missing.',409)
    acknowledge(t,d,actor,data,action,svc.utc(p.planned_start_at),svc.utc(p.planned_end_at))

def valid_approval(t):
    c=approval.current(t)
    if not c or c.state!='APPROVED': raise svc.ChangeError('Both valid approvals are required.',409)

def release_to_proposal(t,d,actor,reason):
    p=svc.proposed(d)
    if p and p.schedule_status=='CONFIRMED':
        p.schedule_status='RELEASED'; p.superseded_at=datetime.now(timezone.utc)
        db.session.flush()
        n=db.session.scalar(select(func.max(Revision.revision_number)).where(Revision.ticket_id==t.id))
        row=Revision(ticket_id=t.id,revision_number=n+1,planned_start_at=p.planned_start_at,planned_end_at=p.planned_end_at,
                     revision_reason=reason,created_by=actor.id)
        db.session.add(row); db.session.flush(); d.current_schedule_revision_id=row.id

def workflow(ticket_id,data,actor):
    action=data.get('action')
    if action not in SCHEDULE_ACTIONS: return approval.workflow(ticket_id,data,actor)
    svc.allowed(data,{'expectedVersion','action','reason','plannedStartAt','plannedEndAt','conflictToken'})
    t,d=svc.locked(ticket_id,data,actor,statuses=('ASSESSMENT','APPROVED','SCHEDULED','ON_HOLD'))
    if action not in schedule_actions(t,d,actor): raise svc.ChangeError('Scheduling action unavailable for the current status.',409)
    old=svc.snapshot(t,d)
    p=svc.proposed(d)
    now=datetime.now(timezone.utc)
    if action=='HOLD':
        reason=svc.tidy(data.get('reason'),'Hold reason',required=True)
        d.hold_previous_status=t.status; d.hold_reason=reason
        approval.transition(t,d,actor,'ON_HOLD','On hold: '+reason,'CHANGE_HOLD',old)
    elif action=='RESUME':
        previous=d.hold_previous_status
        if previous in ('APPROVED','SCHEDULED'): valid_approval(t)
        if previous=='SCHEDULED':
            if not p or p.schedule_status!='CONFIRMED': raise svc.ChangeError('Confirmed schedule missing.',409)
            if svc.utc(p.planned_end_at)<=now: raise svc.ChangeError('The scheduled window has expired. Reschedule before resuming.')
            acknowledge(t,d,actor,data,action,svc.utc(p.planned_start_at),svc.utc(p.planned_end_at))
        d.hold_previous_status=None; d.hold_reason=None
        approval.transition(t,d,actor,previous,'Resumed to '+previous.replace('_',' ').title(),'CHANGE_RESUME',old)
    else:
        valid_approval(t)
        errors=svc.readiness(t,d)
        # An emergency without a proposal may confirm its first window here.
        errors=[e for e in errors if e!='Proposed implementation dates are required for Normal Change.']
        if errors: raise svc.ChangeError('Cannot schedule: '+' '.join(errors))
        start=svc.uk_timestamp(data.get('plannedStartAt',svc.iso(p.planned_start_at) if p else None))
        end=svc.uk_timestamp(data.get('plannedEndAt',svc.iso(p.planned_end_at) if p else None))
        if not start or not end or end<=start: raise svc.ChangeError('Provide both planned dates, with end after start.')
        if start<now: raise svc.ChangeError('Cannot schedule or reschedule into the past.')
        if d.expected_downtime_minutes*60>(end-start).total_seconds(): raise svc.ChangeError('Expected downtime cannot exceed the implementation window.')
        changed=not p or start!=svc.utc(p.planned_start_at) or end!=svc.utc(p.planned_end_at)
        if action=='RESCHEDULE' and not changed: raise svc.ChangeError('Choose a different implementation window.')
        reason=svc.tidy(data.get('reason'),'Rescheduling reason',required=action=='RESCHEDULE' or bool(p and changed))
        acknowledge(t,d,actor,data,action,start,end)
        if p:
            p.schedule_status='SUPERSEDED'; p.superseded_at=now; db.session.flush()
        n=db.session.scalar(select(func.max(Revision.revision_number)).where(Revision.ticket_id==t.id)) or 0
        row=Revision(ticket_id=t.id,revision_number=n+1,planned_start_at=start,planned_end_at=end,
                     schedule_status='CONFIRMED',revision_reason=reason,created_by=actor.id,confirmed_by=actor.id,confirmed_at=now)
        db.session.add(row); db.session.flush(); d.current_schedule_revision_id=row.id
        status='ON_HOLD' if t.status=='ON_HOLD' else 'SCHEDULED'
        approval.transition(t,d,actor,status,('Rescheduled' if action=='RESCHEDULE' else 'Schedule confirmed')+
                            f': {svc.iso(start)} to {svc.iso(end)}'+(' — '+reason if reason else ''),'CHANGE_'+action,old)
    return svc.snapshot(t,d)

def calendar(view,anchor):
    if view not in ('week','month','list'): raise svc.ChangeError('Invalid calendar view.',400)
    try: day=date.fromisoformat(anchor) if anchor else datetime.now(svc.UK).date()
    except (ValueError,TypeError): raise svc.ChangeError('Invalid calendar date.',400)
    if not 1901<=day.year<=9998: raise svc.ChangeError('Invalid calendar year.',400)
    if view=='week':
        first=day-timedelta(days=day.weekday()); last=first+timedelta(days=7)
        prev=first-timedelta(days=7); nxt=last
    else:
        first=day.replace(day=1); last=first+timedelta(days=monthrange(day.year,day.month)[1])
        prev=(first-timedelta(days=1)).replace(day=1); nxt=last
    start=datetime.combine(first,datetime.min.time(),svc.UK).astimezone(timezone.utc)
    end=datetime.combine(last,datetime.min.time(),svc.UK).astimezone(timezone.utc)
    rows=[]
    q=select(Ticket,ChangeDetail,Revision).join(ChangeDetail,ChangeDetail.ticket_id==Ticket.id).join(
        Revision,Revision.id==ChangeDetail.current_schedule_revision_id).where(Ticket.ticket_type=='CHANGE_REQUEST',
            Revision.planned_start_at<end,Revision.planned_end_at>start).order_by(Revision.planned_start_at,Ticket.ticket_number)
    for t,d,r in db.session.execute(q):
        kind='Historical' if t.status in ('CLOSED','CANCELLED','ROLLED_BACK','REVIEW') else ('Active' if r.schedule_status=='CONFIRMED' and effective(t,d) in ('SCHEDULED','IN_PROGRESS') else 'Tentative')
        rows.append(dict(id=str(t.id),number=t.ticket_number,title=t.title,status=t.status,changeType=d.change_type,
                         kind=kind,start=svc.iso(r.planned_start_at),end=svc.iso(r.planned_end_at),
                         localStart=svc.utc(r.planned_start_at).astimezone(svc.UK).date().isoformat(),
                         localEnd=(svc.utc(r.planned_end_at)-timedelta(microseconds=1)).astimezone(svc.UK).date().isoformat()))
    return dict(view=view,anchor=day.isoformat(),first=first.isoformat(),last=(last-timedelta(days=1)).isoformat(),
                previous=prev.isoformat(),next=nxt.isoformat(),rows=rows,
                days=[(first+timedelta(days=i)).isoformat() for i in range((last-first).days)])
