"""Explicit implementation and review actions, under the Change transaction lock."""
from datetime import datetime, timezone, timedelta
from sqlalchemy import select, func
from ..extensions import db
from ..models import (Ticket, AppUser, UserTeam, ChangeDetail, ChangeScheduleRevision as Revision,
    ChangeExecution as Execution, ChangeImplementer as Implementer, ChangeClarification as Clarification, ChangeLink as Link)
from ..models.change_execution import OUTCOMES, RELATIONSHIPS
from ..account_security import active_eligible
from .permission_service import effective_permissions
from . import change_service as svc, change_approval_service as approval, change_scheduling_service as scheduling

ACTIONS=('START_IMPLEMENTATION','START_ROLLBACK','FINISH_ROLLBACK','COMPLETE_IMPLEMENTATION','SUBMIT_REVIEW',
         'RECOVER_REVIEW','REQUEST_CLARIFICATION','RESPOND_CLARIFICATION','RESOLVE_CLARIFICATION','CLOSE_CHANGE')
EDIT_LINK_STATES=('NEW','ASSESSMENT','APPROVED','SCHEDULED','ON_HOLD','IN_PROGRESS')
SUCCESS=('SUCCESSFUL','SUCCESSFUL_WITH_ISSUES')
FOLLOW_UP=('FAILED','ROLLED_BACK','SUCCESSFUL_WITH_ISSUES')
FIELDS={'completionSummary':'completion_summary','validationSummary':'validation_summary','actualDowntimeMinutes':'actual_downtime_minutes',
        'downtimeExplanation':'downtime_explanation','serviceDisruption':'service_disruption','planDeviated':'plan_deviated',
        'deviationExplanation':'deviation_explanation','followUpRequired':'follow_up_required','followUpDetails':'follow_up_details',
        'lessonsLearned':'lessons_learned'}

def now(): return datetime.now(timezone.utc)
def execution(t): return db.session.get(Execution,t.id)
def implementers(t):
    return list(db.session.scalars(select(Implementer).where(Implementer.ticket_id==t.id).order_by(Implementer.created_at,Implementer.id)))
def implementer_ids(t): return {x.user_id for x in implementers(t)}
def clarification_rows(t):
    return list(db.session.scalars(select(Clarification).where(Clarification.ticket_id==t.id).order_by(Clarification.requested_at,Clarification.id)))
def unresolved(t): return [x for x in clarification_rows(t) if x.state!='RESOLVED']
def reviewer(t,actor):
    return actor.id!=t.created_by and actor.id not in implementer_ids(t) and bool(effective_permissions(actor)&{approval.TECH,approval.BUS})
def reviewer_available(t):
    return any(reviewer(t,u) for u in db.session.scalars(select(AppUser).where(AppUser.is_active.is_(True))))
def assigned(t,actor): return actor.id==t.assignee_id and active_eligible(actor) and actor.role in ('ADMIN','AGENT')

def actions(t,d,actor):
    e=execution(t)
    if assigned(t,actor) and (t.status=='SCHEDULED' or (t.status=='APPROVED' and d.change_type=='EMERGENCY')) and not e:
        return ['START_IMPLEMENTATION']
    if not e: return []
    if t.status=='IN_PROGRESS' and assigned(t,actor):
        if e.rollback_start_at and not e.rollback_end_at: return ['FINISH_ROLLBACK']
        return ['COMPLETE_IMPLEMENTATION']+(['START_ROLLBACK'] if not e.rollback_start_at else [])
    if t.status=='ROLLED_BACK':
        if assigned(t,actor): return ['SUBMIT_REVIEW']
        u=db.session.get(AppUser,t.assignee_id)
        if actor.role=='ADMIN' and active_eligible(actor) and (not active_eligible(u) or u.role not in ('ADMIN','AGENT')):
            return ['RECOVER_REVIEW']
    if t.status=='REVIEW':
        if reviewer(t,actor): return ['REQUEST_CLARIFICATION','RESOLVE_CLARIFICATION','CLOSE_CHANGE']
        if actor.id in implementer_ids(t) and active_eligible(actor): return ['RESPOND_CLARIFICATION']
    return []

