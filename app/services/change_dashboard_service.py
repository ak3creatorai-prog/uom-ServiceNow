"""Read-only Change workspace metrics and permission-scoped work queues.

The same SQL predicates drive KPI totals and their drill-down listings. The
execution's immutable schedule revision is used for historical timing metrics.
"""
from datetime import datetime, timezone

from sqlalchemy import and_, func, or_, select, true

from ..extensions import db
from ..models import (Ticket, Team, ChangeDetail, ChangeApprovalCycle as Cycle,
                      ChangeExecution as Execution, ChangeScheduleRevision as Revision,
                      ChangeClarification as Clarification, ChangeImplementer as Implementer)
from ..account_security import active_eligible
from . import change_service as svc, change_approval_service as approval, change_execution_service as execution

METRICS = {
    'total': 'All changes',
    'open': 'Open changes',
    'technical': 'Pending Technical approval',
    'business': 'Pending Business approval',
    'approved': 'Approved',
    'scheduled': 'Scheduled',
    'in_progress': 'In progress',
    'review': 'Review',
    'emergency': 'Emergency changes',
    'high_risk': 'High / Critical risk',
    'implemented': 'Completed implementation activity',
    'closed_implemented': 'Closed implemented changes',
    'successful': 'Successful closed changes',
    'scheduled_started': 'Started with confirmed schedule',
    'on_time': 'On-time starts',
    'overrun': 'Implementation overruns',
    'missed': 'Missed implementation windows',
    'upcoming': 'Upcoming confirmed changes',
    'failed': 'Failed implementations',
    'rolled_back': 'Rolled back implementations',
    'rollback_attempted': 'Rollback attempts',
    'closed_rollback_attempted': 'Closed changes with rollback attempt',
    'rollback_successful': 'Successful rollback attempts',
    'rollback_failed': 'Failed rollback attempts',
    'rollback_not_possible': 'Rollback not possible',
}

def scope_condition(actor, scope):
    return or_(Ticket.created_by == actor.id, Ticket.assignee_id == actor.id) if scope == 'my' else true()

def base_query(actor, scope):
    return select(Ticket).join(ChangeDetail, ChangeDetail.ticket_id == Ticket.id).where(
        Ticket.ticket_type == 'CHANGE_REQUEST', scope_condition(actor, scope))

def _executed(*criteria):
    return select(Execution.ticket_id).where(Execution.ticket_id == Ticket.id, *criteria).exists()

def _locked_schedule(*criteria):
    return (select(Execution.ticket_id).join(Revision, and_(
        Revision.id == Execution.schedule_revision_id, Revision.ticket_id == Execution.ticket_id))
        .where(Execution.ticket_id == Ticket.id, *criteria).exists())

def _confirmed_schedule(*criteria):
    return select(Revision.id).where(Revision.id == ChangeDetail.current_schedule_revision_id,
        Revision.ticket_id == Ticket.id, Revision.schedule_status == 'CONFIRMED', *criteria).exists()

def metric_condition(metric, now):
    closed_implemented = and_(Ticket.status == 'CLOSED', _executed(
        Execution.actual_end_at.is_not(None), Execution.outcome.not_in(('NOT_IMPLEMENTED',))))
    predicates = {
        'total': true(),
        'open': Ticket.status.not_in(('CLOSED', 'CANCELLED')),
        'technical': and_(Ticket.status == 'PENDING_APPROVAL', select(Cycle.id).where(
            Cycle.ticket_id == Ticket.id, Cycle.state == 'PENDING_TECHNICAL').exists()),
        'business': and_(Ticket.status == 'PENDING_APPROVAL', select(Cycle.id).where(
            Cycle.ticket_id == Ticket.id, Cycle.state == 'PENDING_BUSINESS').exists()),
        'approved': Ticket.status == 'APPROVED',
        'scheduled': Ticket.status == 'SCHEDULED',
        'in_progress': Ticket.status == 'IN_PROGRESS',
        'review': Ticket.status == 'REVIEW',
        'emergency': ChangeDetail.change_type == 'EMERGENCY',
        'high_risk': ChangeDetail.overall_risk.in_(('HIGH', 'CRITICAL')),
        'implemented': _executed(Execution.actual_end_at.is_not(None)),
        'closed_implemented': closed_implemented,
        'successful': and_(closed_implemented, _executed(Execution.outcome.in_(execution.SUCCESS))),
        'scheduled_started': _locked_schedule(),
        'on_time': _locked_schedule(Execution.actual_start_at <= Revision.planned_start_at),
        'overrun': _locked_schedule(or_(Execution.actual_end_at > Revision.planned_end_at,
            and_(Execution.actual_end_at.is_(None), now > Revision.planned_end_at))),
        'missed': and_(Ticket.status == 'SCHEDULED', ~_executed(), _confirmed_schedule(Revision.planned_end_at < now)),
        'upcoming': and_(Ticket.status == 'SCHEDULED', _confirmed_schedule(Revision.planned_start_at >= now)),
        'failed': _executed(Execution.actual_end_at.is_not(None), Execution.outcome == 'FAILED'),
        'rolled_back': _executed(Execution.actual_end_at.is_not(None), Execution.outcome == 'ROLLED_BACK'),
        'rollback_attempted': _executed(Execution.rollback_start_at.is_not(None)),
        'closed_rollback_attempted': and_(closed_implemented, _executed(Execution.rollback_start_at.is_not(None))),
        'rollback_successful': _executed(Execution.rollback_result == 'SUCCESSFUL'),
        'rollback_failed': _executed(Execution.rollback_result == 'FAILED'),
        'rollback_not_possible': _executed(Execution.rollback_result == 'NOT_POSSIBLE'),
    }
    return predicates.get(metric, true())

