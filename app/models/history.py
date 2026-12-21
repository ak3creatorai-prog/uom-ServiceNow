from sqlalchemy import ForeignKey, Index, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
from app.extensions import db
from .base import SCHEMA, uid, utcnow

class TicketStatusHistory(db.Model):
    __tablename__ = "ticket_status_history"
    __table_args__ = (Index("ix_status_history_ticket_time", "ticket_id", "created_at"), {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tickets.id", ondelete="RESTRICT"), nullable=False)
    from_status = db.Column(db.String(30))
    to_status = db.Column(db.String(30), nullable=False)
    actor_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), nullable=False)
    reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

class TicketAssignmentHistory(db.Model):
    __tablename__ = "ticket_assignment_history"
    __table_args__ = {"schema": SCHEMA}
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tickets.id", ondelete="RESTRICT"), nullable=False)
    old_assignee_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"))
    new_assignee_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"))
    actor_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

class TicketTeamHistory(db.Model):
    __tablename__ = "ticket_team_history"
    __table_args__ = {"schema": SCHEMA}
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tickets.id", ondelete="RESTRICT"), nullable=False)
    old_team_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.teams.id", ondelete="RESTRICT"))
    new_team_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.teams.id", ondelete="RESTRICT"), nullable=False)
    actor_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

class TicketComment(db.Model):
    __tablename__ = "ticket_comments"
    __table_args__ = (CheckConstraint("length(btrim(comment_text)) > 0", name="ck_comment_nonempty"), {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tickets.id", ondelete="RESTRICT"), nullable=False)
    author_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), nullable=False)
    comment_text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

class TicketAttachment(db.Model):
    __tablename__ = "ticket_attachments"
    __table_args__ = (CheckConstraint("size_bytes > 0 AND size_bytes <= 10485760", name="ck_attachment_size"), {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tickets.id", ondelete="RESTRICT"), nullable=False)
    storage_path = db.Column(db.Text, nullable=False, unique=True)
    original_filename = db.Column(db.String(255), nullable=False)
    content_type = db.Column(db.String(100), nullable=False)
    size_bytes = db.Column(db.BigInteger, nullable=False)
    uploaded_by = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), nullable=False)
    uploaded_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    is_deleted = db.Column(db.Boolean, nullable=False, default=False)
    deleted_by = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"))
    deleted_at = db.Column(db.DateTime(timezone=True))

class TicketAuditLog(db.Model):
    __tablename__ = "ticket_audit_log"
    __table_args__ = (Index("ix_audit_ticket_time", "ticket_id", "created_at"), {"schema": SCHEMA})
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uid)
    ticket_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tickets.id", ondelete="RESTRICT"), nullable=False)
    actor_id = db.Column(UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.app_users.id", ondelete="RESTRICT"), nullable=False)
    action = db.Column(db.String(80), nullable=False)
    old_values = db.Column(JSONB)
    new_values = db.Column(JSONB)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