def links(t):
    return list(db.session.scalars(select(Link).where(Link.ticket_id==t.id).order_by(Link.created_at,Link.id)))

def visible(other,actor):
    if other.ticket_type=='CHANGE_REQUEST' or actor.role=='ADMIN' or actor.id in (other.created_by,other.assignee_id): return True
    return bool(db.session.scalar(
        select(UserTeam.user_id).where(UserTeam.user_id==actor.id,UserTeam.team_id==other.owning_team_id)))

def link_rows(t,actor):
    rows=[]
    for l in links(t):
        other=db.session.get(Ticket,l.related_ticket_id)
        can=visible(other,actor)
        rows.append(dict(id=str(l.id),relationship=l.relationship,ticketNumber=other.ticket_number,
            ticketId=str(other.id) if can else None,title=other.title if can else None,ticketType=other.ticket_type if can else None,restricted=not can))
    return rows

def may_link(t,actor,relationship=None):
    if t.status in EDIT_LINK_STATES: return svc.editor(t,actor) and actor.role in ('ADMIN','AGENT')
    return (t.status=='REVIEW' and actor.role in ('ADMIN','AGENT') and actor.id in implementer_ids(t) and bool(unresolved(t))
            and relationship not in ('DEPENDS_ON',))

def link_mutation(ticket_id,data,actor):
    svc.allowed(data,{'expectedVersion','relatedTicketNumber','relationship','removeLinkId'})
    t,d=svc.locked(ticket_id,data,actor,False,statuses=(*EDIT_LINK_STATES,'REVIEW'))
    if 'removeLinkId' in data:
        l=db.session.get(Link,svc.identifier(data['removeLinkId'],'link'))
        if not l or l.ticket_id!=t.id: raise svc.ChangeError('Link not found.',404)
        if t.status in ('REVIEW','IN_PROGRESS') or not may_link(t,actor,l.relationship): raise svc.ChangeError('Link removal is locked.',403)
        db.session.delete(l)
        other=db.session.get(Ticket,l.related_ticket_id)
        msg=f"Removed link to {other.ticket_number} ({l.relationship.replace('_',' ').title()})."
    else:
        rel=svc.choice(data.get('relationship'),RELATIONSHIPS,'relationship')
        if not may_link(t,actor,rel): raise svc.ChangeError('Link editing is not permitted.',403)
        if rel=='DEPENDS_ON' and t.status=='IN_PROGRESS': raise svc.ChangeError('Implementation dependency baseline is locked.',409)
        number=svc.tidy(data.get('relatedTicketNumber'),'Ticket number',20,True).upper()
        other=db.session.scalar(select(Ticket).where(Ticket.ticket_number==number))
        if not other or not visible(other,actor): raise svc.ChangeError('Related ticket not found or not accessible.',404)
        if other.id==t.id: raise svc.ChangeError('Cannot link a change to itself.')
        if rel in ('DEPENDS_ON','FOLLOW_UP_CHANGE') and other.ticket_type!='CHANGE_REQUEST': raise svc.ChangeError('This relationship requires a Change Request.')
        if rel=='DEPENDS_ON':
            stack=[other.id]; seen=set()
            while stack:
                x=stack.pop()
                if x==t.id: raise svc.ChangeError('Circular dependencies are not allowed.')
                if x in seen: continue
                seen.add(x)
                stack.extend(db.session.scalars(select(Link.related_ticket_id).where(Link.ticket_id==x,Link.relationship=='DEPENDS_ON')))
        if any(l.related_ticket_id==other.id and l.relationship==rel for l in links(t)): raise svc.ChangeError('Link already exists.',409)
        db.session.add(Link(ticket_id=t.id,related_ticket_id=other.id,relationship=rel,created_by=actor.id))
        msg=f'Linked {other.ticket_number} ({rel.replace("_"," ").title()}).'
    old=svc.snapshot(t,d)
    svc.touch(t,d); svc.audit(t,d,actor,'CHANGE_LINK_UPDATED',old,msg)
    return svc.snapshot(t,d)

