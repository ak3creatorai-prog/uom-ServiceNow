"""Shared approval workflow. All writes run under the parent ticket lock."""
from datetime import datetime,timezone
from sqlalchemy import select,func
from ..extensions import db
from ..models import AppUser, UserPermission, ChangeApprovalCycle as Cycle, ChangeApprovalDecision as Decision, Ticket, ChangeDetail, TicketStatusHistory
from ..models.change_approval import ACTIVE
from ..account_security import active_eligible
from .permission_service import effective_permissions
from . import change_service as svc

TECH='CHANGE_TECHNICAL_APPROVER'
BUS='CHANGE_BUSINESS_APPROVER'
PRE_IMPLEMENTATION=('PENDING_APPROVAL','APPROVED','SCHEDULED','ON_HOLD')

def current(t):
    return db.session.scalar(select(Cycle).where(Cycle.ticket_id==t.id,Cycle.state.in_(ACTIVE)))

def decisions(c):
    return list(db.session.scalars(select(Decision).where(Decision.cycle_id==c.id).order_by(Decision.decided_at,Decision.stage))) if c else []

def pool(t,assignee_id=None):
    exclude={t.created_by,assignee_id if assignee_id is not None else t.assignee_id}
    codes={TECH:set(),BUS:set()}
    for u,code in db.session.execute(select(AppUser,UserPermission.permission_code).join(UserPermission,UserPermission.user_id==AppUser.id)):
        if u.id not in exclude and active_eligible(u) and u.role in ('ADMIN','AGENT') and code in codes:
            codes[code].add(u.id)
    return codes

def path_errors(t,c=None,assignee_id=None):
    p=pool(t,assignee_id)
    approved=[a.approver_id for a in decisions(c) if a.decision=='APPROVED']
    if c and c.state=='PENDING_BUSINESS':
        return [] if p[BUS]-set(approved) else ['No independent eligible Business Approver is available.']
    if not p[TECH] or not p[BUS]:
        return [msg for key,msg in ((TECH,'No eligible Technical Approver is available.'),(BUS,'No eligible Business Approver is available.')) if not p[key]]
    if not any(a!=b for a in p[TECH] for b in p[BUS]):
        return ['Two different eligible Technical and Business Approvers are required.']
    return []

def eligible_stage(t,c,actor):
    if not c or t.status!='PENDING_APPROVAL' or actor.id in (t.created_by,t.assignee_id):
        return None
    stage={'PENDING_TECHNICAL':'TECHNICAL','PENDING_BUSINESS':'BUSINESS'}.get(c.state)
    if not stage or actor.id in {a.approver_id for a in decisions(c)}:
        return None
    return stage if (TECH if stage=='TECHNICAL' else BUS) in effective_permissions(actor) else None

def close_cycle(c,state,actor,reason):
    if c:
        c.state=state
        c.ended_at=datetime.now(timezone.utc)
        c.ended_by=actor.id
        c.end_reason=reason

def transition(t,d,actor,status,reason,action,old):
    previous=t.status
    t.status=status
    if status!='ON_HOLD': d.hold_previous_status=None; d.hold_reason=None
    if previous!=status:
        db.session.add(TicketStatusHistory(ticket_id=t.id,from_status=previous,to_status=status,actor_id=actor.id,reason=reason))
    svc.touch(t,d)
    svc.audit(t,d,actor,action,old,reason)

def invalidate_type(t,d,actor,old):
    c=current(t)
    if not c or c.state!='APPROVED':
        raise svc.ChangeError('Valid approval cycle not found.',409)
    reason='Change type changed after approval; reassessment and reapproval required.'
    close_cycle(c,'INVALIDATED',actor,reason)
    from .change_scheduling_service import release_to_proposal
    release_to_proposal(t,d,actor,reason)
    transition(t,d,actor,'ASSESSMENT',reason,'CHANGE_TYPE_REASSESSMENT',old)

