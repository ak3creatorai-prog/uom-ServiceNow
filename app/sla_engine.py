"""Incident-only business-time SLA engine. No background scheduler required."""
from datetime import datetime, timedelta, timezone, time
from zoneinfo import ZoneInfo
import holidays
from sqlalchemy import select
from .extensions import db
from .models.sla import IncidentSlaCycle, IncidentSlaPause, IncidentSlaEvent, SlaPolicy, BusinessHoliday
from .models.base import utcnow

LONDON = ZoneInfo("Europe/London")
TARGETS = {"P1": (15, 240), "P2": (60, 480), "P3": (240, 1440), "P4": (480, 4320)}
PAUSE_STATUSES = {"PENDING_INFORMATION", "ON_HOLD"}

def _aware(dt):
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)

def business_seconds(start, end):
    """Count UK business seconds, 09:00–17:00 London, excluding England/Wales holidays."""
    start, end = _aware(start), _aware(end)
    if end <= start:
        return 0
    a, b = start.astimezone(LONDON), end.astimezone(LONDON)
    uk = holidays.country_holidays("GB", subdiv="ENG", years=range(a.year, b.year+1))
    extra = {r.holiday_date for r in db.session.execute(select(BusinessHoliday).where(
        BusinessHoliday.region == "ENGLAND_WALES", BusinessHoliday.holiday_date >= a.date(),
        BusinessHoliday.holiday_date <= b.date())).scalars()}
    total = 0
    day = a.date()
    while day <= b.date():
        if day.weekday() < 5 and day not in uk and day not in extra:
            opening = datetime.combine(day, time(9), LONDON).astimezone(timezone.utc)
            closing = datetime.combine(day, time(17), LONDON).astimezone(timezone.utc)
            total += max(0, int((min(end, closing)-max(start, opening)).total_seconds()))
        day += timedelta(days=1)
    return total

def _targets(priority):
    # Existing policies may override defaults; do not require policy seeding.
    policy = db.session.execute(select(SlaPolicy).where(SlaPolicy.priority_code == priority,
                                                       SlaPolicy.is_active.is_(True))).scalar_one_or_none()
    return (policy.response_minutes, policy.resolution_minutes) if policy else TARGETS[priority]

def cycles(ticket):
    return db.session.execute(select(IncidentSlaCycle).where(IncidentSlaCycle.ticket_id == ticket.id)
        .order_by(IncidentSlaCycle.cycle_number, IncidentSlaCycle.sla_type)).scalars().all()

def initialize(ticket):
    if ticket.ticket_type != "INCIDENT":
        return
    if cycles(ticket):
        return
    response, resolution = _targets(ticket.priority_code)
    for kind, minutes in (("RESPONSE", response), ("RESOLUTION", resolution)):
        db.session.add(IncidentSlaCycle(ticket_id=ticket.id, sla_type=kind, cycle_number=1,
            target_minutes=minutes, state="ACTIVE", started_at=ticket.created_at,
            owning_team_snapshot_id=ticket.owning_team_id))
    db.session.flush()
    if ticket.status in PAUSE_STATUSES:
        for cycle in cycles(ticket):
            cycle.state = "PAUSED"
            db.session.add(IncidentSlaPause(cycle_id=cycle.id, started_at=ticket.created_at,
                                            reason="Initial state pause"))

def _elapsed(cycle, now):
    end = cycle.completed_at or (cycle.provisionally_resolved_at if cycle.state == "PROVISIONAL" else None) or now
    total = business_seconds(cycle.started_at, end)
    pauses = db.session.execute(select(IncidentSlaPause).where(IncidentSlaPause.cycle_id == cycle.id)).scalars().all()
    for pause in pauses:
        stop = min(_aware(pause.ended_at or end), _aware(end))
        total -= business_seconds(pause.started_at, stop)
    return max(0, total)

def _close_pause(cycle, at):
    pauses = db.session.execute(select(IncidentSlaPause).where(
        IncidentSlaPause.cycle_id == cycle.id, IncidentSlaPause.ended_at.is_(None))).scalars().all()
    for pause in pauses:
        pause.ended_at = at