def dependencies(t):
    rows=[]
    for l in links(t):
        if l.relationship!='DEPENDS_ON': continue
        other=db.session.get(Ticket,l.related_ticket_id); e=execution(other)
        if other.status=='CLOSED' and e and e.outcome in SUCCESS: continue
        rows.append(dict(ticketId=str(other.id),ticketNumber=other.ticket_number,title=other.title,status=other.status,
                         version=other.version,start=None,end=None,reasons=['Prerequisite has not closed successfully']))
    return rows

def shared_reasons(t,d,other,od):
    reasons=[]
    if t.owning_team_id==other.owning_team_id: reasons.append('Same owning team')
    if t.assignee_id==other.assignee_id: reasons.append('Same assignee')
    if d.environment_id==od.environment_id and scheduling.services(t.id)&scheduling.services(other.id): reasons.append('Same affected service and environment')
    return reasons

def start_conflicts(t,d,p,at):
    # Also consider active implementations without a confirmed window or overrunning.
    found={x['ticketId']:x for x in scheduling.conflicts(t,d,svc.utc(p.planned_start_at),svc.utc(p.planned_end_at))} if p else {}
    # Unscheduled emergencies check running and due within an estimated horizon (minimum one hour).
    horizon=at+timedelta(minutes=max(60,d.expected_downtime_minutes or 0))
    if p: horizon=max(horizon,svc.utc(p.planned_end_at))
    for other,od in db.session.execute(select(Ticket,ChangeDetail).join(ChangeDetail,ChangeDetail.ticket_id==Ticket.id).where(
        Ticket.id!=t.id,Ticket.status.in_(('SCHEDULED','IN_PROGRESS','ON_HOLD')))):
        r=svc.proposed(od)
        if other.status!='IN_PROGRESS':
            if scheduling.effective(other,od)!='SCHEDULED' or not r or r.schedule_status!='CONFIRMED' or not (svc.utc(r.planned_start_at)<horizon and svc.utc(r.planned_end_at)>at): continue
        reasons=shared_reasons(t,d,other,od)
        if reasons and str(other.id) not in found:
            found[str(other.id)]=dict(ticketId=str(other.id),ticketNumber=other.ticket_number,title=other.title,status=other.status,version=other.version,
                start=svc.iso(r.planned_start_at) if r else None,end=svc.iso(r.planned_end_at) if r else None,reasons=reasons)
    for dep in dependencies(t):
        if dep['ticketId'] in found: found[dep['ticketId']]['reasons']+=dep['reasons']
        else: found[dep['ticketId']]=dep
    return sorted(found.values(),key=lambda x:x['ticketId'])

def confirm_start(t,d,actor,data):
    scheduling.valid_approval(t)
    errors=svc.readiness(t,d)
    if errors: raise svc.ChangeError('Cannot start: '+' '.join(errors))
    p=svc.proposed(d); at=now()
    if d.change_type=='NORMAL' and (t.status!='SCHEDULED' or not p or p.schedule_status!='CONFIRMED'):
        raise svc.ChangeError('Normal Change requires a confirmed schedule.',409)
    if p and p.schedule_status not in ('PROPOSED','CONFIRMED'): raise svc.ChangeError('Invalid schedule baseline.',409)
    outside=bool(p and (at<svc.utc(p.planned_start_at) or at>svc.utc(p.planned_end_at)))
    reason=svc.tidy(data.get('reason'),'Early or late implementation reason',required=outside)
    found=start_conflicts(t,d,p,at)
    scheduling.acknowledge(t,d,actor,data,'START_IMPLEMENTATION',None,None,found=found)
    if p and p.schedule_status=='PROPOSED':
        p.schedule_status='SUPERSEDED'; p.superseded_at=at; db.session.flush()
        n=db.session.scalar(select(func.max(Revision.revision_number)).where(Revision.ticket_id==t.id))
        p=Revision(ticket_id=t.id,revision_number=n+1,planned_start_at=p.planned_start_at,planned_end_at=p.planned_end_at,
            schedule_status='CONFIRMED',revision_reason='Confirmed at Emergency implementation start',created_by=actor.id,confirmed_by=actor.id,confirmed_at=at)
        db.session.add(p); db.session.flush(); d.current_schedule_revision_id=p.id
    baseline=svc.snapshot(t,d)
    baseline['approvalCycleId']=str(approval.current(t).id)
    baseline['prerequisiteIds']=[str(l.related_ticket_id) for l in links(t) if l.relationship=='DEPENDS_ON']
    e=Execution(ticket_id=t.id,actual_start_at=at,started_by=actor.id,start_reason=reason,
                schedule_revision_id=p.id if p else None,baseline=baseline)
    db.session.add(e); db.session.flush()
    db.session.add(Implementer(ticket_id=t.id,user_id=actor.id,assigned_by=actor.id,reason='Implementation started'))
    return e

