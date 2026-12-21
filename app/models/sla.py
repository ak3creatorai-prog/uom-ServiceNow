from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, UniqueConstraint, Index
from sqlalchemy.dialects.postgresql import UUID
from app.extensions import db
from .base import SCHEMA, uid, utcnow

class SlaPolicy(db.Model):
    __tablename__ = "sla_policies"
    __table_args__ = (CheckConstraint("priority_code IN ('P1','P2','P3','P4')", name="ck_sla_priority"),
        CheckConstraint("response_minutes > 0 AND resolution_minutes > 0", name="ck_sla_targets"), {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    priority_code = db.Column(db.String(20), nullable=False, unique=True)
    response_minutes = db.Column(db.Integer, nullable=False)
    resolution_minutes = db.Column(db.Integer, nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

class BusinessHoliday(db.Model):
    __tablename__ = "business_holidays"
    __table_args__ = {"schema": SCHEMA}
    holiday_date = db.Column(db.Date, primary_key=True)
    holiday_name = db.Column(db.String(150), nullable=False)
    region = db.Column(db.String(40), nullable=False, default="ENGLAND_WALES")

class IncidentSlaCycle(db.Model):
    __tablename__ = "incident_sla_cycles"
    __table_args__ = (ForeignKeyConstraint(["ticket_id", "ticket_type"], [f"{SCHEMA}.tickets.id", f"{SCHEMA}.tickets.ticket_type"], name="fk_sla_incident_ticket"),
        CheckConstraint("ticket_type = 'INCIDENT'", name="ck_sla_incident_only"),
        CheckConstraint("sla_type IN ('RESPONSE','RESOLUTION')", name="ck_sla_type"),
        CheckConstraint("state IN ('ACTIVE','PAUSED','PROVISIONAL','COMPLETED','SUPERSEDED','CANCELLED')", name="ck_sla_state"),
        CheckConstraint("cycle_number > 0 AND target_minutes > 0 AND elapsed_seconds >= 0", name="ck_sla_positive"),
        UniqueConstraint("ticket_id", "sla_type", "cycle_number", name="uq_sla_ticket_type_cycle"),
        Index("ix_sla_state_started", "state", "started_at"), {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_id = db.Column(UUID(as_uuid=True), nullable=False)
    ticket_type = db.Column(db.String(20), nullable=False, default="INCIDENT")
    sla_type = db.Column(db.String(20), nullable=False)
    cycle_number = db.Column(db.Integer, nullable=False)
    target_minutes = db.Column(db.Integer, nullable=False)
    elapsed_seconds = db.Column(db.BigInteger, nullable=False, default=0)
    state = db.Column(db.String(20), nullable=False, default="ACTIVE")
    started_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    provisionally_resolved_at = db.Column(db.DateTime(timezone=True))
    completed_at = db.Column(db.DateTime(timezone=True))
    owning_team_snapshot_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.teams.id", ondelete="RESTRICT"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

class IncidentSlaPause(db.Model):
    __tablename__ = "incident_sla_pauses"
    __table_args__ = {"schema": SCHEMA}
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    cycle_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.incident_sla_cycles.id", ondelete="RESTRICT"), nullable=False)
    started_at = db.Column(db.DateTime(timezone=True), nullable=False)
    ended_at = db.Column(db.DateTime(timezone=True))
    reason = db.Column(db.Text)

class IncidentSlaEvent(db.Model):
    __tablename__ = "incident_sla_events"
    __table_args__ = {"schema": SCHEMA}
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    cycle_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.incident_sla_cycles.id", ondelete="RESTRICT"), nullable=False)
    event_type = db.Column(db.String(40), nullable=False)
    threshold_percent = db.Column(db.Integer)
    event_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    event_key = db.Column(db.String(200), nullable=False, unique=True)