def _pause(cycle, at, reason):
    if cycle.state != "PAUSED":
        db.session.add(IncidentSlaPause(cycle_id=cycle.id, started_at=at, reason=reason))
        cycle.state = "PAUSED"

def _emit_thresholds(cycle, at):
    elapsed = _elapsed(cycle, at)
    cycle.elapsed_seconds = elapsed
    for percent in (75, 100):
        if elapsed >= cycle.target_minutes * 60 * percent / 100:
            key = f"sla:{cycle.id}:{percent}"
            if not db.session.execute(select(IncidentSlaEvent.id).where(IncidentSlaEvent.event_key == key)).first():
                db.session.add(IncidentSlaEvent(cycle_id=cycle.id, event_type="WARNING" if percent == 75 else "BREACH",
                                                threshold_percent=percent, event_at=at, event_key=key))

def transition(ticket, previous, target, action, at=None):
    """Call inside same transaction as ticket workflow update."""
    if ticket.ticket_type != "INCIDENT":
        return
    at = at or utcnow()
    initialize(ticket)
    current = [c for c in cycles(ticket) if c.state not in ("COMPLETED", "SUPERSEDED", "CANCELLED")]
    if action == "reopen":
        for c in current:
            _close_pause(c, at)
            _emit_thresholds(c, at)
            c.state = "SUPERSEDED"
            c.completed_at = at
        number = max(c.cycle_number for c in cycles(ticket)) + 1
        response, resolution = _targets(ticket.priority_code)
        for kind, minutes in (("RESPONSE", response), ("RESOLUTION", resolution)):
            db.session.add(IncidentSlaCycle(ticket_id=ticket.id, sla_type=kind,
                cycle_number=number, target_minutes=minutes,
                state="COMPLETED" if kind == "RESPONSE" else "ACTIVE", started_at=at,
                completed_at=at if kind == "RESPONSE" else None,
                owning_team_snapshot_id=ticket.owning_team_id))
        return
    for c in current:
        if c.state == "PROVISIONAL" and action == "reject_review":
            # Exclude time waiting in Resolved/Review, then resume same cycle.
            _close_pause(c, at)
            c.provisionally_resolved_at = None
            c.state = "ACTIVE"
        elif target in PAUSE_STATUSES:
            _pause(c, at, f"Status: {target}")
        elif previous in PAUSE_STATUSES and target not in PAUSE_STATUSES:
            _close_pause(c, at)
            c.state = "ACTIVE"
        if c.sla_type == "RESPONSE" and target == "IN_PROGRESS" and c.state not in ("COMPLETED", "SUPERSEDED"):
            _close_pause(c, at)
            c.state = "COMPLETED"
            c.completed_at = at
        elif c.sla_type == "RESOLUTION" and action == "resolve":
            _close_pause(c, at)
            c.state = "PROVISIONAL"
            c.provisionally_resolved_at = at
            db.session.add(IncidentSlaPause(cycle_id=c.id, started_at=at, reason="Awaiting review"))
        elif c.sla_type == "RESOLUTION" and action == "approve_review":
            _close_pause(c, at)
            c.state = "COMPLETED"
            c.completed_at = c.provisionally_resolved_at or at
        elif action == "cancel":
            _close_pause(c, at)
            c.state = "CANCELLED"
            c.completed_at = at
        _emit_thresholds(c, at)

def snapshot(ticket, at=None):
    if ticket.ticket_type != "INCIDENT":
        return []
    at = at or utcnow()
    data = []
    for c in cycles(ticket):
        elapsed = _elapsed(c, at)
        target = c.target_minutes * 60
        percent = round(100 * elapsed / target, 1)
        data.append({"kind": c.sla_type, "cycle": c.cycle_number, "state": c.state,
                     "elapsed": elapsed, "target": target, "percent": percent,
                     "warning": percent >= 75, "breached": percent >= 100})
    return data