def boolean(data,key):
    if type(data.get(key)) is not bool: raise svc.ChangeError(key+' requires Yes or No.')
    return data[key]

def completion(t,e,data,actor):
    outcome=svc.choice(data.get('outcome'),OUTCOMES,'implementation outcome')
    if e.rollback_start_at and not e.rollback_end_at: raise svc.ChangeError('Finish rollback before completing implementation.')
    if e.rollback_result:
        wanted='ROLLED_BACK' if e.rollback_result=='SUCCESSFUL' else 'FAILED'
        if outcome!=wanted: raise svc.ChangeError('Rollback result requires outcome '+wanted.replace('_',' ').title()+'.')
    elif outcome=='ROLLED_BACK': raise svc.ChangeError('Record a successful rollback first.')
    elif outcome=='FAILED': raise svc.ChangeError('Record a rollback attempt and result (including Not Possible) first.')
    at=svc.utc(e.rollback_end_at) if e.rollback_end_at else now()
    downtime=data.get('actualDowntimeMinutes')
    if type(downtime) is not int or not 0<=downtime<=2147483647: raise svc.ChangeError('Actual downtime must be a non-negative whole number.')
    disruption=boolean(data,'serviceDisruption'); deviated=boolean(data,'planDeviated'); follow=boolean(data,'followUpRequired')
    e.completion_summary=svc.tidy(data.get('completionSummary'),'Implementation summary',required=True)
    e.validation_summary=svc.tidy(data.get('validationSummary'),'Validation results',required=True)
    e.actual_downtime_minutes=downtime
    e.downtime_explanation=svc.tidy(data.get('downtimeExplanation'),'Downtime explanation',required=downtime*60>(at-svc.utc(e.actual_start_at)).total_seconds())
    e.service_disruption=disruption; e.plan_deviated=deviated
    e.deviation_explanation=svc.tidy(data.get('deviationExplanation'),'Plan deviation explanation',required=deviated)
    e.follow_up_required=follow
    e.follow_up_details=svc.tidy(data.get('followUpDetails'),'Follow-up details',required=follow or outcome in FOLLOW_UP)
    e.lessons_learned=svc.tidy(data.get('lessonsLearned'),'Lessons learned',required=outcome in ('FAILED','ROLLED_BACK'))
    e.outcome=outcome; e.actual_end_at=at; e.completion_team_id=e.completion_team_id or t.owning_team_id; e.completed_by=actor.id

def closure_errors(t,e):
    errors=[]
    if unresolved(t): errors.append('All clarification requests must be resolved.')
    related=[(l,db.session.get(Ticket,l.related_ticket_id)) for l in links(t)]
    if e.outcome=='FAILED' and e.service_disruption and not any(other.ticket_type=='INCIDENT' for l,other in related):
        errors.append('Link an Incident for the failed change causing service disruption.')
    if e.follow_up_required and not any(l.relationship in ('RELATED_TO','FOLLOW_UP_CHANGE') for l,other in related):
        errors.append('Link the identified follow-up work.')
    return errors

