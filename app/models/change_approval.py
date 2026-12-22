"""Approval cycles and immutable decision records."""
from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, Index, text
from sqlalchemy.dialects.postgresql import UUID, JSONB
from app.extensions import db
from .base import SCHEMA, uid, utcnow

ACTIVE = ('PENDING_TECHNICAL','PENDING_BUSINESS','APPROVED')
CYCLE_CHECK = "state IN ('PENDING_TECHNICAL','PENDING_BUSINESS','APPROVED','REJECTED','WITHDRAWN','REVOKED','CANCELLED','INVALIDATED')"
CURRENT = "state IN ('PENDING_TECHNICAL','PENDING_BUSINESS','APPROVED')"

class ChangeApprovalCycle(db.Model):
    __tablename__ = 'change_approval_cycles'
    __table_args__ = (
        UniqueConstraint('ticket_id','cycle_number',name='uq_change_approval_cycle'),
        CheckConstraint('cycle_number > 0',name='ck_change_approval_cycle_number'),
        CheckConstraint(CYCLE_CHECK,name='ck_change_approval_cycle_state'),
        Index('uq_change_approval_current','ticket_id',unique=True,postgresql_where=text(CURRENT),sqlite_where=text(CURRENT)),
        {'schema': SCHEMA})
    id = db.Column(UUID(as_uuid=True),primary_key=True,default=uid)
    ticket_id = db.Column(UUID(as_uuid=True),ForeignKey(f'{SCHEMA}.change_details.ticket_id',ondelete='RESTRICT'),nullable=False)
    cycle_number = db.Column(db.Integer,nullable=False)
    state = db.Column(db.String(24),nullable=False)
    submitted_by = db.Column(UUID(as_uuid=True),ForeignKey(f'{SCHEMA}.app_users.id',ondelete='RESTRICT'),nullable=False)
    submitted_at = db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)
    submitted_snapshot = db.Column(db.JSON().with_variant(JSONB,'postgresql'),nullable=False)
    approved_at = db.Column(db.DateTime(timezone=True))
    ended_at = db.Column(db.DateTime(timezone=True))
    ended_by = db.Column(UUID(as_uuid=True),ForeignKey(f'{SCHEMA}.app_users.id',ondelete='RESTRICT'))
    end_reason = db.Column(db.Text)

class ChangeApprovalDecision(db.Model):
    __tablename__ = 'change_approval_decisions'
    __table_args__ = (
        UniqueConstraint('cycle_id','stage',name='uq_change_approval_stage'),
        UniqueConstraint('cycle_id','approver_id',name='uq_change_approval_independent'),
        CheckConstraint("stage IN ('TECHNICAL','BUSINESS')",name='ck_change_approval_stage'),
        CheckConstraint("decision IN ('APPROVED','REJECTED')",name='ck_change_approval_decision'),
        CheckConstraint("length(trim(comments)) > 0 AND length(comments) <= 10000",name='ck_change_approval_comment'),
        {'schema':SCHEMA})
    id = db.Column(UUID(as_uuid=True),primary_key=True,default=uid)
    cycle_id = db.Column(UUID(as_uuid=True),ForeignKey(f'{SCHEMA}.change_approval_cycles.id',ondelete='RESTRICT'),nullable=False)
    stage = db.Column(db.String(12),nullable=False)
    decision = db.Column(db.String(12),nullable=False)
    approver_id = db.Column(UUID(as_uuid=True),ForeignKey(f'{SCHEMA}.app_users.id',ondelete='RESTRICT'),nullable=False)
    approver_name = db.Column(db.String(150),nullable=False)
    comments = db.Column(db.Text,nullable=False)
    decided_at = db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)
    snapshot = db.Column(db.JSON().with_variant(JSONB,'postgresql'),nullable=False)