def validate_assignment(t,person):
    from .change_scheduling_service import effective
    d=db.session.get(ChangeDetail,t.id)
    if effective(t,d) not in ('PENDING_APPROVAL','APPROVED','SCHEDULED'):
        return
    if person is None:
        raise svc.ChangeError('An active assignee is required after submission.')
    c=current(t)
    if not c:
        raise svc.ChangeError('Approval cycle not found.',409)
    if person.id in {a.approver_id for a in decisions(c) if a.decision=='APPROVED'}:
        raise svc.ChangeError('Cannot assign to a user whose approval remains valid.')
    if t.status=='PENDING_APPROVAL':
        errors=path_errors(t,c,person.id)
        if errors:
            raise svc.ChangeError('Reassignment blocked: '+' '.join(errors))

def actions(t,actor):
    c=current(t) if t.status in PRE_IMPLEMENTATION else None
    staff=actor.role in ('ADMIN','AGENT')
    editor=staff and svc.editor(t,actor)
    result=[]
    if t.status=='NEW' and editor: result.append('START_ASSESSMENT')
    if t.status=='ASSESSMENT' and editor: result.append('SUBMIT_APPROVAL')
    if t.status=='PENDING_APPROVAL' and c:
        if editor: result.append('WITHDRAW_APPROVAL')
        if eligible_stage(t,c,actor): result.extend(('APPROVE','REJECT'))
    if c and staff and actor.id in {a.approver_id for a in decisions(c) if a.decision=='APPROVED'}:
        result.append('REVOKE_APPROVAL')
    if actor.role=='ADMIN' and t.status in ('NEW','ASSESSMENT',*PRE_IMPLEMENTATION): result.append('CANCEL')
    return result

def workflow(ticket_id,data,actor):
    svc.allowed(data,{'expectedVersion','action','reason'})
    action=data.get('action')
    if action=='START_ASSESSMENT':
        return svc.action(ticket_id,data,actor)
    t,d=svc.locked(ticket_id,data,actor,False,statuses=('NEW','ASSESSMENT',*PRE_IMPLEMENTATION))
    c=current(t)
    if action not in actions(t,actor):
        if action in ('APPROVE','REJECT','REVOKE_APPROVAL','WITHDRAW_APPROVAL','SUBMIT_APPROVAL','CANCEL') and (
            (action=='CANCEL' and actor.role!='ADMIN') or
            (action in ('SUBMIT_APPROVAL','WITHDRAW_APPROVAL') and not svc.editor(t,actor)) or
            (action in ('APPROVE','REJECT') and t.status=='PENDING_APPROVAL') or
            (action=='REVOKE_APPROVAL' and c)):
            raise svc.ChangeError('You are not authorised for this approval action.',403)
        raise svc.ChangeError('Action unavailable for this status.',409)
    old=svc.snapshot(t,d)
    if action=='SUBMIT_APPROVAL':
        errors=svc.readiness(t,d)+path_errors(t)
        if errors: raise svc.ChangeError('Cannot submit: '+' '.join(errors))
        if c: raise svc.ChangeError('An approval cycle is already active.',409)
        n=db.session.scalar(select(func.max(Cycle.cycle_number)).where(Cycle.ticket_id==t.id)) or 0
        db.session.add(Cycle(ticket_id=t.id,cycle_number=n+1,state='PENDING_TECHNICAL',submitted_by=actor.id,submitted_snapshot=old))
        transition(t,d,actor,'PENDING_APPROVAL','Submitted for Technical approval.','CHANGE_SUBMITTED_APPROVAL',old)
    elif action in ('APPROVE','REJECT'):
        # Serialize permission removal/deactivation against the decision itself.
        actor=db.session.scalar(select(AppUser).where(AppUser.id==actor.id).with_for_update().execution_options(populate_existing=True))
        stage=eligible_stage(t,c,actor)
        if not stage: raise svc.ChangeError('Approval permission is no longer available.',403)
        reason=svc.tidy(data.get('reason'),'Approval comments',required=True)
        if action=='APPROVE':
            errors=svc.readiness(t,d)
            if errors: raise svc.ChangeError('Approval blocked: '+' '.join(errors))
        if action=='APPROVE' and stage=='TECHNICAL' and not (pool(t)[BUS]-{actor.id}):
            raise svc.ChangeError('No different eligible Business Approver is available.')
        db.session.add(Decision(cycle_id=c.id,stage=stage,decision='APPROVED' if action=='APPROVE' else 'REJECTED',
            approver_id=actor.id,approver_name=actor.display_name,comments=reason,snapshot=old))
        if action=='REJECT':
            close_cycle(c,'REJECTED',actor,reason)
            status='ASSESSMENT'
        elif stage=='TECHNICAL':
            c.state='PENDING_BUSINESS'; status='PENDING_APPROVAL'
        else:
            c.state='APPROVED'; c.approved_at=datetime.now(timezone.utc); status='APPROVED'
        transition(t,d,actor,status,f'{stage.title()} approval: {action.lower()} — {reason}',f'CHANGE_{stage}_{action}',old)
    else:
        reason=svc.tidy(data.get('reason'),'Reason',required=True)
        state={'WITHDRAW_APPROVAL':'WITHDRAWN','REVOKE_APPROVAL':'REVOKED','CANCEL':'CANCELLED'}[action]
        close_cycle(c,state,actor,reason)
        status='CANCELLED' if action=='CANCEL' else 'ASSESSMENT'
        p=svc.proposed(d)
        if status=='CANCELLED':
            t.cancelled_at=datetime.now(timezone.utc)
            if p: p.schedule_status='RELEASED'; p.superseded_at=t.cancelled_at
        elif p and p.schedule_status=='CONFIRMED':
            # Later scheduling phase will reconfirm the retained proposed dates.
            p.schedule_status='RELEASED'; p.superseded_at=datetime.now(timezone.utc)
            # Keep immutable old revision and create a fresh tentative one.
            db.session.flush()
            from ..models import ChangeScheduleRevision
            n=db.session.scalar(select(func.max(ChangeScheduleRevision.revision_number)).where(ChangeScheduleRevision.ticket_id==t.id))
            proposed=ChangeScheduleRevision(ticket_id=t.id,revision_number=n+1,planned_start_at=p.planned_start_at,
                       planned_end_at=p.planned_end_at,revision_reason='Approval invalidated: '+reason,created_by=actor.id)
            db.session.add(proposed); db.session.flush(); d.current_schedule_revision_id=proposed.id
        transition(t,d,actor,status,f'{state.title()}: {reason}','CHANGE_'+action,old)
    return svc.snapshot(t,d)