def workflow(ticket_id,data,actor):
    action=data.get('action')
    if action not in ACTIONS: return scheduling.workflow(ticket_id,data,actor)
    svc.allowed(data,{'expectedVersion','action','reason','conflictToken','rollbackResult','outcome','clarificationId',
         'reviewSummary','reviewFindings','reviewRecommendations',*FIELDS})
    t,d=svc.locked(ticket_id,data,actor,False,statuses=('APPROVED','SCHEDULED','IN_PROGRESS','ROLLED_BACK','REVIEW'))
    actor=db.session.scalar(select(AppUser).where(AppUser.id==actor.id).with_for_update().execution_options(populate_existing=True))
    if action not in actions(t,d,actor): raise svc.ChangeError('Implementation or review action is not authorised in this status.',403)
    old=svc.snapshot(t,d); e=execution(t); status=t.status
    if action=='START_IMPLEMENTATION':
        e=confirm_start(t,d,actor,data); status='IN_PROGRESS'
        msg='Implementation started'+(' — '+e.start_reason if e.start_reason else '')
    elif action=='START_ROLLBACK':
        e.rollback_reason=svc.tidy(data.get('reason'),'Rollback reason',required=True)
        e.rollback_start_at=now(); e.rollback_started_by=actor.id; msg='Rollback started — '+e.rollback_reason
    elif action=='FINISH_ROLLBACK':
        e.rollback_result=svc.choice(data.get('rollbackResult'),('SUCCESSFUL','FAILED','NOT_POSSIBLE'),'rollback result')
        e.rollback_summary=svc.tidy(data.get('reason'),'Rollback explanation',required=True)
        e.rollback_end_at=now(); e.actual_end_at=e.rollback_end_at; e.completion_team_id=t.owning_team_id; msg='Rollback finished: '+e.rollback_result+' — '+e.rollback_summary
    elif action=='COMPLETE_IMPLEMENTATION':
        completion(t,e,data,actor); status='ROLLED_BACK' if e.outcome=='ROLLED_BACK' else 'REVIEW'
        msg='Implementation completed: '+e.outcome.replace('_',' ').title()
    elif action in ('SUBMIT_REVIEW','RECOVER_REVIEW'):
        if not e.actual_end_at or not e.outcome or not e.completion_summary or e.actual_downtime_minutes is None:
            raise svc.ChangeError('Complete implementation data before submitting to review.')
        reason=svc.tidy(data.get('reason'),'Recovery reason',required=action=='RECOVER_REVIEW')
        status='REVIEW'; msg='Submitted rolled back change for review'+(' — '+reason if reason else '')
    elif action=='REQUEST_CLARIFICATION':
        question=svc.tidy(data.get('reason'),'Clarification request',required=True)
        db.session.add(Clarification(ticket_id=t.id,requested_by=actor.id,question=question)); msg='Clarification requested — '+question
    elif action in ('RESPOND_CLARIFICATION','RESOLVE_CLARIFICATION'):
        item=db.session.get(Clarification,svc.identifier(data.get('clarificationId'),'clarification'))
        if not item or item.ticket_id!=t.id: raise svc.ChangeError('Clarification not found.',404)
        reason=svc.tidy(data.get('reason'),'Clarification response or resolution',required=True)
        if action=='RESPOND_CLARIFICATION' and item.state=='AWAITING_RESPONSE':
            item.state='RESPONDED'; item.responded_by=actor.id; item.response=reason; item.responded_at=now(); msg='Clarification responded — '+reason
        elif action=='RESOLVE_CLARIFICATION' and item.state=='RESPONDED':
            item.state='RESOLVED'; item.resolved_by=actor.id; item.resolution=reason; item.resolved_at=now(); msg='Clarification resolved — '+reason
        else: raise svc.ChangeError('Clarification action unavailable.',409)
    else:
        errors=closure_errors(t,e)
        if errors: raise svc.ChangeError('Cannot close: '+' '.join(errors))
        e.review_summary=svc.tidy(data.get('reviewSummary'),'Review summary',required=True)
        e.review_findings=svc.tidy(data.get('reviewFindings'),'Review findings',required=True)
        e.review_recommendations=svc.tidy(data.get('reviewRecommendations'),'Review recommendations')
        e.reviewer_id=actor.id; e.reviewed_at=t.closed_at=now(); status='CLOSED'; msg='Review completed and change closed — '+e.review_summary
    approval.transition(t,d,actor,status,msg,'CHANGE_'+action,old)
    return svc.snapshot(t,d)