def _distribution(query, column, null_label=None):
    rows = db.session.execute(query.with_only_columns(column, func.count(Ticket.id)).group_by(column)).all()
    return [dict(label=label or null_label, count=count) for label, count in sorted(rows, key=lambda row: str(row[0]))]

def dashboard(actor, scope, now=None):
    now = now or datetime.now(timezone.utc)
    query = base_query(actor, scope)
    # Aggregate all predicates in one query (one row per change).
    totals = db.session.execute(query.with_only_columns(*[
        func.count(Ticket.id).filter(metric_condition(key, now)).label(key) for key in METRICS
    ])).mappings().one()
    counts = dict(totals)
    outcome_query = query.join(Execution, Execution.ticket_id == Ticket.id).where(Execution.actual_end_at.is_not(None))
    upcoming = db.session.execute(query.join(Revision, and_(Revision.id == ChangeDetail.current_schedule_revision_id,
            Revision.ticket_id == Ticket.id)).where(Ticket.status == 'SCHEDULED',
            Revision.schedule_status == 'CONFIRMED', Revision.planned_start_at >= now)
        .with_only_columns(Ticket, Revision).order_by(Revision.planned_start_at, Ticket.id).limit(10)).all()
    return dict(counts=counts, success_rate=percent(counts['successful'], counts['closed_implemented']),
        on_time_rate=percent(counts['on_time'], counts['scheduled_started']),
        rollback_rate=percent(counts['closed_rollback_attempted'], counts['closed_implemented']),
        charts=[('Status', _distribution(query, Ticket.status)),
                ('Change type', _distribution(query, ChangeDetail.change_type)),
                ('Overall risk', _distribution(query, ChangeDetail.overall_risk, 'NOT_ASSESSED')),
                ('Implementation outcomes', _distribution(outcome_query, Execution.outcome, 'NOT_RECORDED')),
                ('Completed implementation by team', _distribution(outcome_query.join(Team, Team.id == Execution.completion_team_id), Team.name))],
        upcoming=[dict(id=str(t.id), number=t.ticket_number, title=t.title, start=svc.iso(r.planned_start_at),
                       end=svc.iso(r.planned_end_at)) for t,r in upcoming])

def percent(numerator, denominator):
    return round(100 * numerator / denominator, 1) if denominator else None

def summary(t, d):
    return dict(id=str(t.id), ticketNumber=t.ticket_number, title=t.title,
                changeType=d.change_type, priority=t.priority_code, status=t.status)

def review_queue(actor):
    rows = []
    for t,d,e in db.session.execute(select(Ticket, ChangeDetail, Execution)
            .join(ChangeDetail, ChangeDetail.ticket_id == Ticket.id)
            .join(Execution, Execution.ticket_id == Ticket.id)
            .where(Ticket.status == 'REVIEW', Ticket.ticket_type == 'CHANGE_REQUEST')
            .order_by(Execution.actual_end_at, Ticket.id)):
        if execution.reviewer(t, actor):
            outstanding = execution.unresolved(t)
            rows.append(summary(t,d) | dict(completedAt=svc.iso(e.actual_end_at),
                outcome=e.outcome, unresolved=len(outstanding),
                awaitingResponse=sum(c.state == 'AWAITING_RESPONSE' for c in outstanding)))
    return sorted(rows, key=lambda r: (r['changeType'] != 'EMERGENCY', svc.PRIORITIES.index(r['priority'])))

def clarification_queue(actor):
    if not active_eligible(actor):
        return dict(pending=[], history=[])
    recorded = select(Implementer.ticket_id).where(Implementer.user_id == actor.id)
    query = (select(Ticket, ChangeDetail, Clarification)
        .join(ChangeDetail, ChangeDetail.ticket_id == Ticket.id)
        .join(Clarification, Clarification.ticket_id == Ticket.id)
        .where(Ticket.ticket_type == 'CHANGE_REQUEST', Ticket.id.in_(recorded))
        .order_by(Clarification.requested_at.desc(), Clarification.id.desc()))
    pending, history = [], []
    for t,d,c in db.session.execute(query):
        row = summary(t,d) | dict(clarificationId=str(c.id), state=c.state, question=c.question,
            requestedAt=svc.iso(c.requested_at), response=c.response, respondedAt=svc.iso(c.responded_at),
            resolvedAt=svc.iso(c.resolved_at))
        if c.state == 'AWAITING_RESPONSE' and t.status == 'REVIEW' and actor.role in ('ADMIN','AGENT'):
            pending.append(row)
        elif c.state in ('RESPONDED','RESOLVED'):
            history.append(row)
    return dict(pending=pending, history=history)
