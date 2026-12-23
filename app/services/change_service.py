"""Change Request draft lifecycle, assessment, and server-controlled risk."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo
from sqlalchemy import select, update, func
from ..extensions import db
from ..ticket_numbers import format_ticket_number
from ..account_security import active_eligible, utc
from ..models import (Ticket, TicketCategory, TicketSubcategory, TicketNumberCounter, AppUser, Team,
                      ChangeDetail, ChangeEnvironment, ChangeService, ChangeAffectedService,
                      ChangeScheduleRevision, ChangeActionRequest, TicketAuditLog, TicketComment,
                      TicketStatusHistory, TicketAssignmentHistory, TicketTeamHistory)

DRAFT = ('NEW','ASSESSMENT')
TYPES = ('NORMAL','EMERGENCY')
PRIORITIES = ('CRITICAL','HIGH','MEDIUM','LOW')
LEVELS = ('LOW','MEDIUM','HIGH')
RISK_LEVELS = ('LOW','MEDIUM','HIGH','CRITICAL')
UK = ZoneInfo('Europe/London')
CORE = {'title':'title','description':'description','priority':'priority_code','categoryId':'category_id',
        'subcategoryId':'subcategory_id','environmentId':'environment_id','changeType':'change_type'}
ASSESS = {'businessJustification':'business_justification','implementationPlan':'implementation_plan',
          'testPlan':'test_plan','rollbackPlan':'rollback_plan','rollbackCriteria':'rollback_criteria',
          'riskMitigationPlan':'risk_mitigation_plan','communicationPlan':'communication_plan',
          'assessmentNotes':'assessment_notes','technicalRisk':'technical_risk','businessImpact':'business_impact',
          'implementationComplexity':'implementation_complexity','expectedDowntimeMinutes':'expected_downtime_minutes'}


class ChangeError(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def tidy(value, label, limit=10000, required=False):
    if value is None and not required:
        return None
    if not isinstance(value,str) or len(value.strip())>limit or (required and not value.strip()):
        raise ChangeError(f'{label} is required and must be at most {limit} characters.' if required else f'{label} must be at most {limit} characters.')
    return value.strip() or None


def identifier(value, label, required=True):
    if value in (None,'') and not required:
        return None
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise ChangeError(f'Invalid {label}.')


def choice(value, choices, label, optional=False):
    if optional and value in ('',None):
        return None
    if value not in choices:
        raise ChangeError(f'Invalid {label}.')
    return value


def allowed(data, keys):
    if not isinstance(data,dict) or not set(data)<=set(keys):
        raise ChangeError('Unsupported or invalid request fields.',400)


def risk(technical, impact):
    if not technical or not impact:
        return None
    return ('LOW','LOW','MEDIUM','HIGH','CRITICAL')[LEVELS.index(technical)+LEVELS.index(impact)]


def editor(ticket, actor):
    return actor.role=='ADMIN' or (actor.role=='AGENT' and actor.id in (ticket.created_by,ticket.assignee_id))


def staff(actor):
    if actor.role not in ('ADMIN','AGENT'):
        raise ChangeError('Permission denied.',403)


def record(ticket_id, lock=False):
    q=select(Ticket).where(Ticket.id==ticket_id,Ticket.ticket_type=='CHANGE_REQUEST')
    if lock:
        q=q.with_for_update()
    ticket=db.session.scalar(q)
    detail=db.session.get(ChangeDetail,ticket_id) if ticket else None
    if not ticket or not detail:
        raise ChangeError('Change not found.',404)
    return ticket,detail


def locked(ticket_id, data, actor, require_editor=True, statuses=DRAFT):
    staff(actor)
    from .change_scheduling_service import serialize_mutations
    serialize_mutations()
    t,d=record(ticket_id,True)
    version=data.get('expectedVersion')
    if type(version) is not int or version!=t.version:
        raise ChangeError('Record changed. Refresh before retrying.',409)
    if t.status not in statuses:
        raise ChangeError('Action unavailable for the current Change status.',409)
    if require_editor and not editor(t,actor):
        raise ChangeError('Permission denied.',403)
    return t,d


def lookup(model,value,label,old=None,required=True):
    key=identifier(value,label,required)
    if key is None:
        return None
    obj=db.session.get(model,key)
    if not obj or (key!=old and not obj.is_active):
        raise ChangeError(f'Select a valid active {label}.')
    return obj


def assignee(value):
    key=identifier(value,'assignee',False)
    if key is None:
        return None
    row=db.session.scalar(select(AppUser).where(AppUser.id==key).with_for_update().execution_options(populate_existing=True))
    if not active_eligible(row) or row.role not in ('ADMIN','AGENT'):
        raise ChangeError('Select an active, eligible assignee.')
    return row


def core_values(data,t=None,d=None):
    defaults={'priority':'MEDIUM','changeType':'NORMAL','subcategoryId':None}
    values={}
    for key,attr in CORE.items():
        current=getattr(d if key in ('changeType','environmentId') else t,attr,None)
        values[key]=data.get(key,current if t else defaults.get(key))
    for key in ('title','description'):
        values[key]=tidy(values[key],key,250 if key=='title' else 10000,True)
    values['priority']=choice(values['priority'],PRIORITIES,'priority')
    values['changeType']=choice(values['changeType'],TYPES,'change type')
    cat=lookup(TicketCategory,values['categoryId'],'Change category',t.category_id if t else None)
    if cat.ticket_type!='CHANGE_REQUEST':
        raise ChangeError('Select a Change Request category.')
    sub=lookup(TicketSubcategory,values['subcategoryId'],'subcategory',t.subcategory_id if t else None,False)
    if sub and (sub.category_id!=cat.id or (not cat.is_active and (not t or sub.id!=t.subcategory_id))):
        raise ChangeError('Subcategory must belong to an eligible selected category.')
    env=lookup(ChangeEnvironment,values['environmentId'],'environment',d.environment_id if d else None)
    values.update(categoryId=cat.id,subcategoryId=sub.id if sub else None,environmentId=env.id)
    return values


def apply_core(t,d,values):
    for key,attr in CORE.items():
        setattr(d if key in ('environmentId','changeType') else t,attr,values[key])


def proposed(d):
    return db.session.get(ChangeScheduleRevision,d.current_schedule_revision_id) if d.current_schedule_revision_id else None


def iso(value):
    return utc(value).astimezone(UK).isoformat(timespec='minutes') if value else None


def snapshot(t,d):
    payload={'id':str(t.id),'ticketNumber':t.ticket_number,'status':t.status,'version':t.version,
             'owningTeamId':str(t.owning_team_id),'assigneeId':str(t.assignee_id) if t.assignee_id else None,
             'createdBy':str(t.created_by),'createdAt':iso(t.created_at)}
    for key,attr in CORE.items():
        v=getattr(d if key in ('environmentId','changeType') else t, attr)
        payload[key]=str(v) if isinstance(v,UUID) else v
    for key,attr in ASSESS.items():
        payload[key]=getattr(d,attr)
    p=proposed(d)
    payload.update(holdPreviousStatus=d.hold_previous_status,holdReason=d.hold_reason,scheduleStatus=p.schedule_status if p else None,overallRisk=d.overall_risk,affectedServiceIds=sorted(str(s) for s in db.session.scalars(
        select(ChangeAffectedService.service_id).where(ChangeAffectedService.ticket_id==t.id))),
        plannedStartAt=iso(p.planned_start_at) if p else None, plannedEndAt=iso(p.planned_end_at) if p else None)
    if t.status in ('IN_PROGRESS','ROLLED_BACK','REVIEW','CLOSED'):
        from .change_execution_service import execution_snapshot
        e=execution_snapshot(t)
        if e:
            payload['implementation']={k:v for k,v in e.items() if k not in ('baseline','durationMinutes','rollbackMinutes','overdue','startVarianceMinutes')}
    return payload


def activity(t,actor,message):
    db.session.add(TicketComment(ticket_id=t.id,author_id=actor.id,comment_text='[System activity] '+message))


def audit(t,d,actor,action,old,message):
    db.session.flush()
    new=snapshot(t,d)
    if old is not None:
        changed={k:v for k,v in new.items() if old.get(k)!=v}
        before={k:old.get(k) for k in changed}
    else:
        changed,before=new,None
    db.session.add(TicketAuditLog(ticket_id=t.id,actor_id=actor.id,action=action,old_values=before,new_values=changed))
    activity(t,actor,message)


def touch(t,d):
    t.version+=1
    t.updated_at=d.updated_at=datetime.now(timezone.utc)


def create(data,actor,key):
    staff(actor)
    allowed(data,set(CORE)|{'owningTeamId','assigneeId'})
    if not isinstance(key,str) or not 1<=len(key)<=100:
        raise ChangeError('An Idempotency-Key is required.',400)
    digest=hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    # Serialize create requests for the same actor using an existing stable row.
    ids={actor.id}
    if data.get('assigneeId'):
        ids.add(identifier(data['assigneeId'],'assignee'))
    db.session.scalars(select(AppUser.id).where(AppUser.id.in_(ids)).order_by(AppUser.id).with_for_update()).all()
    prior=db.session.scalar(select(ChangeActionRequest).where(ChangeActionRequest.actor_id==actor.id,
        ChangeActionRequest.action_name=='CREATE',ChangeActionRequest.idempotency_key==key))
    if prior:
        if prior.request_hash!=digest:
            raise ChangeError('Creation key already used with different data.',409)
        return prior.response_payload, True
    vals=core_values(data)
    team=lookup(Team,data.get('owningTeamId'),'owning team')
    person=assignee(data.get('assigneeId'))
    number=db.session.scalar(update(TicketNumberCounter).where(TicketNumberCounter.ticket_type=='CHANGE_REQUEST')
                             .values(last_number=TicketNumberCounter.last_number+1).returning(TicketNumberCounter.last_number))
    if number is None:
        raise ChangeError('CHG counter missing. Apply database migration.',409)
    t=Ticket(ticket_number=format_ticket_number('CHANGE_REQUEST', number),ticket_type='CHANGE_REQUEST',status='NEW',created_by=actor.id,
             owning_team_id=team.id,assignee_id=person.id if person else None)
    d=ChangeDetail()
    apply_core(t,d,vals)
    db.session.add(t); db.session.flush()
    d.ticket_id=t.id
    db.session.add(d); db.session.flush()
    db.session.add(TicketStatusHistory(ticket_id=t.id,to_status='NEW',actor_id=actor.id,reason='Change created'))
    db.session.add(TicketTeamHistory(ticket_id=t.id,new_team_id=team.id,actor_id=actor.id))
    if person:
        db.session.add(TicketAssignmentHistory(ticket_id=t.id,new_assignee_id=person.id,actor_id=actor.id))
    audit(t,d,actor,'CHANGE_CREATED',None,'Change created')
    out=snapshot(t,d)
    db.session.add(ChangeActionRequest(actor_id=actor.id,ticket_id=t.id,action_name='CREATE',idempotency_key=key,
        request_hash=digest,result_ticket_version=t.version,response_status=201,response_payload=out,
        expires_at=datetime.now(timezone.utc)+timedelta(days=7)))
    return out,False


def edit(ticket_id,data,actor):
    allowed(data,set(CORE)|{'expectedVersion','conflictToken'})
    t,d=locked(ticket_id,data,actor,statuses=(*DRAFT,'APPROVED','SCHEDULED','ON_HOLD'))
    old=snapshot(t,d)
    apply_core(t,d,core_values(data,t,d))
    from .change_scheduling_service import effective,check_reserved_edit
    approved=effective(t,d) in ('APPROVED','SCHEDULED')
    if approved and old['changeType']!=d.change_type:
        from .change_approval_service import invalidate_type
        invalidate_type(t,d,actor,old)
    else:
        check_reserved_edit(t,d,actor,data,'EDIT_CORE')
        touch(t,d); audit(t,d,actor,'CHANGE_POST_APPROVAL_EDIT' if approved else 'CHANGE_EDITED',old,'Post-approval details edited; approvals retained' if approved else 'Change details updated')
    return snapshot(t,d)


def uk_timestamp(value):
    if value in (None,''):
        return None
    try:
        parsed=datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.second or parsed.microsecond:
            raise ValueError()
        local=parsed.astimezone(UK)
        if local.replace(tzinfo=None)!=parsed.replace(tzinfo=None) or local.utcoffset()!=parsed.utcoffset():
            raise ValueError()
        return parsed.astimezone(timezone.utc)
    except (ValueError,TypeError,OverflowError):
        raise ChangeError('Use a valid UK local date and time including the offset (+00:00 or +01:00).')


def schedule_update(d,t,actor,start,end,reason):
    current=proposed(d)
    if current and start==utc(current.planned_start_at) and end==utc(current.planned_end_at):
        return
    if current:
        if not reason:
            raise ChangeError('Provide a reason for changing or clearing proposed dates.')
        if current.schedule_status!='PROPOSED':
            raise ChangeError('Confirmed schedule cannot be edited in assessment.',409)
        current.schedule_status='SUPERSEDED'
        current.superseded_at=datetime.now(timezone.utc)
        db.session.flush()
        d.current_schedule_revision_id=None
    if start:
        n=db.session.scalar(select(func.max(ChangeScheduleRevision.revision_number)).where(ChangeScheduleRevision.ticket_id==t.id)) or 0
        row=ChangeScheduleRevision(ticket_id=t.id,revision_number=n+1,planned_start_at=start,planned_end_at=end,
                                   revision_reason=reason,created_by=actor.id)
        db.session.add(row); db.session.flush()
        d.current_schedule_revision_id=row.id


def assessment(ticket_id,data,actor):
    allowed(data,set(ASSESS)|{'expectedVersion','affectedServiceIds','plannedStartAt','plannedEndAt','scheduleReason','conflictToken'})
    t,d=locked(ticket_id,data,actor,statuses=('ASSESSMENT','APPROVED','SCHEDULED','ON_HOLD'))
    from .change_scheduling_service import effective,check_reserved_edit
    if effective(t,d) not in ('ASSESSMENT','APPROVED','SCHEDULED'):
        raise ChangeError('Start Assessment first.',409)
    old=snapshot(t,d)
    for key,attr in ASSESS.items():
        if key not in data: continue
        value=data[key]
        if key in ('technicalRisk','businessImpact','implementationComplexity'):
            value=choice(value,LEVELS,key,True)
        elif key=='expectedDowntimeMinutes':
            if value in (None,''): value=None
            elif type(value) is not int or not 0<=value<=2147483647:
                raise ChangeError('Expected downtime must be a non-negative whole number.')
        else: value=tidy(value,key)
        setattr(d,attr,value)
    d.overall_risk=risk(d.technical_risk,d.business_impact)
    if 'affectedServiceIds' in data:
        ids=data['affectedServiceIds']
        if not isinstance(ids,list) or len(ids)>1000:
            raise ChangeError('Select affected services as a list.')
        chosen={identifier(v,'service') for v in ids}
        existing={s.service_id:s for s in db.session.scalars(select(ChangeAffectedService).where(ChangeAffectedService.ticket_id==t.id))}
        for key in chosen-existing.keys():
            lookup(ChangeService,key,'service')
            db.session.add(ChangeAffectedService(ticket_id=t.id,service_id=key,added_by=actor.id))
        for key in existing.keys()-chosen:
            db.session.delete(existing[key])
    p=proposed(d)
    start=uk_timestamp(data.get('plannedStartAt',iso(p.planned_start_at) if p else None))
    end=uk_timestamp(data.get('plannedEndAt',iso(p.planned_end_at) if p else None))
    if bool(start)!=bool(end) or (start and end<=start):
        raise ChangeError('Provide both planned dates, with end after start.')
    if start and d.expected_downtime_minutes is not None and d.expected_downtime_minutes*60>(end-start).total_seconds():
        raise ChangeError('Expected downtime cannot exceed the proposed implementation window.')
    reason=tidy(data.get('scheduleReason'),'schedule reason')
    schedule_update(d,t,actor,start,end,reason)
    approved=effective(t,d) in ('APPROVED','SCHEDULED')
    if approved:
        errors=readiness(t,d)
        if errors: raise ChangeError('Approved changes must retain complete assessment: '+' '.join(errors))
    check_reserved_edit(t,d,actor,data,'EDIT_ASSESSMENT')
    touch(t,d); audit(t,d,actor,'CHANGE_POST_APPROVAL_ASSESSMENT' if approved else 'CHANGE_ASSESSMENT_SAVED',old,('Post-approval assessment edited; approvals retained' if approved else 'Assessment updated')+(' — schedule reason: '+reason if reason else ''))
    return snapshot(t,d)


def readiness(t,d):
    errors=[]
    for field in ('business_justification','technical_risk','business_impact','implementation_complexity',
                  'implementation_plan','test_plan','rollback_plan','rollback_criteria','expected_downtime_minutes'):
        if getattr(d,field) is None: errors.append(field.replace('_',' ').title()+' is required.')
    assigned=db.session.get(AppUser,t.assignee_id) if t.assignee_id else None
    if not active_eligible(assigned) or assigned.role not in ('ADMIN','AGENT'):
        errors.append('Select an active eligible assignee.')
    if not db.session.scalar(select(ChangeAffectedService.service_id).where(ChangeAffectedService.ticket_id==t.id).limit(1)):
        errors.append('Select at least one affected service.')
    if d.expected_downtime_minutes and not d.communication_plan:
        errors.append('Communication plan is required for downtime.')
    if d.overall_risk in ('HIGH','CRITICAL') and not d.risk_mitigation_plan:
        errors.append('Risk mitigation plan is required for High or Critical risk.')
    if d.change_type=='NORMAL' and not proposed(d):
        errors.append('Proposed implementation dates are required for Normal Change.')
    return errors


def assign(ticket_id,data,actor):
    allowed(data,{'expectedVersion','assigneeId','conflictToken','handoverReason'})
    t,d=locked(ticket_id,data,actor,False,statuses=(*DRAFT,'PENDING_APPROVAL','APPROVED','SCHEDULED','ON_HOLD','IN_PROGRESS')); old=snapshot(t,d)
    if 'assigneeId' not in data: raise ChangeError('Assignee field is required.')
    u=assignee(data.get('assigneeId'))
    from .change_approval_service import validate_assignment
    if (u.id if u else None)!=t.assignee_id: validate_assignment(t,u)
    previous=t.assignee_id; t.assignee_id=u.id if u else None
    if previous!=t.assignee_id:
        handover_reason=None
        if t.status=='IN_PROGRESS':
            from .change_execution_service import handover
            handover_reason=handover(t,d,actor,u,data.get('handoverReason'))
        from .change_scheduling_service import check_reserved_edit
        check_reserved_edit(t,d,actor,data,'REASSIGN')
        db.session.add(TicketAssignmentHistory(ticket_id=t.id,old_assignee_id=previous,new_assignee_id=t.assignee_id,actor_id=actor.id))
        touch(t,d); audit(t,d,actor,'CHANGE_ASSIGNED',old,'Assigned to '+(u.display_name if u else 'Unassigned')+(' — handover: '+handover_reason if handover_reason else ''))
    return snapshot(t,d)


def transfer(ticket_id,data,actor):
    allowed(data,{'expectedVersion','owningTeamId','conflictToken'})
    if actor.role!='ADMIN': raise ChangeError('Permission denied.',403)
    t,d=locked(ticket_id,data,actor,statuses=(*DRAFT,'PENDING_APPROVAL','APPROVED','SCHEDULED','ON_HOLD','IN_PROGRESS')); old=snapshot(t,d)
    team=lookup(Team,data.get('owningTeamId'),'owning team')
    if team.id!=t.owning_team_id:
        db.session.add(TicketTeamHistory(ticket_id=t.id,old_team_id=t.owning_team_id,new_team_id=team.id,actor_id=actor.id))
        t.owning_team_id=team.id
        from .change_scheduling_service import check_reserved_edit
        check_reserved_edit(t,d,actor,data,'TRANSFER_TEAM')
        touch(t,d); audit(t,d,actor,'CHANGE_TEAM_TRANSFERRED',old,'Owning team changed to '+team.name)
    return snapshot(t,d)


def action(ticket_id,data,actor):
    allowed(data,{'expectedVersion','action','reason'})
    t,d=locked(ticket_id,data,actor); old=snapshot(t,d)
    previous=t.status
    if data.get('action')=='START_ASSESSMENT' and previous=='NEW':
        t.status='ASSESSMENT'; reason='Assessment started'
    elif data.get('action')=='CANCEL':
        if actor.role!='ADMIN': raise ChangeError('Permission denied.',403)
        reason=tidy(data.get('reason'),'Cancellation reason',required=True); t.status='CANCELLED'
        t.cancelled_at=datetime.now(timezone.utc)
        p=proposed(d)
        if p:
            p.schedule_status='RELEASED'; p.superseded_at=t.cancelled_at
    else:
        raise ChangeError('Action unavailable for this status or role.',409)
    db.session.add(TicketStatusHistory(ticket_id=t.id,from_status=previous,to_status=t.status,actor_id=actor.id,reason=reason))
    touch(t,d); audit(t,d,actor,'CHANGE_'+data['action'],old,reason)
    return snapshot(t,d)


def comment(ticket_id,data,actor):
    allowed(data,{'expectedVersion','commentText'})
    t,d=locked(ticket_id,data,actor,False,statuses=(*DRAFT,'PENDING_APPROVAL','APPROVED','SCHEDULED','ON_HOLD','IN_PROGRESS','ROLLED_BACK','REVIEW'))
    value=tidy(data.get('commentText'),'Comment',required=True)
    if value.startswith('[System activity] '): raise ChangeError('Reserved system activity prefix.')
    db.session.add(TicketComment(ticket_id=t.id,author_id=actor.id,comment_text=value))
    touch(t,d)
    return snapshot(t,d)
