"""Proposed windows collected during assessment; confirmation is a later phase."""
from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
from app.extensions import db
from .base import SCHEMA, uid, utcnow


class ChangeScheduleRevision(db.Model):
    __tablename__ = 'change_schedule_revisions'
    __table_args__ = (
        UniqueConstraint('ticket_id', 'revision_number', name='uq_change_schedule_revision'),
        UniqueConstraint('id', 'ticket_id', name='uq_change_schedule_id_ticket'),
        CheckConstraint("revision_number > 0 AND planned_end_at > planned_start_at", name='ck_change_schedule_window'),
        CheckConstraint("schedule_status IN ('PROPOSED','CONFIRMED','SUPERSEDED','RELEASED')", name='ck_change_schedule_status'),
        Index('uq_change_schedule_current', 'ticket_id', unique=True,
              postgresql_where=db.text("schedule_status IN ('PROPOSED','CONFIRMED')"),
              sqlite_where=db.text("schedule_status IN ('PROPOSED','CONFIRMED')")),
        {'schema': SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_id = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.change_details.ticket_id', ondelete='RESTRICT'), nullable=False)
    revision_number = db.Column(db.Integer, nullable=False)
    planned_start_at = db.Column(db.DateTime(timezone=True), nullable=False)
    planned_end_at = db.Column(db.DateTime(timezone=True), nullable=False)
    schedule_status = db.Column(db.String(20), nullable=False, default='PROPOSED')
    revision_reason = db.Column(db.Text)
    created_by = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.app_users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    confirmed_by = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.app_users.id', ondelete='RESTRICT'))
    confirmed_at = db.Column(db.DateTime(timezone=True))
    superseded_at = db.Column(db.DateTime(timezone=True))


class ChangeActionRequest(db.Model):
    __tablename__ = 'change_action_requests'
    __table_args__ = (
        UniqueConstraint('actor_id','action_name','idempotency_key', name='uq_change_action_request'),
        {'schema': SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    actor_id = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.app_users.id', ondelete='RESTRICT'), nullable=False)
    ticket_id = db.Column(UUID(as_uuid=True), ForeignKey(f'{SCHEMA}.change_details.ticket_id', ondelete='RESTRICT'))
    action_name = db.Column(db.String(60), nullable=False)
    idempotency_key = db.Column(db.String(100), nullable=False)
    request_hash = db.Column(db.String(64), nullable=False)
    result_ticket_version = db.Column(db.Integer)
    response_status = db.Column(db.Integer)
    response_payload = db.Column(db.JSON().with_variant(JSONB, 'postgresql'))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)

class ChangeScheduleAcknowledgement(db.Model):
    """Append-only record of exactly which conflicts were acknowledged."""
    __tablename__='change_schedule_acknowledgements'
    __table_args__=({'schema': SCHEMA},)
    id=db.Column(UUID(as_uuid=True),primary_key=True,default=uid)
    ticket_id=db.Column(UUID(as_uuid=True),ForeignKey(f'{SCHEMA}.change_details.ticket_id',ondelete='RESTRICT'),nullable=False)
    actor_id=db.Column(UUID(as_uuid=True),ForeignKey(f'{SCHEMA}.app_users.id',ondelete='RESTRICT'),nullable=False)
    action_name=db.Column(db.String(40),nullable=False)
    ticket_version=db.Column(db.Integer,nullable=False)
    conflicts=db.Column(db.JSON().with_variant(JSONB,'postgresql'),nullable=False)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)