def history(t):
    rows=db.session.scalars(select(Cycle).where(Cycle.ticket_id==t.id).order_by(Cycle.cycle_number.desc()))
    return [dict(id=str(c.id),number=c.cycle_number,state=c.state,submittedBy=str(c.submitted_by),submittedAt=svc.iso(c.submitted_at),
                 submittedSnapshot=c.submitted_snapshot,approvedAt=svc.iso(c.approved_at),endedAt=svc.iso(c.ended_at),
                 endedBy=str(c.ended_by) if c.ended_by else None,endReason=c.end_reason,
                 decisions=[dict(stage=a.stage,decision=a.decision,approverId=str(a.approver_id),approverName=a.approver_name,
                    comments=a.comments,decidedAt=svc.iso(a.decided_at),snapshot=a.snapshot) for a in decisions(c)]) for c in rows]

def queue(actor):
    rows=[]
    for t,d,c in db.session.execute(select(Ticket,ChangeDetail,Cycle).join(ChangeDetail,ChangeDetail.ticket_id==Ticket.id)
        .join(Cycle,Cycle.ticket_id==Ticket.id).where(Ticket.ticket_type=='CHANGE_REQUEST',Ticket.status=='PENDING_APPROVAL',
                                                    Cycle.state.in_(('PENDING_TECHNICAL','PENDING_BUSINESS')))):
        stage=eligible_stage(t,c,actor)
        if stage:
            rows.append(dict(id=str(t.id),ticketNumber=t.ticket_number,title=t.title,changeType=d.change_type,priority=t.priority_code,
                stage=stage,submittedAt=svc.iso(c.submitted_at),submittedEpoch=svc.utc(c.submitted_at).timestamp()))
    return sorted(rows,key=lambda r:(r['changeType']!='EMERGENCY',svc.PRIORITIES.index(r['priority']),r['submittedEpoch'],r['id']))