def handover(t,d,actor,u,reason):
    if not u: raise svc.ChangeError('Implementation must retain an active assignee.')
    if u.id in {a.approver_id for a in approval.decisions(approval.current(t)) if a.decision=='APPROVED'}:
        raise svc.ChangeError('Cannot assign to a user whose approval remains valid.')
    reason=svc.tidy(reason,'Handover reason',required=True)
    db.session.add(Implementer(ticket_id=t.id,user_id=u.id,assigned_by=actor.id,reason=reason))
    return reason

def execution_snapshot(t):
    e=execution(t)
    if not e: return None
    def timestamp(v): return svc.utc(v).astimezone(svc.UK).isoformat(timespec='seconds') if v else None
    out={k:getattr(e,v) for k,v in FIELDS.items()}
    out.update(outcome=e.outcome,baseline=e.baseline,scheduleRevisionId=str(e.schedule_revision_id) if e.schedule_revision_id else None,
        actualStartAt=timestamp(e.actual_start_at),actualEndAt=timestamp(e.actual_end_at),startedBy=str(e.started_by),startReason=e.start_reason,
        completedBy=str(e.completed_by) if e.completed_by else None,completionTeamId=str(e.completion_team_id) if e.completion_team_id else None,
        rollbackStartAt=timestamp(e.rollback_start_at),rollbackEndAt=timestamp(e.rollback_end_at),rollbackReason=e.rollback_reason,
        rollbackResult=e.rollback_result,rollbackSummary=e.rollback_summary,reviewerId=str(e.reviewer_id) if e.reviewer_id else None,
        reviewedAt=timestamp(e.reviewed_at),reviewSummary=e.review_summary,reviewFindings=e.review_findings,reviewRecommendations=e.review_recommendations)
    end=svc.utc(e.actual_end_at) if e.actual_end_at else now()
    out['durationMinutes']=round((end-svc.utc(e.actual_start_at)).total_seconds()/60,2)
    out['rollbackMinutes']=round(((svc.utc(e.rollback_end_at) if e.rollback_end_at else now())-svc.utc(e.rollback_start_at)).total_seconds()/60,2) if e.rollback_start_at else None
    p=db.session.get(Revision,e.schedule_revision_id) if e.schedule_revision_id else None
    out['startVarianceMinutes']=round((svc.utc(e.actual_start_at)-svc.utc(p.planned_start_at)).total_seconds()/60,2) if p else None
    out['overdue']=bool(p and not e.actual_end_at and now()>svc.utc(p.planned_end_at))
    return out

def context(t,actor):
    e=execution(t)
    p=svc.proposed(db.session.get(ChangeDetail,t.id))
    timing_warning=None
    if p and not e:
        if now()<svc.utc(p.planned_start_at): timing_warning='Starting now is before the planned window. A reason is required.'
        elif now()>svc.utc(p.planned_end_at): timing_warning='The planned window has ended. A late start reason is required.'
    return dict(timingWarning=timing_warning,record=execution_snapshot(t),implementers=[dict(userId=str(x.user_id),assignedBy=str(x.assigned_by),reason=x.reason,createdAt=svc.iso(x.created_at)) for x in implementers(t)] if e else [],
        clarifications=[dict(id=str(x.id),state=x.state,question=x.question,requestedBy=str(x.requested_by),requestedAt=svc.iso(x.requested_at),
           response=x.response,respondedBy=str(x.responded_by) if x.responded_by else None,respondedAt=svc.iso(x.responded_at),
           resolution=x.resolution,resolvedBy=str(x.resolved_by) if x.resolved_by else None,resolvedAt=svc.iso(x.resolved_at)) for x in clarification_rows(t)] if e else [],
        blockers=closure_errors(t,e) if e and t.status=='REVIEW' else [],
        reviewerAvailable=reviewer_available(t) if t.status=='REVIEW' else True,
        links=link_rows(t,actor),mayLink=may_link(t,actor),mayRemoveLink=t.status not in ('IN_PROGRESS','REVIEW') and may_link(t,actor))
